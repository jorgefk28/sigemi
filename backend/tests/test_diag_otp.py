"""Tests for the OTP lifecycle (feature 08, S2/S3; RF-07, RNF-02).

Emission stores only the SHA-256 of the code and carries the 7-day TTL
(RNF-02). The manual resend of UC-DIAG-12 is exposed as
``POST /analisis/{id}/reenviar-otp`` (roles ``bioquimico`` and
``administrador``, UCE-DIAG-04 excepción paso 10): it invalidates the
vigente token, emits a new one, notifies with the same retry mechanism
and audits ``crear Otp``. The committed Beat schedule rotates the
expired, undownloaded tokens every 6 hours through
``app.tasks.otp.expire_stale_tokens`` (RF-07).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.access import Profesional
from app.models.audit import Auditoria, CambioAuditoria
from app.models.catalogs import TipoAnalisis, TipoMuestra
from app.models.clinical import (
    FichaClinica,
    Otp,
    Paciente,
)
from app.services.notificaciones import ruta_outbox
from app.services.otp import emitir_otp, otp_vigente
from app.tasks.notificaciones import enviar_notificacion
from app.tasks.otp import expire_stale_tokens

#: La tarea real, capturada antes de que un test la reemplace en el módulo.
_TAREA_REAL = enviar_notificacion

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


def _validar(client, headers, paciente, tipo_analisis, tipo_muestra) -> str:
    analisis_id = _ingresar_muestra(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )["analisis"]["id"]
    for estado in ("en_proceso", "terminado"):
        avance = client.patch(
            f"{ANALISIS_URL}/{analisis_id}/estado",
            json={"estado": estado},
            headers=headers,
        )
        assert avance.status_code == 200, avance.text
    validado = client.post(f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers)
    assert validado.status_code == 200, validado.text
    return analisis_id


def _lineas_outbox() -> list[str]:
    ruta = ruta_outbox()
    if not ruta.exists():
        return []
    return ruta.read_text(encoding="utf-8").splitlines()


class _TareaFalsa:
    """Captures the retry enqueue instead of reaching the broker."""

    def __init__(self) -> None:
        self.llamadas: list[tuple[str, str]] = []

    def delay(self, *args, **kwargs) -> None:
        self.llamadas.append(args)


def _correr_reintento(
    analisis_id: str, otp_id: str, db: Session, *, retries: int = 0
) -> None:
    """Drive the retry task in-process against the rolled-back session."""
    from app.tasks.notificaciones import enviar_notificacion

    enviar_notificacion.push_request(retries=retries)
    try:
        enviar_notificacion.run(analisis_id, otp_id, db=db)
    finally:
        enviar_notificacion.pop_request()


@pytest.fixture
def informes_scratch(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A scratch reports directory so tests never write inside the worktree."""
    ruta = Path(tempfile.mkdtemp(prefix="sigemi-otp-", dir="/tmp/opencode"))
    monkeypatch.setattr(settings, "informes_dir", str(ruta))
    yield ruta
    shutil.rmtree(ruta, ignore_errors=True)


