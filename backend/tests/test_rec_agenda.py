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

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime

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
)
from app.api.v1.router import api_router
from app.core.config import settings
from app.db.session import get_db
from app.models.agenda import ConfiguracionAgenda, Turno
from app.models.audit import Auditoria
from app.models.clinical import Paciente

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
CONFIG_URL = f"{settings.api_v1_prefix}/configuracion-agenda"
ESPACIOS_URL = f"{settings.api_v1_prefix}/espacios-atencion"
GRUPOS_URL = f"{settings.api_v1_prefix}/grupos-espacio"
TIPOS_BLOQUEO_URL = f"{settings.api_v1_prefix}/tipos-bloqueo"
PERIODOS_URL = f"{settings.api_v1_prefix}/periodos-inhabilitados"
BLOQUEOS_URL = f"{settings.api_v1_prefix}/bloqueos-agenda"
PROFESIONALES_URL = f"{settings.api_v1_prefix}/profesionales"
DISPONIBILIDADES_URL = (
    f"{settings.api_v1_prefix}/profesionales/{{profesional_id}}/disponibilidades"
)
AUSENCIAS_URL = f"{settings.api_v1_prefix}/profesionales/{{profesional_id}}/ausencias"
AGENDA_DISPONIBILIDAD_URL = f"{settings.api_v1_prefix}/agenda/disponibilidad"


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
    application.include_router(agenda_espacios.router, prefix=settings.api_v1_prefix)
    application.include_router(agenda_bloqueos.router, prefix=settings.api_v1_prefix)
    application.include_router(
        agenda_profesionales.router, prefix=settings.api_v1_prefix
    )
    application.include_router(
        agenda_disponibilidad.router, prefix=settings.api_v1_prefix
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


# ---------------------------------------------------------------------------
# REC-U10 · pestañas Espacios, Tipos de bloqueo (UCE-REC-30 pasos 4-5)
# ---------------------------------------------------------------------------


def _espacio_valido(**sobrecarga) -> dict:
    datos = {
        "nombre": "Consultorio 1",
        "tipo_espacio": "consultorio",
        "capacidad_paralela": 1,
        "descripcion": "Planta baja",
    }
    datos.update(sobrecarga)
    return datos


def _grupo_valido(**sobrecarga) -> dict:
    datos = {"nombre": "Planta baja", "descripcion": None}
    datos.update(sobrecarga)
    return datos


def test_grupo_alta_listado_y_auditoria(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)

    alta = agenda_client.post(GRUPOS_URL, json=_grupo_valido(), headers=headers)
    assert alta.status_code == 201, alta.text
    grupo = alta.json()
    assert set(grupo) == {"id", "nombre", "descripcion"}
    assert grupo["nombre"] == "Planta baja"

    listado = agenda_client.get(GRUPOS_URL, headers=headers)
    assert listado.status_code == 200, listado.text
    cuerpo = listado.json()
    assert set(cuerpo) == {"items", "total", "limit", "offset"}
    assert cuerpo["total"] == 1

    eventos = [
        evento
        for evento in db.scalars(select(Auditoria)).all()
        if evento.entidad_afectada == "grupo_espacio"
    ]
    assert [evento.accion for evento in eventos] == ["crear"]


def test_espacio_alta_resuelve_el_grupo_y_edita(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    grupo = agenda_client.post(GRUPOS_URL, json=_grupo_valido(), headers=headers).json()

    alta = agenda_client.post(
        ESPACIOS_URL,
        json=_espacio_valido(grupo_espacio_id=grupo["id"]),
        headers=headers,
    )
    assert alta.status_code == 201, alta.text
    espacio = alta.json()
    assert espacio["grupo_espacio_nombre"] == "Planta baja"
    assert espacio["estado"] == "activo"

    edicion = agenda_client.patch(
        f"{ESPACIOS_URL}/{espacio['id']}",
        json={"capacidad_paralela": 3, "tipo_espacio": "box_toma_muestra"},
        headers=headers,
    )
    assert edicion.status_code == 200, edicion.text
    assert edicion.json()["capacidad_paralela"] == 3
    assert edicion.json()["tipo_espacio"] == "box_toma_muestra"

    eventos = [
        evento
        for evento in db.scalars(select(Auditoria)).all()
        if evento.entidad_afectada == "espacio_atencion"
    ]
    assert [evento.accion for evento in eventos] == ["crear", "modificar"]


def test_espacio_tipo_fuera_del_catalogo_rechaza_por_campo(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))

    response = agenda_client.post(
        ESPACIOS_URL,
        json=_espacio_valido(tipo_espacio="deposito"),
        headers=_headers(agenda_client, admin.correo_electronico),
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "tipo_espacio"


def test_espacio_capacidad_no_positiva_y_grupo_inexistente_rechazan(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)

    capacidad = agenda_client.post(
        ESPACIOS_URL, json=_espacio_valido(capacidad_paralela=0), headers=headers
    )
    grupo = agenda_client.post(
        ESPACIOS_URL,
        json=_espacio_valido(grupo_espacio_id=str(uuid.uuid4())),
        headers=headers,
    )

    assert capacidad.status_code == 400
    assert capacidad.json()["campo"] == "capacidad_paralela"
    assert grupo.status_code == 400
    assert grupo.json()["campo"] == "grupo_espacio_id"


def test_espacio_baja_logica_y_sin_duplicar_auditoria(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    espacio = agenda_client.post(
        ESPACIOS_URL, json=_espacio_valido(), headers=headers
    ).json()

    baja = agenda_client.post(f"{ESPACIOS_URL}/{espacio['id']}/baja", headers=headers)
    repetida = agenda_client.post(
        f"{ESPACIOS_URL}/{espacio['id']}/baja", headers=headers
    )

    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"
    assert repetida.status_code == 200
    eventos = [
        evento
        for evento in db.scalars(select(Auditoria)).all()
        if evento.entidad_afectada == "espacio_atencion"
    ]
    assert [evento.accion for evento in eventos] == ["crear", "modificar"]


def test_tipo_bloqueo_nombre_unico_y_edicion(
    agenda_client: TestClient, usuario_factory
) -> None:
    """``tipo_bloqueo`` has no ``estado`` column (schema gap): alta + edición."""
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)

    alta = agenda_client.post(
        TIPOS_BLOQUEO_URL,
        json={"nombre": "Feriado", "descripcion": None},
        headers=headers,
    )
    duplicado = agenda_client.post(
        TIPOS_BLOQUEO_URL,
        json={"nombre": "feriado", "descripcion": None},
        headers=headers,
    )
    assert alta.status_code == 201, alta.text
    assert set(alta.json()) == {"id", "nombre", "descripcion"}
    assert duplicado.status_code == 400, duplicado.text
    assert duplicado.json()["campo"] == "nombre"

    edicion = agenda_client.patch(
        f"{TIPOS_BLOQUEO_URL}/{alta.json()['id']}",
        json={"descripcion": "Días no laborables"},
        headers=headers,
    )
    assert edicion.status_code == 200, edicion.text
    assert edicion.json()["descripcion"] == "Días no laborables"


def test_tipos_bloqueo_filtra_por_estado_y_texto(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    for nombre in ("Feriado", "Mantenimiento"):
        agenda_client.post(
            TIPOS_BLOQUEO_URL,
            json={"nombre": nombre, "descripcion": None},
            headers=headers,
        )

    filtrado = agenda_client.get(
        TIPOS_BLOQUEO_URL, params={"q": "feri"}, headers=headers
    )

    assert filtrado.status_code == 200, filtrado.text
    assert filtrado.json()["total"] == 1
    assert filtrado.json()["items"][0]["nombre"] == "Feriado"


def test_espacios_y_catalogos_son_solo_administrador(
    agenda_client: TestClient, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(agenda_client, bioquimico.correo_electronico)

    assert agenda_client.get(ESPACIOS_URL, headers=headers).status_code == 403
    assert (
        agenda_client.post(
            ESPACIOS_URL, json=_espacio_valido(), headers=headers
        ).status_code
        == 403
    )
    assert agenda_client.get(GRUPOS_URL, headers=headers).status_code == 403
    assert agenda_client.get(TIPOS_BLOQUEO_URL, headers=headers).status_code == 403


# ---------------------------------------------------------------------------
# REC-U10 · pestañas Periodos inhabilitados y Bloqueos (UCE-REC-30 pasos 6-7)
# ---------------------------------------------------------------------------


def _tipo_bloqueo(agenda_client: TestClient, headers: dict[str, str]) -> str:
    response = agenda_client.post(
        TIPOS_BLOQUEO_URL,
        json={"nombre": "Feriado", "descripcion": None},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _periodo_valido(tipo_id: str, **sobrecarga) -> dict:
    datos = {
        "tipo_bloqueo_id": tipo_id,
        "fecha_inicio": "2026-12-25",
        "fecha_fin": "2026-12-25",
        "hora_inicio": None,
        "hora_fin": None,
        "motivo": "Navidad",
        "recurrencia": "anual",
    }
    datos.update(sobrecarga)
    return datos


def test_periodo_alta_listado_y_solapamiento_informado(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)

    primero = agenda_client.post(
        PERIODOS_URL, json=_periodo_valido(tipo), headers=headers
    )
    assert primero.status_code == 201, primero.text
    assert primero.json()["solapamientos"] == []
    assert primero.json()["tipo_bloqueo_nombre"] == "Feriado"
    assert primero.json()["estado"] == "activo"

    # UCE-REC-30 excepción paso 6: the overlap is informed, not rejected.
    segundo = agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(tipo, fecha_inicio="2026-12-24"),
        headers=headers,
    )
    assert segundo.status_code == 201, segundo.text
    assert [s["id"] for s in segundo.json()["solapamientos"]] == [primero.json()["id"]]

    listado = agenda_client.get(PERIODOS_URL, headers=headers)
    assert listado.status_code == 200, listado.text
    assert set(listado.json()) == {"items", "total", "limit", "offset"}
    assert listado.json()["total"] == 2


def test_periodo_rango_invertido_y_horas_a_medias_rechazan(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)

    invertido = agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(tipo, fecha_inicio="2026-12-26", fecha_fin="2026-12-25"),
        headers=headers,
    )
    media_hora = agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(tipo, hora_inicio="08:00", hora_fin=None),
        headers=headers,
    )

    assert invertido.status_code == 400
    assert invertido.json()["campo"] == "fecha_fin"
    assert media_hora.status_code == 400
    assert media_hora.json()["campo"] == "hora_fin"


def test_periodo_recurrencia_y_tipo_inexistente_rechazan(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)

    recurrencia = agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(tipo, recurrencia="mensual"),
        headers=headers,
    )
    inexistente = agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(str(uuid.uuid4())),
        headers=headers,
    )

    assert recurrencia.status_code == 400
    assert recurrencia.json()["campo"] == "recurrencia"
    assert inexistente.status_code == 400
    assert inexistente.json()["campo"] == "tipo_bloqueo_id"


