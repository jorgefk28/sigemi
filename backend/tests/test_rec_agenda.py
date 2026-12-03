"""Tests for the agenda administration endpoints (UCE-REC-07, UCE-REC-30).

The routes under test are not wired into ``app.api.v1.router`` (the integrator
owns that file), so the client fixture builds the integration-shaped app:
the current ``api_router`` plus the T4b routers.

Rules pinned here (REC-U10 · pestaña General):

- the module is ``administrador`` only (precondiciones REC-07 paso 1 and
  REC-30 paso 1);
- ``configuracion_agenda`` is a singleton: an absent row answers ``404`` and
  ``PUT`` creates it, then updates it (nivel 3 L283-294);
- inconsistent schedules (hora de fin menor a la de inicio, tarde solapando
  la mañana, tarde a medias) reject per field without persisting anything
  (UCE-REC-07 excepción paso 7, UCE-REC-30 excepción paso 3);
- ``duracion_turno`` must be positive and ``max_turnos_por_franja`` at least
  one (UCE-REC-30 excepción paso 3);
- every save writes the actor and audits (UCE-REC-07 paso 8, REC-30 paso 9);
  ``usuario_modificacion_id`` and ``fecha_modificacion`` are written by the
  backend, never accepted from the client.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1 import agenda_configuracion
from app.api.v1.router import api_router
from app.core.config import settings
from app.db.session import get_db
from app.models.agenda import ConfiguracionAgenda
from app.models.audit import Auditoria

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
CONFIG_URL = f"{settings.api_v1_prefix}/configuracion-agenda"

CAMPOS_CONFIG = {
    "id",
    "dias_habiles",
    "horario_inicio_manana",
    "horario_fin_manana",
    "horario_inicio_tarde",
    "horario_fin_tarde",
    "duracion_turno",
    "intervalo_entre_turnos",
    "max_turnos_por_franja",
    "usuario_modificacion_id",
    "fecha_modificacion",
}


def _token(client: TestClient, correo: str) -> str:
    response = client.post(
        LOGIN_URL, data={"username": correo, "password": "Secreta123"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(client: TestClient, correo: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(client, correo)}"}


def _config_valida(**sobrecarga) -> dict:
    datos = {
        "dias_habiles": ["L", "M", "X", "J", "V"],
        "horario_inicio_manana": "08:00",
        "horario_fin_manana": "12:00",
        "horario_inicio_tarde": "14:00",
        "horario_fin_tarde": "18:00",
        "duracion_turno": 30,
        "intervalo_entre_turnos": 0,
        "max_turnos_por_franja": 2,
    }
    datos.update(sobrecarga)
    return datos


@pytest.fixture
def agenda_client(db: Session) -> Iterator[TestClient]:
    """A client on the integration-shaped app with the T4b routers mounted."""

    application = FastAPI()
    application.include_router(api_router, prefix=settings.api_v1_prefix)
    application.include_router(
        agenda_configuracion.router, prefix=settings.api_v1_prefix
    )

    def _override_get_db():
        yield db

    application.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.clear()


def _auditorias(db: Session) -> list[Auditoria]:
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == "configuracion_agenda"
            )
        )
    )


def test_get_sin_configuracion_responde_404(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.get(
        CONFIG_URL, headers=_headers(agenda_client, admin.correo_electronico)
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == ("Todavía no hay una configuración de agenda")


def test_put_crea_la_configuracion_y_audita(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == CAMPOS_CONFIG
    assert cuerpo["dias_habiles"] == ["L", "M", "X", "J", "V"]
    assert cuerpo["duracion_turno"] == 30
    assert cuerpo["usuario_modificacion_id"] == str(admin.id)

    filas = list(db.scalars(select(ConfiguracionAgenda)))
    assert len(filas) == 1
    eventos = _auditorias(db)
    assert len(eventos) == 1
    assert eventos[0].accion == "crear"
    assert eventos[0].entidad_id == filas[0].id


def test_put_actualiza_y_audita_la_modificacion(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    assert (
        agenda_client.put(
            CONFIG_URL, json=_config_valida(), headers=headers
        ).status_code
        == 200
    )

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(duracion_turno=20),
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["duracion_turno"] == 20

    eventos = _auditorias(db)
    acciones = [evento.accion for evento in eventos]
    assert acciones == ["crear", "modificar"]
    fila = db.scalar(select(ConfiguracionAgenda))
    assert fila.duracion_turno == 20
    assert fila.usuario_modificacion_id == admin.id


def test_hora_de_fin_menor_a_la_de_inicio_rechaza_sin_persistir(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(horario_fin_manana="07:00"),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 400, response.text
    cuerpo = response.json()
    assert cuerpo["campo"] == "horario_fin_manana"
    assert list(db.scalars(select(ConfiguracionAgenda))) == []
    assert _auditorias(db) == []


def test_duracion_no_positiva_rechaza_por_campo(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(duracion_turno=0),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "duracion_turno"


def test_intervalo_negativo_y_maximo_invalido_rechazan_por_campo(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)

    intervalo = agenda_client.put(
        CONFIG_URL, json=_config_valida(intervalo_entre_turnos=-1), headers=headers
    )
    maximo = agenda_client.put(
        CONFIG_URL, json=_config_valida(max_turnos_por_franja=0), headers=headers
    )

    assert intervalo.status_code == 400
    assert intervalo.json()["campo"] == "intervalo_entre_turnos"
    assert maximo.status_code == 400
    assert maximo.json()["campo"] == "max_turnos_por_franja"


def test_dias_habiles_fuera_del_catalogo_rechazan(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)

    letra_invalida = agenda_client.put(
        CONFIG_URL, json=_config_valida(dias_habiles=["L", "Z"]), headers=headers
    )
    vacio = agenda_client.put(
        CONFIG_URL, json=_config_valida(dias_habiles=[]), headers=headers
    )

    assert letra_invalida.status_code == 400
    assert letra_invalida.json()["campo"] == "dias_habiles"
    assert vacio.status_code == 400
    assert vacio.json()["campo"] == "dias_habiles"


def test_tarde_a_medias_rechaza_por_campo(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(horario_inicio_tarde="14:00", horario_fin_tarde=None),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "horario_fin_tarde"


def test_tarde_solapando_la_manana_rechaza(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(horario_inicio_tarde="10:00", horario_fin_tarde="14:00"),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "horario_inicio_tarde"


def test_solo_administrador_lee_y_escribe(
    agenda_client: TestClient, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    profesor = usuario_factory(roles=("profesor",))

    lectura_bioquimico = agenda_client.get(
        CONFIG_URL, headers=_headers(agenda_client, bioquimico.correo_electronico)
    )
    escritura_bioquimico = agenda_client.put(
        CONFIG_URL,
        json=_config_valida(),
        headers=_headers(agenda_client, bioquimico.correo_electronico),
    )
    lectura_profesor = agenda_client.get(
        CONFIG_URL, headers=_headers(agenda_client, profesor.correo_electronico)
    )

    assert lectura_bioquimico.status_code == 403
    assert escritura_bioquimico.status_code == 403
    assert lectura_profesor.status_code == 403


def test_sin_token_responde_401(agenda_client: TestClient) -> None:
    response = agenda_client.get(CONFIG_URL)

    assert response.status_code == 401, response.text
    assert response.headers["WWW-Authenticate"] == "Bearer"