@pytest.fixture
def modo_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the dev outbox so no test ever calls the WhatsApp Cloud API."""
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")
    monkeypatch.setattr(settings, "whatsapp_access_token", "")


def test_reenviar_otp_requiere_un_analisis_validado(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id = _ingresar_muestra(
        client, headers, paciente, tipo_analisis, tipo_muestra
    )["analisis"]["id"]

    # From every state before «validado» the resend answers 400 + campo.
    temprano = client.post(
        f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers
    )
    assert temprano.status_code == 400, temprano.text
    assert temprano.json()["campo"] == "estado"

    for estado in ("en_proceso", "terminado"):
        client.patch(
            f"{ANALISIS_URL}/{analisis_id}/estado",
            json={"estado": estado},
            headers=headers,
        )
        respuesta = client.post(
            f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers
        )
        assert respuesta.status_code == 400, respuesta.text
        assert respuesta.json()["campo"] == "estado"

    client.post(f"{ANALISIS_URL}/{analisis_id}/validar", headers=headers)
    aceptado = client.post(
        f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers
    )
    assert aceptado.status_code == 200, aceptado.text


def test_reenviar_otp_admite_bioquimico_y_administrador(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)

    profesor = usuario_factory(roles=("profesor",))
    negado = client.post(
        f"{ANALISIS_URL}/{analisis_id}/reenviar-otp",
        headers=_headers(_token(client, profesor.correo_electronico)),
    )
    assert negado.status_code == 403, negado.text

    administrador = usuario_factory(roles=("administrador",))
    reenvio = client.post(
        f"{ANALISIS_URL}/{analisis_id}/reenviar-otp",
        headers=_headers(_token(client, administrador.correo_electronico)),
    )
    assert reenvio.status_code == 200, reenvio.text
    assert reenvio.json()["entrega"]["otp_vigente"] is True


def test_reenviar_otp_invalida_el_vigente_y_audita(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    bioquimico, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)
    anterior = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    assert anterior.fecha_expiracion > utcnow()

    antes = len(_lineas_outbox())
    reenvio = client.post(f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers)
    assert reenvio.status_code == 200, reenvio.text

    entrega = reenvio.json()["entrega"]
    assert entrega["informe_generado"] is True
    assert entrega["descargado"] is False
    assert entrega["otp_vigente"] is True
    assert entrega["otp_expiracion"] is not None

    # A3: invalidating truncates the vigente token; `usado`/`fecha_uso` stay
    # reserved for the real download.
    assert anterior.fecha_expiracion <= utcnow()
    assert anterior.usado is False
    assert anterior.fecha_uso is None

    filas = list(
        db.scalars(
            select(Otp).where(Otp.analisis_id == id_uuid).order_by(Otp.fecha_generacion)
        )
    )
    assert len(filas) == 2
    nuevo = filas[-1]
    assert nuevo.id != anterior.id
    assert nuevo.fecha_expiracion - nuevo.fecha_generacion == timedelta(
        days=settings.otp_ttl_days
    )

    evento = db.scalar(
        select(Auditoria).where(
            Auditoria.entidad_afectada == "Otp", Auditoria.entidad_id == nuevo.id
        )
    )
    assert evento is not None
    assert evento.accion == "crear"
    assert evento.usuario_id == bioquimico.id

    # The resend notifies with the same mechanism as the validation (S3).
    assert len(_lineas_outbox()) - antes == 1
    mensaje = json.loads(_lineas_outbox()[-1])["mensaje"]
    assert PATRON_CODIGO.search(mensaje) is not None


def test_reenviar_otp_de_un_informe_descargado_responde_409(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)

    # A download consumed the code (UCE-DIAG-05 paso 9): A4 semantics.
    fila = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    fila.usado = True
    fila.fecha_uso = utcnow()
    db.flush()

    respuesta = client.post(
        f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers
    )

    assert respuesta.status_code == 409, respuesta.text
    assert respuesta.json() == {
        "detail": "El informe ya fue descargado; no se reenvía el código."
    }
    total = db.scalar(
        select(func.count()).select_from(Otp).where(Otp.analisis_id == id_uuid)
    )
    assert total == 1


def test_expire_stale_tokens_rota_solo_los_vencidos_sin_descargar(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    ids = [
        _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
        for _ in range(3)
    ]
    a_uuid, b_uuid, c_uuid = (uuid.UUID(x) for x in ids)
    ahora = utcnow()

    # A: expired and never downloaded -> must rotate.
    otp_a = db.scalar(select(Otp).where(Otp.analisis_id == a_uuid))
    otp_a.fecha_expiracion = ahora - timedelta(hours=1)
    # B: still vigente -> untouched.
    # C: downloaded (even with an expired code) -> rotation stops.
    otp_c = db.scalar(select(Otp).where(Otp.analisis_id == c_uuid))
    otp_c.fecha_expiracion = ahora - timedelta(hours=1)
    otp_c.usado = True
    otp_c.fecha_uso = ahora - timedelta(minutes=30)

    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.otp.enviar_notificacion", tarea)

    rotados = expire_stale_tokens(db=db)

    assert rotados == 1
    assert len(tarea.llamadas) == 1
    assert tarea.llamadas[0][0] == ids[0]

    filas_a = list(
        db.scalars(
            select(Otp).where(Otp.analisis_id == a_uuid).order_by(Otp.fecha_generacion)
        )
    )
    assert len(filas_a) == 2
    nuevo_a = filas_a[-1]
    # C1: la rotación encola la fila OTP renovada, nunca el código en claro.
    assert tarea.llamadas[0][1] == str(nuevo_a.id)
    assert otp_vigente(db, a_uuid, ahora) is not None

    filas_b = list(db.scalars(select(Otp).where(Otp.analisis_id == b_uuid)))
    assert len(filas_b) == 1

    filas_c = list(db.scalars(select(Otp).where(Otp.analisis_id == c_uuid)))
    assert len(filas_c) == 1


def test_el_beat_programa_la_rotacion_de_otp() -> None:
    """The committed Beat entry resolves to a registered task (S2, A7)."""
    from app.worker import celery_app

    programacion = celery_app.conf.beat_schedule["expire-stale-otp-tokens"]
    assert programacion["task"] == "app.tasks.otp.expire_stale_tokens"

    modulo, funcion = programacion["task"].rsplit(".", 1)
    tarea = getattr(importlib.import_module(modulo), funcion)
    assert programacion["task"] in celery_app.tasks
    assert celery_app.tasks[programacion["task"]].name == programacion["task"]
    assert tarea.name == programacion["task"]

    horario = programacion["schedule"]
    assert horario.minute == {0}
    assert horario.hour == {0, 6, 12, 18}

    reintentos = celery_app.tasks["app.tasks.notificaciones.enviar_notificacion"]
    assert reintentos.max_retries == 5


def test_el_reintento_se_encola_con_el_id_del_otp(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1: los argumentos del reintento llevan la fila OTP, no el código.

    El texto claro del código no debe viajar por el broker: el reintento
    identifica análisis + fila OTP, y la tarea vuelve a verificar esa
    fila contra el token vigente antes de entregar algo.
    """
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("WhatsApp no responde")

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _reventar)
    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", tarea)

    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)

    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == uuid.UUID(analisis_id)))
    assert tarea.llamadas == [(analisis_id, str(fila_otp.id))]


