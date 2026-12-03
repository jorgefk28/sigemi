"""Tests for the results report emitted at validation (feature 08, S1).

UCE-DIAG-04 pasos 6-11: validating a finished analysis compiles the PDF
with the data of the analysis, stores it under ``settings.informes_dir``
with its SHA-256 integrity hash, emits the OTP with the 7-day TTL
(RNF-02), tries the WhatsApp notification and audits the whole event
(``crear InformeResultados`` and ``crear Otp``). A second validation is
still rejected by state, so the report exists exactly once, and a
notification failure never fails the validation (excepción paso 9): the
retry is enqueued and the endpoint still answers ``200``.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import uuid
import zlib
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.access import Profesional
from app.models.audit import Auditoria
from app.models.catalogs import TipoAnalisis, TipoMuestra
from app.models.clinical import (
    AnalisisMicologico,
    FichaClinica,
    InformeResultados,
    Otp,
    Paciente,
)
from app.services.informes import ruta_de_informe
from app.services.notificaciones import ruta_outbox

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
MUESTRAS_URL = f"{settings.api_v1_prefix}/muestras"
ANALISIS_URL = f"{settings.api_v1_prefix}/analisis"
PATRON_CODIGO = re.compile(r"código de acceso: ([A-Z2-9]{8})\.")


def _token(client: TestClient, correo: str) -> str:
    response = client.post(
        LOGIN_URL, data={"username": correo, "password": "Secreta123"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _paciente(db: Session, dni: str = "30555666") -> Paciente:
    paciente_id = uuid.uuid4()
    paciente = Paciente(
        id=paciente_id,
        numero_registro=f"PAC-{paciente_id.hex[:8].upper()}",
        dni=dni,
        nombre="Ana",
        apellido="Garcia",
        fecha_nacimiento=datetime(1990, 1, 1).date(),
        telefono="123456",
        nivel_registro="completo",
        estado="activo",
        fecha_ingreso=datetime.now(UTC),
    )
    db.add(paciente)
    db.flush()
    return paciente


def _profesional(db: Session, usuario) -> Profesional:
    profesional = Profesional(
        usuario_id=usuario.id, matricula="MP-1", especialidad=None, estado="activo"
    )
    db.add(profesional)
    db.flush()
    return profesional


def _ficha(db: Session, paciente: Paciente, profesional: Profesional) -> FichaClinica:
    ficha = FichaClinica(
        paciente_id=paciente.id,
        profesional_id=profesional.id,
        fecha_consulta=datetime.now(UTC),
        version_actual=1,
        estado="activa",
    )
    db.add(ficha)
    db.flush()
    return ficha


def _catalogo(db: Session) -> tuple[TipoAnalisis, TipoMuestra]:
    tipo_analisis = TipoAnalisis(
        nombre="Cultivo de uñas", descripcion=None, estado="activo"
    )
    tipo_muestra = TipoMuestra(nombre="Uña", descripcion=None, estado="activo")
    db.add_all([tipo_analisis, tipo_muestra])
    db.flush()
    return tipo_analisis, tipo_muestra


def _escenario(client: TestClient, db: Session, usuario_factory):
    bioquimico = usuario_factory(roles=("bioquimico",))
    profesional = _profesional(db, bioquimico)
    paciente = _paciente(db)
    _ficha(db, paciente, profesional)
    tipo_analisis, tipo_muestra = _catalogo(db)
    headers = _headers(_token(client, bioquimico.correo_electronico))
    return bioquimico, profesional, paciente, tipo_analisis, tipo_muestra, headers


def _ingresar_muestra(client, headers, paciente, tipo_analisis, tipo_muestra) -> dict:
    response = client.post(
        MUESTRAS_URL,
        json={
            "paciente_id": str(paciente.id),
            "tipo_muestra_id": str(tipo_muestra.id),
            "tipo_analisis_id": str(tipo_analisis.id),
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _validar(
    client, headers, paciente, tipo_analisis, tipo_muestra
) -> tuple[str, dict]:
    """Walk to ``terminado`` with findings and validate (S1)."""
    analisis_id = _ingresar_muestra(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )["analisis"]["id"]
    for estado, hallazgos in (
        ("en_proceso", [{"tipo_hallazgo": "examen_directo", "dato": "Sin hifas"}]),
        ("terminado", [{"tipo_hallazgo": "cultivo", "dato": "Dermatofito"}]),
    ):
        avance = client.patch(
            f"{ANALISIS_URL}/{analisis_id}/estado",
            json={"estado": estado, "hallazgos": hallazgos},
            headers=headers,
        )
        assert avance.status_code == 200, avance.text
    validado = client.post(f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers)
    assert validado.status_code == 200, validado.text
    return analisis_id, validado.json()


def _eventos(db: Session, entidad: str, entidad_id: uuid.UUID) -> list[Auditoria]:
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == entidad,
                Auditoria.entidad_id == entidad_id,
            )
        )
    )


def _lineas_outbox() -> list[str]:
    ruta = ruta_outbox()
    if not ruta.exists():
        return []
    return ruta.read_text(encoding="utf-8").splitlines()


def _texto_pdf(contenido: bytes) -> str:
    """The readable text of a small fpdf2 document, compressed or not."""
    crudo = contenido.decode("latin-1", errors="ignore")
    partes = [crudo]
    for bloque in re.findall(
        rb"stream\r?\n(.*?)\r?\nendstream", contenido, flags=re.DOTALL
    ):
        try:
            partes.append(zlib.decompress(bloque).decode("latin-1", errors="ignore"))
        except zlib.error:
            continue
    return "\n".join(partes)


@pytest.fixture
def informes_scratch(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A scratch reports directory so tests never write inside the worktree."""
    ruta = Path(tempfile.mkdtemp(prefix="sigemi-informes-", dir="/tmp/opencode"))
    monkeypatch.setattr(settings, "informes_dir", str(ruta))
    yield ruta
    shutil.rmtree(ruta, ignore_errors=True)