def test_periodo_baja_logica_auditada(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)
    periodo = agenda_client.post(
        PERIODOS_URL, json=_periodo_valido(tipo), headers=headers
    ).json()

    baja = agenda_client.post(f"{PERIODOS_URL}/{periodo['id']}/baja", headers=headers)

    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"
    eventos = [
        evento
        for evento in db.scalars(select(Auditoria)).all()
        if evento.entidad_afectada == "periodo_inhabilitado"
    ]
    assert [evento.accion for evento in eventos] == ["crear", "modificar"]


def test_bloqueo_dia_completo_sin_turnos_activos_se_crea(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)

    alta = agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "fecha_inicio": "2026-12-24",
            "fecha_fin": "2026-12-24",
            "hora_inicio": None,
            "hora_fin": None,
            "motivo": "Nochebuena",
        },
        headers=headers,
    )

    assert alta.status_code == 201, alta.text
    cuerpo = alta.json()
    assert cuerpo["estado"] == "activo"
    assert cuerpo["espacio_id"] is None
    assert cuerpo["grupo_espacio_id"] is None


def test_bloqueo_con_turnos_activos_se_rechaza(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    """UCE-REC-08 excepción paso 6: active turnos stop the block."""
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)
    paciente = _paciente(db)
    db.add(
        Turno(
            paciente_id=paciente.id,
            fecha_hora=datetime(2026, 12, 24, 11, 0, tzinfo=UTC),
            telefono_contacto="1112345678",
            estado="confirmado",
        )
    )
    db.flush()

    alta = agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "fecha_inicio": "2026-12-24",
            "fecha_fin": "2026-12-24",
            "motivo": "Nochebuena",
        },
        headers=headers,
    )

    assert alta.status_code == 400, alta.text
    assert "turnos activos" in alta.json()["detail"]


