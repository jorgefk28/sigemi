"""Tests for the public results portal (feature 08, S4; UCE-DIAG-05, RF-08).

Anonymous double validation DNI + OTP, the 10-minute temporary download
session, and the failed-attempt lockout. Every error is a Spanish
``{"detail": ...}`` body exactly as the S4 table fixes them, and the
portal never answers ``401`` (the patient has no credentials, ACT-04).
The Redis lockout is exercised through an in-memory fake: no test
depends on a live Redis.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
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
    FichaClinica,
    InformeResultados,
    Otp,
    Paciente,
)
from app.services import portal_bloqueo
from app.services.informes import ruta_de_informe
from app.services.notificaciones import ruta_outbox

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
MUESTRAS_URL = f"{settings.api_v1_prefix}/muestras"
ANALISIS_URL = f"{settings.api_v1_prefix}/analisis"
PORTAL_URL = f"{settings.api_v1_prefix}/portal"
PATRON_CODIGO = re.compile(r"código de acceso: ([A-Z2-9]{8})\.")


class _RedisFalso:
    """In-memory stand-in for the Redis client of the portal lockout."""

    def __init__(self) -> None:
        self.datos: dict[str, str] = {}

    def exists(self, clave: str) -> int:
        return 1 if clave in self.datos else 0

    def incr(self, clave: str) -> int:
        actual = int(self.datos.get(clave, "0")) + 1
        self.datos[clave] = str(actual)
        return actual

    def expire(self, clave: str, segundos: int) -> bool:
        return clave in self.datos

    def set(self, clave: str, valor: str, ex: int | None = None) -> bool:
        self.datos[clave] = valor
        return True

    def delete(self, *claves: str) -> int:
        borradas = 0
        for clave in claves:
            if clave in self.datos:
                del self.datos[clave]
                borradas += 1
        return borradas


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


def _validar(client, headers, paciente, tipo_analisis, tipo_muestra) -> str:
    muestra = client.post(
        MUESTRAS_URL,
        json={
            "paciente_id": str(paciente.id),
            "tipo_muestra_id": str(tipo_muestra.id),
            "tipo_analisis_id": str(tipo_analisis.id),
        },
        headers=headers,
    )
    assert muestra.status_code == 201, muestra.text
    analisis_id = muestra.json()["analisis"]["id"]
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


def _codigo_del_outbox(antes: int) -> str:
    nuevas = _lineas_outbox()[antes:]
    assert nuevas, "el modo dev debió persistir la notificación en el outbox"
    mensaje = json.loads(nuevas[-1])["mensaje"]
    encontrado = PATRON_CODIGO.search(mensaje)
    assert encontrado is not None, mensaje
    return encontrado.group(1)


def _flujo(client: TestClient, db: Session, usuario_factory) -> dict:
    """A validated analysis plus the code the dev notification carried."""
    bioquimico, _, paciente, tipo_analisis, tipo_muestra, headers = _escenario(
        client, db, usuario_factory
    )
    antes = len(_lineas_outbox())
    analisis_id = _validar(client, headers, paciente, tipo_analisis, tipo_muestra)
    return {
        "analisis_id": analisis_id,
        "validador_id": bioquimico.id,
        "dni": paciente.dni,
        "codigo": _codigo_del_outbox(antes),
        "headers": headers,
    }


def _auditorias_del_portal(
    db: Session, entidad: str, entidad_id: uuid.UUID
) -> list[Auditoria]:
    """The immutable portal rows of one entity (the 2.9.3 audit trail)."""
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.modulo == "portal",
                Auditoria.entidad_afectada == entidad,
                Auditoria.entidad_id == entidad_id,
            )
        )
    )


@pytest.fixture
def informes_scratch(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A scratch reports directory so tests never write inside the worktree."""
    ruta = Path(tempfile.mkdtemp(prefix="sigemi-portal-", dir="/tmp/opencode"))
    monkeypatch.setattr(settings, "informes_dir", str(ruta))
    yield ruta
    shutil.rmtree(ruta, ignore_errors=True)


