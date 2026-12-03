"""Tests for appointment booking, cancellation, rescheduling and attendance
(UCE-REC-15, REC-20, REC-21, REC-22, REC-24, REC-06).

Rules pinned here:

- the alta resolves the patient by DNI or id, requires an active patient, and
  revalidates the slot with the single availability formula (REC-20 excepción
  del paso 6, A15) answering «El horario seleccionado ya no está disponible»;
- ``telefono_contacto`` is taken from the patient: REC-20 never asks for it;
- a series is transactional (REC-24 excepción del paso 6): one unavailable
  toma rejects the whole series, leaving no partial serie;
- cancelling requires ``confirmado``/``pendiente`` and, inside 24 h, an extra
  explicit confirmation (REC-21 paso 4 y excepción del paso 2);
- rescheduling increments ``reprogramaciones`` and, on the third one, only an
  Administrator executes it (REC-22 excepción del paso 4, A18);
- attendance only applies to a ``confirmado`` turno of the current day; a turno
  already marked is not marked twice (REC-15 precondición y excepción del
  paso 2);
- every write audits.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1 import (
    agenda_bloqueos,
    agenda_configuracion,
    agenda_disponibilidad,
    agenda_espacios,
    agenda_profesionales,
    agenda_turnos,
)
from app.api.v1.router import api_router
from app.core.config import settings
from app.db.session import get_db
from app.models.agenda import Turno
from app.models.audit import Auditoria
from app.models.catalogs import TipoAnalisis
from app.models.clinical import Paciente

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
CONFIG_URL = f"{settings.api_v1_prefix}/configuracion-agenda"
TURNOS_URL = f"{settings.api_v1_prefix}/turnos"
SERIES_URL = f"{settings.api_v1_prefix}/turnos-seriados"
CALENDARIO_URL = f"{settings.api_v1_prefix}/agenda"
AGENDA_TURNOS_URL = f"{settings.api_v1_prefix}/agenda/turnos"

#: 2026-12-21 is a Monday, a habil day of the configuration below.
LUNES = "2026-12-21"


def _token(client: TestClient, correo: str) -> str:
    response = client.post(
        LOGIN_URL, data={"username": correo, "password": "Secreta123"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(client: TestClient, correo: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(client, correo)}"}


@pytest.fixture
def turnos_client(db: Session) -> Iterator[TestClient]:
    """A client on the integration-shaped app with every T4b router mounted."""

    application = FastAPI()
    application.include_router(api_router, prefix=settings.api_v1_prefix)
    for modulo in (
        agenda_configuracion,
        agenda_espacios,
        agenda_bloqueos,
        agenda_profesionales,
        agenda_disponibilidad,
        agenda_turnos,
    ):
        application.include_router(modulo.router, prefix=settings.api_v1_prefix)

    def _override_get_db():
        yield db

    application.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.clear()


def _configurar(client: TestClient, headers: dict[str, str], **sobrecarga) -> None:
    datos = {
        "dias_habiles": ["L", "M", "X", "J", "V"],
        "horario_inicio_manana": "08:00",
        "horario_fin_manana": "12:00",
        "horario_inicio_tarde": None,
        "horario_fin_tarde": None,
        "duracion_turno": 30,
        "intervalo_entre_turnos": 0,
        "max_turnos_por_franja": 1,
    }
    datos.update(sobrecarga)
    response = client.put(CONFIG_URL, json=datos, headers=headers)
    assert response.status_code == 200, response.text


def _paciente(db: Session, dni: str = "30123456", estado: str = "activo") -> Paciente:
    paciente = Paciente(
        numero_registro=f"PAC-{dni}",
        dni=dni,
        nombre="Ana",
        apellido="Pérez",
        fecha_nacimiento=date(1990, 5, 4),
        telefono="1145678901",
        domicilio=None,
        obra_social=None,
        estado=estado,
        nivel_registro="completo",
    )
    db.add(paciente)
    db.flush()
    return paciente


def _tipo(db: Session, nombre: str = "Cultivo de uñas") -> TipoAnalisis:
    tipo = TipoAnalisis(nombre=nombre, descripcion=None, estado="activo")
    db.add(tipo)
    db.flush()
    return tipo


def _turno(db: Session, paciente: Paciente, cuando: datetime, **sobrecarga) -> Turno:
    datos = {
        "paciente_id": paciente.id,
        "fecha_hora": cuando,
        "telefono_contacto": paciente.telefono,
        "estado": "confirmado",
    }
    datos.update(sobrecarga)
    turno = Turno(**datos)
    db.add(turno)
    db.flush()
    return turno


def _auditorias(db: Session, entidad: str) -> list[Auditoria]:
    return list(
        db.scalars(select(Auditoria).where(Auditoria.entidad_afectada == entidad))
    )


def test_alta_manual_crea_confirmado_y_toma_el_telefono_del_paciente(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)

    response = turnos_client.post(
        TURNOS_URL,
        json={
            "dni": paciente.dni,
            "fecha_hora": f"{LUNES}T09:00:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["estado"] == "confirmado"
    assert cuerpo["telefono_contacto"] == "1145678901"
    assert cuerpo["paciente_dni"] == paciente.dni
    assert cuerpo["tipo_analisis_nombre"] == "Cultivo de uñas"
    assert cuerpo["reprogramaciones"] == 0
    assert cuerpo["datos_incompletos"] is True  # sin domicilio ni obra social
    assert cuerpo["paciente_nivel_registro"] == "completo"
    assert [evento.accion for evento in _auditorias(db, "turno")] == ["crear"]


def test_alta_con_franja_ocupada_responde_el_mensaje_textual(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)
    _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))

    response = turnos_client.post(
        TURNOS_URL,
        json={
            "paciente_id": str(paciente.id),
            "fecha_hora": f"{LUNES}T09:00:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "El horario seleccionado ya no está disponible"
    assert response.json()["campo"] == "fecha_hora"


def test_alta_fuera_de_la_grilla_se_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)

    response = turnos_client.post(
        TURNOS_URL,
        json={
            "paciente_id": str(paciente.id),
            "fecha_hora": f"{LUNES}T09:17:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "fecha_hora"


def test_alta_con_paciente_inexistente_o_inactivo_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    tipo = _tipo(db)
    inactivo = _paciente(db, dni="30999888", estado="inactivo")

    inexistente = turnos_client.post(
        TURNOS_URL,
        json={
            "dni": "30000001",
            "fecha_hora": f"{LUNES}T09:00:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )
    dado_de_baja = turnos_client.post(
        TURNOS_URL,
        json={
            "paciente_id": str(inactivo.id),
            "fecha_hora": f"{LUNES}T09:00:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )

    assert inexistente.status_code == 400
    assert inexistente.json()["detail"] == "Paciente no encontrado"
    assert inexistente.json()["campo"] == "dni"
    assert dado_de_baja.status_code == 400
    assert dado_de_baja.json()["campo"] == "paciente_id"


def test_alta_sin_configuracion_de_agenda_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    tipo = _tipo(db)

    response = turnos_client.post(
        TURNOS_URL,
        json={
            "paciente_id": str(paciente.id),
            "fecha_hora": f"{LUNES}T09:00:00Z",
            "tipo_analisis_id": str(tipo.id),
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert "configuración" in response.json()["detail"]


def test_serie_crea_los_turnos_vinculados_y_audita(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)

    response = turnos_client.post(
        SERIES_URL,
        json={
            "paciente_id": str(paciente.id),
            "tipo_analisis_id": str(tipo.id),
            "tomas": [
                {"fecha_hora": f"{LUNES}T08:00:00Z"},
                {"fecha_hora": f"{LUNES}T10:00:00Z"},
            ],
        },
        headers=headers,
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert len(cuerpo["turnos"]) == 2
    assert {item["serie_id"] for item in cuerpo["turnos"]} == {cuerpo["serie_id"]}
    assert all(item["estado"] == "confirmado" for item in cuerpo["turnos"])
    assert [evento.accion for evento in _auditorias(db, "turno")] == [
        "crear",
        "crear",
    ]


def test_serie_con_una_franja_ocupada_no_deja_serie_parcial(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)
    _turno(db, paciente, datetime(2026, 12, 21, 10, 0, tzinfo=UTC))

    response = turnos_client.post(
        SERIES_URL,
        json={
            "paciente_id": str(paciente.id),
            "tipo_analisis_id": str(tipo.id),
            "tomas": [
                {"fecha_hora": f"{LUNES}T08:00:00Z"},
                {"fecha_hora": f"{LUNES}T10:00:00Z"},
            ],
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "tomas"
    assert len(list(db.scalars(select(Turno)).all())) == 1  # sólo el previo


def test_serie_de_una_sola_toma_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    tipo = _tipo(db)

    response = turnos_client.post(
        SERIES_URL,
        json={
            "paciente_id": str(paciente.id),
            "tipo_analisis_id": str(tipo.id),
            "tomas": [{"fecha_hora": f"{LUNES}T08:00:00Z"}],
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "tomas"


def test_cancelar_cambia_el_estado_y_audita(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))

    response = turnos_client.post(f"{TURNOS_URL}/{turno.id}/cancelar", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json()["estado"] == "cancelado"
    assert [evento.accion for evento in _auditorias(db, "turno")] == ["modificar"]


def test_cancelar_a_menos_de_24_horas_exige_confirmacion_adicional(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(
        db, paciente, datetime.now(UTC).replace(tzinfo=UTC) + timedelta(hours=2)
    )

    sin_confirmar = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/cancelar", headers=headers
    )
    confirmado = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/cancelar",
        json={"confirmar_fuera_de_plazo": True},
        headers=headers,
    )

    assert sin_confirmar.status_code == 400, sin_confirmar.text
    assert "24 horas" in sin_confirmar.json()["detail"]
    assert confirmado.status_code == 200, confirmado.text
    assert confirmado.json()["estado"] == "cancelado"


def test_cancelar_un_turno_ya_cancelado_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(
        db,
        paciente,
        datetime(2026, 12, 21, 9, 0, tzinfo=UTC),
        estado="cancelado",
    )

    response = turnos_client.post(f"{TURNOS_URL}/{turno.id}/cancelar", headers=headers)

    assert response.status_code == 400, response.text
    assert "cancelado" in response.json()["detail"]


def test_reprogramar_mueve_la_fecha_e_incrementa_el_contador(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/reprogramar",
        json={"fecha_hora": f"{LUNES}T11:00:00Z"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert cuerpo["fecha_hora"].startswith("2026-12-21T11:00")
    assert cuerpo["reprogramaciones"] == 1
    assert cuerpo["estado"] == "confirmado"

    # The original slot is free again (REC-22 paso 9).
    disponibilidad = turnos_client.get(
        f"{settings.api_v1_prefix}/agenda/disponibilidad",
        params={"desde": LUNES},
        headers=headers,
    ).json()
    por_hora = {f["hora_inicio"]: f for f in disponibilidad["items"]}
    assert por_hora["09:00"]["disponible"] is True


def test_reprogramar_a_una_franja_ocupada_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    _configurar(turnos_client, headers)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
    _turno(db, paciente, datetime(2026, 12, 21, 11, 0, tzinfo=UTC))

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/reprogramar",
        json={"fecha_hora": f"{LUNES}T11:00:00Z"},
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "fecha_hora"


def test_tercera_reprogramacion_solo_la_ejecuta_un_administrador(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    """A18: with ``reprogramaciones == 2`` the bioquimico cannot finish it."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    admin = usuario_factory(roles=("administrador",))
    _configurar(turnos_client, _headers(turnos_client, admin.correo_electronico))
    paciente = _paciente(db)
    turno = _turno(
        db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC), reprogramaciones=2
    )

    negada = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/reprogramar",
        json={"fecha_hora": f"{LUNES}T11:00:00Z"},
        headers=_headers(turnos_client, bioquimico.correo_electronico),
    )
    permitida = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/reprogramar",
        json={"fecha_hora": f"{LUNES}T11:00:00Z"},
        headers=_headers(turnos_client, admin.correo_electronico),
    )

    assert negada.status_code == 403, negada.text
    assert "Administrador" in negada.json()["detail"]
    assert permitida.status_code == 200, permitida.text
    assert permitida.json()["reprogramaciones"] == 3