@pytest.fixture
def modo_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the dev outbox so no test ever calls the WhatsApp Cloud API."""
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")
    monkeypatch.setattr(settings, "whatsapp_access_token", "")


def test_validar_genera_el_informe_pdf(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    analisis_id, cuerpo = _validar(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )
    id_uuid = uuid.UUID(analisis_id)

    entrega = cuerpo["entrega"]
    assert entrega["informe_generado"] is True
    assert entrega["fecha_generacion"] is not None
    assert entrega["descargado"] is False
    assert entrega["otp_vigente"] is True
    assert entrega["otp_expiracion"] is not None

    informe = db.scalar(
        select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
    )
    assert informe is not None
    assert informe.ruta_archivo == f"informe-{analisis_id}.pdf"
    assert informe.fecha_generacion is not None

    contenido = ruta_de_informe(informe).read_bytes()
    assert contenido.startswith(b"%PDF")
    assert informe.hash_archivo == hashlib.sha256(contenido).hexdigest()

    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    assert fila_otp is not None
    # RNF-02: the TTL is 7 corridos days counted from the emission instant.
    assert fila_otp.fecha_expiracion - fila_otp.fecha_generacion == timedelta(
        days=settings.otp_ttl_days
    )

    # UCE-DIAG-04 paso 7: the PDF compiles the data of the analysis.
    texto = _texto_pdf(contenido)
    for esperado in (
        "Ana",
        "Garcia",
        "30555666",
        "Cultivo de uñas",
        "Uña",
        "Dermatofito",
        "MP-1",
    ):
        assert esperado in texto, f"el PDF debería mencionar {esperado}"


def test_validar_audita_el_informe_y_el_otp(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    bioquimico, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id, _ = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)

    informe = db.scalar(
        select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
    )
    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))

    # The state change keeps its own audit row (DIAG-04 paso 6).
    estado = _eventos(db, "analisis_micologico", id_uuid)
    assert any(evento.accion == "modificar" for evento in estado)

    # Feature 08 S1 paso 11: crear InformeResultados and crear Otp, with the
    # validating biochemist as the actor.
    por_informe = _eventos(db, "InformeResultados", informe.id)
    assert len(por_informe) == 1
    assert por_informe[0].accion == "crear"
    assert por_informe[0].usuario_id == bioquimico.id

    por_otp = _eventos(db, "Otp", fila_otp.id)
    assert len(por_otp) == 1
    assert por_otp[0].accion == "crear"
    assert por_otp[0].usuario_id == bioquimico.id

    # Level 1 §2.9.3: the emission audit rows also carry date/time and the
    # originating IP, so the whole delivery chain stays traceable.
    assert por_informe[0].fecha_hora is not None
    assert por_informe[0].direccion_ip == "testclient"
    assert por_otp[0].fecha_hora is not None
    assert por_otp[0].direccion_ip == "testclient"


def test_un_segundo_validar_no_duplica_el_informe(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id, _ = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)

    segundo = client.post(f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers)

    assert segundo.status_code == 400, segundo.text
    assert segundo.json()["campo"] == "estado"
    informes = db.scalar(
        select(func.count())
        .select_from(InformeResultados)
        .where(InformeResultados.analisis_id == id_uuid)
    )
    otps = db.scalar(
        select(func.count()).select_from(Otp).where(Otp.analisis_id == id_uuid)
    )
    assert informes == 1
    assert otps == 1


def test_el_fallo_de_notificacion_no_invalida_la_validacion(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("WhatsApp no responde")

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _reventar)

    class _TareaFalsa:
        def __init__(self) -> None:
            self.llamadas: list[tuple[str, str]] = []

        def delay(self, *args, **kwargs) -> None:
            self.llamadas.append(args)

    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", tarea)

    analisis_id, cuerpo = _validar(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )
    id_uuid = uuid.UUID(analisis_id)

    # UCE-DIAG-04 excepción paso 9: the PDF and the OTP are kept, the failure
    # is recorded and the retry enqueued; the endpoint still answers 200.
    assert cuerpo["estado"] == "validado"
    assert (
        db.scalar(
            select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
        )
        is not None
    )
    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    assert fila_otp is not None

    assert len(tarea.llamadas) == 1
    # C1: el reintento se encola con la fila OTP, nunca con el código.
    assert tarea.llamadas[0] == (analisis_id, str(fila_otp.id))


def test_el_codigo_viaja_solo_en_el_mensaje_y_se_guarda_como_hash(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    antes = len(_lineas_outbox())

    analisis_id, _ = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)

    # S5 dev mode: the full message lands in the pinned outbox, verifiable
    # without credentials.
    nuevas = _lineas_outbox()[antes:]
    assert len(nuevas) == 1
    mensaje = json.loads(nuevas[0])["mensaje"]
    assert mensaje.startswith("Hola Ana.")
    assert settings.portal_url in mensaje
    assert "vence el" in mensaje

    codigo = PATRON_CODIGO.search(mensaje)
    assert codigo is not None, mensaje
    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    # A2: the row stores the SHA-256 hex digest, never the plaintext.
    assert fila_otp.codigo != codigo.group(1)
    assert len(fila_otp.codigo) == 64
    assert fila_otp.codigo == hashlib.sha256(codigo.group(1).encode()).hexdigest()


def test_un_texto_con_caracteres_tipograficos_no_rompe_el_pdf(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    """C3: Helvetica sólo codifica latin-1; el texto libre se sanea.

    Un carácter fuera de latin-1 (comilla curva, raya) en un campo libre
    hacía que el render lanzara y ``validar`` respondiera 500 sin
    manejar, antes del commit. El saneo translitera a latin-1 seguro y
    nunca lanza.
    """
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    # Un carácter sin equivalente latin-1 (emoji) en otro campo libre: el
    # saneo nunca lanza, reemplaza.
    paciente.obra_social = "OSDE 🍄"
    db.flush()

    analisis_id = _ingresar_muestra(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )["analisis"]["id"]
    dato_clinico = (
        "prueba “quote” — em-dash ≥ 10 UFC • colonias — segunda línea – con guion"
    )
    for estado, hallazgos in (
        ("en_proceso", [{"tipo_hallazgo": "examen_directo", "dato": "Sin hifas"}]),
        ("terminado", [{"tipo_hallazgo": "cultivo", "dato": dato_clinico}]),
    ):
        avance = client.patch(
            f"{ANALISIS_URL}/{analisis_id}/estado",
            json={"estado": estado, "hallazgos": hallazgos},
            headers=headers,
        )
        assert avance.status_code == 200, avance.text

    validado = client.post(f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers)
    assert validado.status_code == 200, validado.text

    id_uuid = uuid.UUID(analisis_id)
    informe = db.scalar(
        select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
    )
    assert informe is not None
    contenido = ruta_de_informe(informe).read_bytes()
    assert contenido.startswith(b"%PDF")
    assert informe.hash_archivo == hashlib.sha256(contenido).hexdigest()

    # El texto sobrevive transliterado: comillas rectas, guiones, >= y bullet.
    texto = _texto_pdf(contenido)
    assert (
        'prueba "quote" - em-dash >= 10 UFC - colonias - segunda línea - con guion'
        in texto
    )
    assert "OSDE" in texto


def test_un_fallo_de_render_no_deja_el_analisis_congelado(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C3 (pin transaccional): el render ocurre antes del commit.

    Si la compilación del PDF lanza dentro de la transacción de
    ``validar``, la respuesta es ``500`` y nada queda commiteado: el
    análisis conserva su estado previo (``terminado``) y no existen fila
    de informe ni OTP huérfanos. Así el operador puede reintentar la
    validación en vez de quedar con un análisis a medio cerrar.
    """
    from fastapi.testclient import TestClient as _TestClient

    from app.main import app

    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id = _ingresar_muestra(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )["analisis"]["id"]
    for estado, hallazgos in (
        ("en_proceso", [{"tipo_hallazgo": "examen_directo", "dato": "Sin hifas"}]),
        ("terminado", [{"tipo_hallazgo": "cultivo", "dato": "Dermatofito"}]),
    ):
        avance = client.patch(
            f"{ANALISIS_URL}/{analisis_id}/estado",
            json={"estado": estado, "hallazgos": hallazgos},
            headers=headers,
        )
        assert avance.status_code == 200, avance.text

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("el render del PDF falló")

    monkeypatch.setattr("app.api.v1.analisis.generar_informe", _reventar)

    with _TestClient(app, raise_server_exceptions=False) as cliente_crudo:
        respuesta = cliente_crudo.post(
            f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers
        )
    assert respuesta.status_code == 500, respuesta.text

    # `get_db` cierra sin commit: la transacción se revierte al cerrar.
    db.rollback()

    analisis = db.get(AnalisisMicologico, uuid.UUID(analisis_id))
    assert analisis.estado == "terminado"
    assert analisis.fecha_validacion is None
    assert analisis.profesional_validador_id is None
    id_uuid = uuid.UUID(analisis_id)
    assert (
        db.scalar(
            select(func.count())
            .select_from(InformeResultados)
            .where(InformeResultados.analisis_id == id_uuid)
        )
        == 0
    )
    assert (
        db.scalar(
            select(func.count()).select_from(Otp).where(Otp.analisis_id == id_uuid)
        )
        == 0
    )