@pytest.fixture
def modo_dev(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force the dev outbox so no test ever calls the WhatsApp Cloud API."""
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")
    monkeypatch.setattr(settings, "whatsapp_access_token", "")


@pytest.fixture
def redis_falso(monkeypatch: pytest.MonkeyPatch) -> _RedisFalso:
    cliente = _RedisFalso()
    monkeypatch.setattr(portal_bloqueo, "_cliente", lambda: cliente)
    return cliente


def test_dni_invalido_responde_400_con_campo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    respuesta = client.post(
        f"{PORTAL_URL}/validar", json={"dni": "1234", "codigo": "AB234567"}
    )

    assert respuesta.status_code == 400, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["campo"] == "dni"
    assert cuerpo["detail"] == "El DNI debe tener 7 u 8 dígitos"


def test_codigo_invalido_responde_400_con_campo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    respuesta = client.post(
        f"{PORTAL_URL}/validar", json={"dni": "30555666", "codigo": "ABC"}
    )

    assert respuesta.status_code == 400, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["campo"] == "codigo"
    assert cuerpo["detail"] == "El código debe tener 8 caracteres"


def test_datos_que_no_coinciden_responde_403_generico(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)

    # A DNI that matches nothing reveals nothing either.
    desconocido = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": "30999000", "codigo": flujo["codigo"]},
    )
    assert desconocido.status_code == 403, desconocido.text
    assert desconocido.json() == {"detail": "Los datos ingresados no son correctos."}

    # A right DNI with a wrong code: same generic answer, no hint of which
    # field failed.
    equivocado = client.post(
        f"{PORTAL_URL}/validar", json={"dni": flujo["dni"], "codigo": "ZZZZ9999"}
    )
    assert equivocado.status_code == 403, equivocado.text
    assert equivocado.json() == {"detail": "Los datos ingresados no son correctos."}


def test_intentos_fallidos_bloquean_el_acceso(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    datos = {"dni": flujo["dni"], "codigo": "ZZZZ9999"}

    for _ in range(settings.portal_max_intentos):
        respuesta = client.post(f"{PORTAL_URL}/validar", json=datos)
        assert respuesta.status_code == 403, respuesta.text

    # Once blocked, even the correct code answers 423.
    bloqueado = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )
    assert bloqueado.status_code == 423, bloqueado.text
    assert bloqueado.json() == {
        "detail": "Demasiados intentos fallidos. Intente nuevamente en unos minutos."
    }


def test_codigo_expirado_responde_410(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    flujo = _flujo(client, db, usuario_factory)
    fila = db.scalar(
        select(Otp).where(Otp.analisis_id == uuid.UUID(flujo["analisis_id"]))
    )
    fila.fecha_expiracion = utcnow() - timedelta(hours=1)
    db.flush()

    respuesta = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )

    assert respuesta.status_code == 410, respuesta.text
    assert respuesta.json() == {
        "detail": "El código ha expirado. El laboratorio le enviará uno nuevo."
    }


def test_codigo_utilizado_responde_403(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)

    sesion = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )
    assert sesion.status_code == 200, sesion.text
    assert (
        client.get(f"{PORTAL_URL}/informe/{sesion.json()['token']}").status_code == 200
    )

    reingreso = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )
    assert reingreso.status_code == 403, reingreso.text
    assert reingreso.json() == {"detail": "El código ya fue utilizado."}


def test_validar_devuelve_token_e_informe(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)

    respuesta = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["token"]
    informe = cuerpo["informe"]
    assert informe["paciente"] == "Ana Garcia"
    assert informe["tipo_analisis"] == "Cultivo de uñas"
    assert informe["fecha_validacion"] is not None
    assert informe["descargado"] is False


def test_descargar_entrega_el_pdf_y_marca_el_codigo(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    id_uuid = uuid.UUID(flujo["analisis_id"])

    token = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    ).json()["token"]
    descarga = client.get(f"{PORTAL_URL}/informe/{token}")

    assert descarga.status_code == 200, descarga.text
    assert descarga.headers["content-type"] == "application/pdf"
    assert (
        descarga.headers["content-disposition"]
        == 'attachment; filename="informe-resultados.pdf"'
    )
    assert descarga.content.startswith(b"%PDF")

    # UCE-DIAG-05 paso 9: the download consumes the code.
    fila = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    assert fila.usado is True
    assert fila.fecha_uso is not None

    # UC-DIAG-12 precondition: a downloaded report is never resent.
    reenvio = client.post(
        f"{ANALISIS_URL}/{flujo['analisis_id']}/reenviar-otp",
        headers=flujo["headers"],
    )
    assert reenvio.status_code == 409, reenvio.text
    assert reenvio.json() == {
        "detail": "El informe ya fue descargado; no se reenvía el código."
    }


def test_la_apertura_de_sesion_deja_registro_de_auditoria(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    id_uuid = uuid.UUID(flujo["analisis_id"])

    respuesta = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    )

    assert respuesta.status_code == 200, respuesta.text
    filas = _auditorias_del_portal(db, "analisis_micologico", id_uuid)
    assert len(filas) == 1
    fila = filas[0]
    # Level 1 §2.9.3: immutable record of date, time and IP of the opening.
    # Level 3 defines ``acceder`` as a successful session start, and the
    # schema-forced ``usuario_id`` references the validating biochemist, the
    # owner of the emission chain (the patient is anonymous, ACT-04).
    assert fila.accion == "acceder"
    assert fila.usuario_id == flujo["validador_id"]
    assert fila.fecha_hora is not None
    assert fila.direccion_ip == "testclient"


def test_el_intento_fallido_deja_registro_de_auditoria(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    id_uuid = uuid.UUID(flujo["analisis_id"])

    # A right DNI with a wrong code: today only the Redis counter moves.
    equivocado = client.post(
        f"{PORTAL_URL}/validar", json={"dni": flujo["dni"], "codigo": "ZZZZ9999"}
    )
    assert equivocado.status_code == 403, equivocado.text

    filas = _auditorias_del_portal(db, "analisis_micologico", id_uuid)
    assert len(filas) == 1
    fila = filas[0]
    # The closed action catalog has no failed-attempt label; ``consultar`` is
    # the least misleading one: it never claims an entry (``acceder``) nor a
    # block that did not happen (``bloquear``).
    assert fila.accion == "consultar"
    assert fila.usuario_id == flujo["validador_id"]
    assert fila.fecha_hora is not None
    assert fila.direccion_ip == "testclient"

    # A DNI matching nothing reveals nothing and audits nothing (S4).
    desconocido = client.post(
        f"{PORTAL_URL}/validar", json={"dni": "30999000", "codigo": "ZZZZ9999"}
    )
    assert desconocido.status_code == 403, desconocido.text
    total = db.scalar(
        select(func.count())
        .select_from(Auditoria)
        .where(
            Auditoria.modulo == "portal",
            Auditoria.entidad_afectada == "analisis_micologico",
            Auditoria.entidad_id == id_uuid,
        )
    )
    assert total == 1


def test_la_descarga_del_informe_deja_registro_de_auditoria(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    id_uuid = uuid.UUID(flujo["analisis_id"])
    informe = db.scalar(
        select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
    )
    assert informe is not None

    # A session that never opened leaves no delivery trace.
    sesion_invalida = client.get(f"{PORTAL_URL}/informe/no-es-un-token")
    assert sesion_invalida.status_code == 403, sesion_invalida.text
    assert _auditorias_del_portal(db, "InformeResultados", informe.id) == []

    token = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    ).json()["token"]
    descarga = client.get(f"{PORTAL_URL}/informe/{token}")

    assert descarga.status_code == 200, descarga.text
    filas = _auditorias_del_portal(db, "InformeResultados", informe.id)
    assert len(filas) == 1
    fila = filas[0]
    # The critical legal event of §2.9.3: date, time and IP of the delivery.
    assert fila.accion == "consultar"
    assert fila.usuario_id == flujo["validador_id"]
    assert fila.fecha_hora is not None
    assert fila.direccion_ip == "testclient"


def test_token_de_descarga_invalido_responde_403(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    sesion_invalida = "La sesión de descarga no es válida o expiró. Ingrese nuevamente."

    basura = client.get(f"{PORTAL_URL}/informe/no-es-un-token")
    assert basura.status_code == 403, basura.text
    assert basura.json() == {"detail": sesion_invalida}

    # An internal access token is not a portal session: `typ` decides.
    token_interno = flujo["headers"]["Authorization"].split(" ")[1]
    cruzado = client.get(f"{PORTAL_URL}/informe/{token_interno}")
    assert cruzado.status_code == 403, cruzado.text
    assert cruzado.json() == {"detail": sesion_invalida}

    # A session that already expired answers the same 403.
    monkeypatch.setattr(settings, "portal_sesion_minutos", -10)
    vencida = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    ).json()["token"]
    caducada = client.get(f"{PORTAL_URL}/informe/{vencida}")
    assert caducada.status_code == 403, caducada.text
    assert caducada.json() == {"detail": sesion_invalida}


def test_el_hash_alterado_corta_la_descarga(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)
    id_uuid = uuid.UUID(flujo["analisis_id"])

    token = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    ).json()["token"]

    informe = db.scalar(
        select(InformeResultados).where(InformeResultados.analisis_id == id_uuid)
    )
    contenido_original = ruta_de_informe(informe).read_bytes()
    ruta_de_informe(informe).write_bytes(b"contenido alterado")

    respuesta = client.get(f"{PORTAL_URL}/informe/{token}")

    assert respuesta.status_code == 500, respuesta.text
    assert "integridad" in respuesta.json()["detail"]

    # A failed integrity check must not consume the code (S4): the hash
    # verification runs before marcar_usado.
    fila = db.scalar(select(Otp).where(Otp.analisis_id == id_uuid))
    assert fila.usado is False
    assert fila.fecha_uso is None
    # And the same session still works after the file is restored.
    ruta_de_informe(informe).write_bytes(contenido_original)
    reintentada = client.get(f"{PORTAL_URL}/informe/{token}")
    assert reintentada.status_code == 200


def test_el_token_del_portal_no_autoriza_endpoints_internos(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)

    token = client.post(
        f"{PORTAL_URL}/validar",
        json={"dni": flujo["dni"], "codigo": flujo["codigo"]},
    ).json()["token"]

    interno = client.get(ANALISIS_URL, headers={"Authorization": f"Bearer {token}"})

    assert interno.status_code == 401, interno.text
    assert "www-authenticate" in interno.headers


def test_sin_redis_el_portal_continua_operativo(
    client: TestClient,
    db: Session,
    usuario_factory,
    informes_scratch: Path,
    modo_dev: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import redis as redis_lib

    def _caido():
        raise redis_lib.ConnectionError("redis caído")

    monkeypatch.setattr(portal_bloqueo, "_cliente", _caido)
    flujo = _flujo(client, db, usuario_factory)

    # Degradation, not a fall: the generic 403 still answers (A6).
    respuesta = client.post(
        f"{PORTAL_URL}/validar", json={"dni": flujo["dni"], "codigo": "ZZZZ9999"}
    )
    assert respuesta.status_code == 403, respuesta.text
    assert respuesta.json() == {"detail": "Los datos ingresados no son correctos."}


def test_el_portal_nunca_pide_autenticacion(
    client: TestClient,
    db: Session,
    usuario_factory,
    redis_falso: _RedisFalso,
    informes_scratch: Path,
    modo_dev: None,
) -> None:
    flujo = _flujo(client, db, usuario_factory)

    casos = [
        client.post(
            f"{PORTAL_URL}/validar", json={"dni": "1234", "codigo": "AB234567"}
        ),
        client.post(
            f"{PORTAL_URL}/validar", json={"dni": flujo["dni"], "codigo": "ZZZZ9999"}
        ),
        client.get(f"{PORTAL_URL}/informe/basura"),
    ]
    for respuesta in casos:
        assert respuesta.status_code != 401
        assert "www-authenticate" not in respuesta.headers