def test_asistencia_presente_marca_atendido_y_la_hora(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime.now(UTC) - timedelta(minutes=10))

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/asistencia",
        json={"asistencia": "presente"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert cuerpo["estado"] == "atendido"
    assert cuerpo["fecha_atencion"] is not None
    assert [evento.accion for evento in _auditorias(db, "turno")] == ["modificar"]


def test_asistencia_ausente_guarda_el_motivo_opcional(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime.now(UTC) - timedelta(minutes=10))

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/asistencia",
        json={
            "asistencia": "ausente",
            "motivo_inasistencia": "Avisó que no podía venir",
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert cuerpo["estado"] == "no_asistio"
    assert cuerpo["motivo_inasistencia"] == "Avisó que no podía venir"


def test_asistencia_de_un_turno_ya_marcado_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(
        db,
        paciente,
        datetime.now(UTC) - timedelta(minutes=10),
        estado="atendido",
    )

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/asistencia",
        json={"asistencia": "presente"},
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert "ya fue marcado" in response.json()["detail"]


def test_asistencia_de_otro_dia_rechaza(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    turno = _turno(db, paciente, datetime.now(UTC) + timedelta(days=5))

    response = turnos_client.post(
        f"{TURNOS_URL}/{turno.id}/asistencia",
        json={"asistencia": "presente"},
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert "hoy" in response.json()["detail"]


def test_calendario_devuelve_turnos_bloqueos_y_periodos(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))

    response = turnos_client.get(
        CALENDARIO_URL,
        params={"desde": "2026-12-21", "hasta": "2026-12-27"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == {"turnos", "bloqueos", "periodos"}
    assert len(cuerpo["turnos"]) == 1
    assert cuerpo["turnos"][0]["paciente_dni"] == "30123456"


def test_listado_de_agenda_filtra_por_dni_y_estado(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(turnos_client, admin.correo_electronico)
    paciente = _paciente(db)
    _turno(db, paciente, datetime(2026, 12, 21, 9, 0, tzinfo=UTC))
    _turno(
        db,
        paciente,
        datetime(2026, 12, 22, 9, 0, tzinfo=UTC),
        estado="cancelado",
    )

    response = turnos_client.get(
        AGENDA_TURNOS_URL,
        params={"dni": "30.123.456", "estado": "confirmado"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == {"items", "total", "limit", "offset"}
    assert cuerpo["total"] == 1
    assert cuerpo["items"][0]["estado"] == "confirmado"


def test_turnos_son_bioquimico_o_administrador(
    turnos_client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(turnos_client, profesor.correo_electronico)

    assert turnos_client.get(AGENDA_TURNOS_URL, headers=headers).status_code == 403
    assert (
        turnos_client.post(
            f"{TURNOS_URL}/{uuid.uuid4()}/cancelar", headers=headers
        ).status_code
        == 403
    )