def test_el_reintento_de_un_codigo_reemplazado_no_entrega_nada(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C1: un reintento cuyo código rotó tras el enqueue no entrega el muerto.

    El envío síncrono falla y el reintento queda encolado; dentro de la
    ventana de backoff el reenvío manual rota el código y entrega el
    nuevo. Cuando el reintento vencido ejecuta, no debe volver a mandar
    el código reemplazado (hoy lo reenvía por hasta ~31 min).
    """
    _, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("WhatsApp no responde")

    from app.tasks.notificaciones import enviar_notificacion as _tarea_real

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _reventar)
    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", tarea)

    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)
    otp_enq = tarea.llamadas[0][1]

    # La rotación dentro de la ventana: el reenvío manual entrega el nuevo.
    from app.services.notificaciones import enviar_whatsapp as _enviar_real

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _enviar_real)
    antes = len(_lineas_outbox())
    reenvio = client.post(f"{ANALISIS_URL}/{analisis_id}/reenviar-otp", headers=headers)
    assert reenvio.status_code == 200, reenvio.text
    entregadas = _lineas_outbox()[antes:]
    assert len(entregadas) == 1

    mensaje = json.loads(entregadas[0])["mensaje"]
    codigo_nuevo = PATRON_CODIGO.search(mensaje)
    assert codigo_nuevo is not None, mensaje
    vigente = otp_vigente(db, id_uuid)
    assert vigente.id != uuid.UUID(otp_enq)
    assert vigente.codigo == hashlib.sha256(codigo_nuevo.group(1).encode()).hexdigest()

    # El reintento vencido ejecuta: no entrega el código reemplazado.
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", _tarea_real)
    _correr_reintento(analisis_id, otp_enq, db)
    assert _lineas_outbox()[antes:] == entregadas
    assert otp_vigente(db, id_uuid).id == vigente.id


def test_la_exhaustion_de_reintentos_deja_senal_persistente(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2: agotar los reintentos deja una señal persistente y visible.

    La exhaustión terminal debe quedar auditada siguiendo el patrón del
    portal (A18): actor = el bioquímico validador, porque el nivel 3
    exige ``auditoria.usuario_id`` NOT NULL y la tarea no tiene usuario
    propio. Sin la señal, el OTP queda vigente-pero-no-entregado por
    hasta 7 días sin que el operador lo vea.
    """
    bioquimico, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("WhatsApp no responde")

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _reventar)
    monkeypatch.setattr("app.tasks.notificaciones.enviar_whatsapp", _reventar)
    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", tarea)
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)
    fila_otp = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))

    # Última ejecución posible: los reintentos ya están agotados.
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", _TAREA_REAL)
    _correr_reintento(analisis_id, str(fila_otp.id), db, retries=5)

    senal = db.scalar(
        select(Auditoria).where(
            Auditoria.entidad_afectada == "Otp",
            Auditoria.entidad_id == fila_otp.id,
            Auditoria.accion == "consultar",
        )
    )
    assert senal is not None
    assert senal.usuario_id == bioquimico.id
    cambio = db.scalar(
        select(CambioAuditoria).where(CambioAuditoria.auditoria_id == senal.id)
    )
    assert cambio is not None
    assert cambio.campo == "notificacion"
    assert "agotados" in (cambio.valor_nuevo or "")
    # El token nunca entregado sigue vigente; no quedó renovación huérfana.
    assert (
        db.scalar(
            select(func.count()).select_from(Otp).where(Otp.analisis_id == id_uuid)
        )
        == 1
    )


def test_el_reintento_de_un_codigo_reemplazado_deja_senal_persistente(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C2 (rama rotada): la no-entrega de un código reemplazado se audita."""
    bioquimico, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )

    def _reventar(*args, **kwargs) -> None:
        raise RuntimeError("WhatsApp no responde")

    from app.tasks.notificaciones import enviar_notificacion as _tarea_real

    monkeypatch.setattr("app.api.v1.analisis.enviar_whatsapp", _reventar)
    tarea = _TareaFalsa()
    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", tarea)
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    id_uuid = uuid.UUID(analisis_id)
    fila_original = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))

    # El código rota dentro de la ventana de backoff (reenvío manual).
    emitir_otp(db, id_uuid)
    assert otp_vigente(db, id_uuid).id != fila_original.id

    monkeypatch.setattr("app.tasks.notificaciones.enviar_notificacion", _tarea_real)
    _correr_reintento(analisis_id, str(fila_original.id), db)

    senal = db.scalar(
        select(Auditoria).where(
            Auditoria.entidad_afectada == "Otp",
            Auditoria.entidad_id == fila_original.id,
            Auditoria.accion == "consultar",
        )
    )
    assert senal is not None
    assert senal.usuario_id == bioquimico.id
    cambio = db.scalar(
        select(CambioAuditoria).where(CambioAuditoria.auditoria_id == senal.id)
    )
    assert cambio is not None
    assert "reemplazado" in (cambio.valor_nuevo or "")