def test_bloqueo_espacio_y_grupo_son_excluyentes(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)
    grupo = agenda_client.post(GRUPOS_URL, json=_grupo_valido(), headers=headers).json()
    espacio = agenda_client.post(
        ESPACIOS_URL, json=_espacio_valido(), headers=headers
    ).json()

    response = agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "espacio_id": espacio["id"],
            "grupo_espacio_id": grupo["id"],
            "fecha_inicio": "2026-12-24",
            "fecha_fin": "2026-12-24",
            "motivo": "Mantenimiento",
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "grupo_espacio_id"


def test_desbloqueo_marca_inactivo_y_audita(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)
    bloqueo = agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "fecha_inicio": "2026-12-24",
            "fecha_fin": "2026-12-24",
            "motivo": "Nochebuena",
        },
        headers=headers,
    ).json()

    desbloqueo = agenda_client.post(
        f"{BLOQUEOS_URL}/{bloqueo['id']}/desbloquear", headers=headers
    )
    repetido = agenda_client.post(
        f"{BLOQUEOS_URL}/{bloqueo['id']}/desbloquear", headers=headers
    )

    assert desbloqueo.status_code == 200, desbloqueo.text
    assert desbloqueo.json()["estado"] == "inactivo"
    # UCE-REC-27 excepción paso 6: an already-unblocked range is not a change.
    assert repetido.status_code == 200
    eventos = [
        evento
        for evento in db.scalars(select(Auditoria)).all()
        if evento.entidad_afectada == "bloqueo_agenda"
    ]
    # `bloquear` is the audit action of the closed catalog for REC-08 paso 8.
    assert [evento.accion for evento in eventos] == ["bloquear", "modificar"]


def test_baja_de_bloqueo_desde_la_configuracion(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    """REC-U10's Bloqueos tab calls the same transition ``baja``."""
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    tipo = _tipo_bloqueo(agenda_client, headers)
    bloqueo = agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "fecha_inicio": "2026-12-24",
            "fecha_fin": "2026-12-24",
            "motivo": "Nochebuena",
        },
        headers=headers,
    ).json()

    baja = agenda_client.post(f"{BLOQUEOS_URL}/{bloqueo['id']}/baja", headers=headers)

    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"


def test_periodos_y_bloqueos_son_solo_administrador(
    agenda_client: TestClient, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(agenda_client, bioquimico.correo_electronico)

    assert agenda_client.get(PERIODOS_URL, headers=headers).status_code == 403
    assert agenda_client.get(BLOQUEOS_URL, headers=headers).status_code == 403


def _paciente(db: Session, dni: str = "30123456") -> Paciente:
    """A minimal active patient, enough to own a turno."""
    paciente = Paciente(
        numero_registro=f"PAC-{dni}",
        dni=dni,
        nombre="Ana",
        apellido="Pérez",
        fecha_nacimiento=date(1990, 5, 4),
        telefono="1112345678",
        estado="activo",
        nivel_registro="completo",
    )
    db.add(paciente)
    db.flush()
    return paciente


# ---------------------------------------------------------------------------
# REC-U10 · pestaña Profesionales y fórmula única de disponibilidad (A15)
# ---------------------------------------------------------------------------


def _profesional(db: Session, usuario_factory, matricula: str = "MP-1234"):
    """A ``profesional`` row 1:1 with a ``bioquimico`` user (level 3 L200)."""
    from app.models.access import Profesional

    usuario = usuario_factory(roles=("bioquimico",))
    profesional = Profesional(
        usuario_id=usuario.id, matricula=matricula, especialidad=None, estado="activo"
    )
    db.add(profesional)
    db.flush()
    return usuario, profesional


def _configurar(agenda_client: TestClient, headers: dict[str, str], **sobrecarga):
    response = agenda_client.put(
        CONFIG_URL, json=_config_valida(**sobrecarga), headers=headers
    )
    assert response.status_code == 200, response.text


def test_profesionales_lista_solo_bioquimicos_con_registro(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    usuario, profesional = _profesional(db, usuario_factory)
    sin_perfil = usuario_factory(roles=("bioquimico",))  # sin fila en `profesional`

    response = agenda_client.get(
        PROFESIONALES_URL, headers=_headers(agenda_client, admin.correo_electronico)
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == {"items", "total", "limit", "offset"}
    # La base de desarrollo esta sembrada (feature 09): membresia, no conteo absoluto.
    assert cuerpo["total"] >= 1
    assert str(sin_perfil.id) not in {item["usuario_id"] for item in cuerpo["items"]}
    fila = next(item for item in cuerpo["items"] if item["id"] == str(profesional.id))
    assert fila["id"] == str(profesional.id)
    assert fila["usuario_id"] == str(usuario.id)
    assert fila["matricula"] == "MP-1234"
    assert fila["nombre"] == "Test"
    assert fila["apellido"].startswith("User")


def test_disponibilidad_profesional_alta_edicion_y_baja(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _, profesional = _profesional(db, usuario_factory)

    alta = agenda_client.post(
        DISPONIBILIDADES_URL.format(profesional_id=profesional.id),
        json={
            "dia_semana": "L",
            "horario_inicio_manana": "09:00",
            "horario_fin_manana": "12:00",
            "horario_inicio_tarde": None,
            "horario_fin_tarde": None,
            "max_turnos_por_franja": 1,
        },
        headers=headers,
    )
    assert alta.status_code == 201, alta.text
    assert alta.json()["estado"] == "activo"

    edicion = agenda_client.patch(
        DISPONIBILIDADES_URL.format(profesional_id=profesional.id)
        + f"/{alta.json()['id']}",
        json={"max_turnos_por_franja": 3},
        headers=headers,
    )
    assert edicion.status_code == 200, edicion.text
    assert edicion.json()["max_turnos_por_franja"] == 3

    baja = agenda_client.post(
        DISPONIBILIDADES_URL.format(profesional_id=profesional.id)
        + f"/{alta.json()['id']}/baja",
        headers=headers,
    )
    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"


def test_disponibilidad_profesional_valida_dia_y_franjas(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _, profesional = _profesional(db, usuario_factory)

    url = DISPONIBILIDADES_URL.format(profesional_id=profesional.id)
    base = {
        "dia_semana": "L",
        "horario_inicio_manana": "09:00",
        "horario_fin_manana": "12:00",
        "max_turnos_por_franja": 1,
    }
    dia = agenda_client.post(url, json={**base, "dia_semana": "Z"}, headers=headers)
    franja = agenda_client.post(
        url,
        json={**base, "horario_inicio_manana": "12:00", "horario_fin_manana": "09:00"},
        headers=headers,
    )
    maximo = agenda_client.post(
        url, json={**base, "max_turnos_por_franja": 0}, headers=headers
    )

    assert dia.status_code == 400
    assert dia.json()["campo"] == "dia_semana"
    assert franja.status_code == 400
    assert franja.json()["campo"] == "horario_fin_manana"
    assert maximo.status_code == 400
    assert maximo.json()["campo"] == "max_turnos_por_franja"


def test_ausencia_profesional_alta_y_baja_sin_escritor_de_reprogramacion(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    """A19: ``reprogramacion_aplicada`` has no writer in the screen."""
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _, profesional = _profesional(db, usuario_factory)

    url = AUSENCIAS_URL.format(profesional_id=profesional.id)
    alta = agenda_client.post(
        url,
        json={
            "fecha_inicio": "2026-12-21",
            "fecha_fin": "2026-12-31",
            "motivo": "Vacaciones",
        },
        headers=headers,
    )
    assert alta.status_code == 201, alta.text
    assert alta.json()["reprogramacion_aplicada"] is False
    assert alta.json()["usuario_id"] == str(admin.id)

    baja = agenda_client.post(f"{url}/{alta.json()['id']}/baja", headers=headers)
    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"


def test_ausencia_rango_invertido_rechaza(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _, profesional = _profesional(db, usuario_factory)

    response = agenda_client.post(
        AUSENCIAS_URL.format(profesional_id=profesional.id),
        json={
            "fecha_inicio": "2026-12-31",
            "fecha_fin": "2026-12-21",
            "motivo": "Vacaciones",
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["campo"] == "fecha_fin"


def test_disponibilidad_sin_configuracion_responde_400(
    agenda_client: TestClient, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))

    response = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL,
        params={"desde": "2026-12-21"},
        headers=_headers(agenda_client, bioquimico.correo_electronico),
    )

    assert response.status_code == 400, response.text
    assert "configuración" in response.json()["detail"]


def test_disponibilidad_genera_las_franjas_de_la_configuracion(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _configurar(agenda_client, headers)

    response = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL, params={"desde": "2026-12-21"}, headers=headers
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == {"items"}
    franjas = cuerpo["items"]
    assert len(franjas) == 16
    assert franjas[0]["fecha"] == "2026-12-21"
    assert franjas[0]["hora_inicio"] == "08:00"
    assert franjas[0]["dia_semana"] == "L"
    # ``_config_valida`` declares two parallel slots per block.
    assert all(franja["disponible"] and franja["cupos"] == 2 for franja in franjas)


def test_disponibilidad_dia_no_habil_no_genera_franjas(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _configurar(agenda_client, headers)

    response = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL, params={"desde": "2026-12-20"}, headers=headers
    )

    assert response.status_code == 200, response.text
    # A non-habil day contributes no block to the range.
    assert response.json()["items"] == []


def test_disponibilidad_descuenta_periodos_bloqueos_y_turnos(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _configurar(agenda_client, headers, max_turnos_por_franja=1)
    tipo = _tipo_bloqueo(agenda_client, headers)
    paciente = _paciente(db)

    # A timed period kills the 09:00 slot.
    agenda_client.post(
        PERIODOS_URL,
        json=_periodo_valido(
            tipo,
            fecha_inicio="2026-12-21",
            fecha_fin="2026-12-21",
            hora_inicio="09:00",
            hora_fin="09:30",
            recurrencia="ninguna",
        ),
        headers=headers,
    )
    # A timed block kills the 10:00 slot.
    agenda_client.post(
        BLOQUEOS_URL,
        json={
            "tipo_bloqueo_id": tipo,
            "fecha_inicio": "2026-12-21",
            "fecha_fin": "2026-12-21",
            "hora_inicio": "10:00",
            "hora_fin": "10:30",
            "motivo": "Mantenimiento",
        },
        headers=headers,
    )
    # A confirmed turno fills the 11:00 slot (capacity 1).
    db.add(
        Turno(
            paciente_id=paciente.id,
            fecha_hora=datetime(2026, 12, 21, 11, 0, tzinfo=UTC),
            telefono_contacto="1112345678",
            estado="confirmado",
        )
    )
    db.flush()

    cuerpo = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL, params={"desde": "2026-12-21"}, headers=headers
    ).json()
    por_hora = {franja["hora_inicio"]: franja for franja in cuerpo["items"]}

    assert por_hora["09:00"]["disponible"] is False
    assert por_hora["09:00"]["motivo"] == "periodo_inhabilitado"
    assert por_hora["10:00"]["disponible"] is False
    assert por_hora["10:00"]["motivo"] == "bloqueo"
    assert por_hora["11:00"]["disponible"] is False
    assert por_hora["11:00"]["motivo"] == "completo"
    assert por_hora["11:00"]["cupos"] == 0
    assert por_hora["08:00"]["disponible"] is True
    assert por_hora["08:00"]["cupos"] == 1


def test_disponibilidad_recorta_por_profesional_y_ausencia(
    agenda_client: TestClient, db: Session, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    headers = _headers(agenda_client, admin.correo_electronico)
    _configurar(agenda_client, headers)
    _, profesional = _profesional(db, usuario_factory)

    agenda_client.post(
        DISPONIBILIDADES_URL.format(profesional_id=profesional.id),
        json={
            "dia_semana": "L",
            "horario_inicio_manana": "09:00",
            "horario_fin_manana": "10:00",
            "max_turnos_por_franja": 1,
        },
        headers=headers,
    )

    recortado = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL,
        params={"desde": "2026-12-21", "profesional_id": str(profesional.id)},
        headers=headers,
    ).json()
    por_hora = {franja["hora_inicio"]: franja for franja in recortado["items"]}
    assert por_hora["09:00"]["disponible"] is True
    assert por_hora["08:00"]["disponible"] is False
    assert por_hora["08:00"]["motivo"] == "fuera_de_disponibilidad_profesional"

    agenda_client.post(
        AUSENCIAS_URL.format(profesional_id=profesional.id),
        json={
            "fecha_inicio": "2026-12-21",
            "fecha_fin": "2026-12-21",
            "motivo": "Licencia",
        },
        headers=headers,
    )
    ausente = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL,
        params={"desde": "2026-12-21", "profesional_id": str(profesional.id)},
        headers=headers,
    ).json()
    assert all(franja["disponible"] is False for franja in ausente["items"])
    assert {franja["motivo"] for franja in ausente["items"]} == {"ausencia"}


def test_disponibilidad_es_lectura_para_bioquimico_y_cerrada_a_profesor(
    agenda_client: TestClient, usuario_factory
) -> None:
    admin = usuario_factory(roles=("administrador",))
    _configurar(agenda_client, _headers(agenda_client, admin.correo_electronico))
    bioquimico = usuario_factory(roles=("bioquimico",))
    profesor = usuario_factory(roles=("profesor",))

    lectura = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL,
        params={"desde": "2026-12-21"},
        headers=_headers(agenda_client, bioquimico.correo_electronico),
    )
    cerrada = agenda_client.get(
        AGENDA_DISPONIBILIDAD_URL,
        params={"desde": "2026-12-21"},
        headers=_headers(agenda_client, profesor.correo_electronico),
    )

    assert lectura.status_code == 200, lectura.text
    assert cerrada.status_code == 403
