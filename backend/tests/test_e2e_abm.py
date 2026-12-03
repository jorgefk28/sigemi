"""End-to-end ABM flows over the public API (feature 09 S2, T2).

These probes exercise the delivered administration flows the way the SPA does:
login through the form endpoint, then create/read/modify/deactivate over HTTP
and verify the pinned response contract (``AGENTS.md``, "Response contract").

The tests seed only what each flow needs; every row is written inside the
rolled-back transaction of the ``db`` fixture, so the development database is
never left dirty.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.access import Profesional
from app.models.agenda import ListaEspera

API = settings.api_v1_prefix
CONTRASENA = "Secreta123"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _login(client: TestClient, correo: str, contrasena: str = CONTRASENA) -> str:
    respuesta = client.post(
        f"{API}/auth/login",
        data={"username": correo, "password": contrasena},
    )
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _correo(prefijo: str) -> str:
    return f"{prefijo}-{uuid.uuid4().hex[:8]}@sigemi.test"


@pytest.fixture
def actores(client: TestClient, db: Session, usuario_factory) -> dict[str, str]:
    """An administrator, a biochemist with a professional profile and a teacher."""

    admin = usuario_factory(roles=("administrador",))
    bioquimico = usuario_factory(roles=("bioquimico",))
    db.add(
        Profesional(
            usuario_id=bioquimico.id,
            matricula=f"MP-{uuid.uuid4().hex[:6].upper()}",
            estado="activo",
        )
    )
    db.flush()
    profesor = usuario_factory(roles=("profesor",))

    return {
        "admin": _login(client, admin.correo_electronico),
        "bioquimico": _login(client, bioquimico.correo_electronico),
        "profesor": _login(client, profesor.correo_electronico),
    }


def _crear_paciente(client: TestClient, token: str, **overrides) -> dict:
    cuerpo = {
        "dni": str(uuid.uuid4().int % 90_000_000 + 10_000_000),
        "nombre": "Ana",
        "apellido": "Pérez",
        "fecha_nacimiento": "1990-01-01",
        "telefono": "+54 9 11 1234-5678",
    }
    cuerpo.update(overrides)
    respuesta = client.post(f"{API}/pacientes", json=cuerpo, headers=_auth(token))
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


def _crear_tipo_analisis(
    client: TestClient, token: str, nombre: str | None = None
) -> dict:
    respuesta = client.post(
        f"{API}/tipos-analisis",
        json={"nombre": nombre or f"Análisis {uuid.uuid4().hex[:8]}"},
        headers=_auth(token),
    )
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


def _crear_tipo_muestra(
    client: TestClient, token: str, nombre: str | None = None
) -> dict:
    respuesta = client.post(
        f"{API}/tipos-muestra",
        json={"nombre": nombre or f"Muestra {uuid.uuid4().hex[:8]}"},
        headers=_auth(token),
    )
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


def _crear_ficha(client: TestClient, token: str, paciente_id: str) -> dict:
    respuesta = client.post(
        f"{API}/fichas-clinicas",
        json={
            "paciente_id": paciente_id,
            "datos": {
                "motivo_consulta": "Lesión en uña",
                "sintomas": "Cambio de color",
            },
        },
        headers=_auth(token),
    )
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()


def _afirmar_sobre(respuesta, estado: int) -> dict:
    """Assert the status and return the body, keeping the failure readable."""

    assert respuesta.status_code == estado, respuesta.text
    return respuesta.json()


# ---------------------------------------------------------------------------
# Contract probes
# ---------------------------------------------------------------------------


def test_login_es_form_encoded_y_401_lleva_www_authenticate(client: TestClient):
    json_body = client.post(
        f"{API}/auth/login",
        json={"username": "alguien@sigemi.test", "password": CONTRASENA},
    )
    assert json_body.status_code == 422

    sin_token = client.get(f"{API}/auth/me")
    assert sin_token.status_code == 401
    assert sin_token.headers.get("WWW-Authenticate") == "Bearer"
    assert sin_token.json() == {"detail": "Credenciales inválidas"}

    token_invalido = client.get(
        f"{API}/auth/me", headers={"Authorization": "Bearer no-es-un-jwt"}
    )
    assert token_invalido.status_code == 401
    assert token_invalido.headers.get("WWW-Authenticate") == "Bearer"


def test_metodo_no_permitido_responde_en_espanol(client: TestClient, actores):
    respuesta = client.post(f"{API}/lista-espera", headers=_auth(actores["admin"]))
    assert respuesta.status_code == 405
    assert respuesta.json() == {"detail": "Método no permitido"}


def test_ruta_inexistente_responde_en_espanol(client: TestClient):
    """A 404 from the router is still a 4xx body the SPA may render."""

    respuesta = client.get(f"{API}/no-existe")
    assert respuesta.status_code == 404
    assert respuesta.json() == {"detail": "Ruta no encontrada"}


def test_listados_respetan_el_sobre_y_el_tope_de_pagina(client: TestClient, actores):
    sobre = _afirmar_sobre(
        client.get(f"{API}/usuarios", headers=_auth(actores["admin"])), 200
    )
    assert set(sobre) == {"items", "total", "limit", "offset"}
    assert sobre["limit"] == 20
    assert sobre["offset"] == 0

    tope = _afirmar_sobre(
        client.get(
            f"{API}/usuarios", params={"limit": 500}, headers=_auth(actores["admin"])
        ),
        200,
    )
    assert tope["limit"] == 100


def test_modulo_de_usuarios_es_solo_administrador(client: TestClient, actores):
    for token in (actores["bioquimico"], actores["profesor"]):
        respuesta = client.get(f"{API}/usuarios", headers=_auth(token))
        assert respuesta.status_code == 403
        assert respuesta.json() == {"detail": "Permisos insuficientes"}


@pytest.mark.parametrize(
    "ruta",
    [
        "/usuarios",
        "/pacientes",
        "/tipos-analisis",
        "/indicaciones-medicas",
        "/lista-espera",
        "/fichas-clinicas",
        "/analisis",
        "/auditoria",
    ],
)
def test_modulos_protegidos_responden_401_en_espanol(client: TestClient, ruta: str):
    respuesta = client.get(f"{API}{ruta}")
    assert respuesta.status_code == 401
    assert respuesta.headers.get("WWW-Authenticate") == "Bearer"
    assert respuesta.json() == {"detail": "Credenciales inválidas"}

    esquema_equivocado = client.get(
        f"{API}{ruta}", headers={"Authorization": "token-sin-bearer"}
    )
    assert esquema_equivocado.status_code == 401
    assert esquema_equivocado.json() == {"detail": "Credenciales inválidas"}


def test_profesor_no_accede_a_los_modulos_entregados(client: TestClient, actores):
    """The teacher role is cumulative-only in the delivered surface (observation)."""

    profesor = _auth(actores["profesor"])
    for ruta in (
        "/usuarios",
        "/pacientes",
        "/tipos-analisis",
        "/tipos-muestra",
        "/indicaciones-medicas",
        "/lista-espera",
        "/fichas-clinicas",
        "/analisis",
    ):
        respuesta = client.get(f"{API}{ruta}", headers=profesor)
        assert respuesta.status_code == 403, ruta
        assert respuesta.json() == {"detail": "Permisos insuficientes"}


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------


def test_usuarios_abm_completo(client: TestClient, actores):
    admin = _auth(actores["admin"])
    correo = _correo("nuevo")

    creado = _afirmar_sobre(
        client.post(
            f"{API}/usuarios",
            json={
                "nombre": "Nuevo",
                "apellido": "Usuario",
                "correo_electronico": correo,
                "contrasena": CONTRASENA,
                "roles": ["bioquimico", "profesor"],
            },
            headers=admin,
        ),
        201,
    )
    assert creado["correo_electronico"] == correo
    assert creado["roles"] == ["bioquimico", "profesor"]
    assert "contrasena_hash" not in creado
    usuario_id = creado["id"]

    listado = _afirmar_sobre(
        client.get(
            f"{API}/usuarios",
            params={"correo_electronico": correo},
            headers=admin,
        ),
        200,
    )
    assert listado["total"] == 1
    assert listado["items"][0]["id"] == usuario_id

    leido = _afirmar_sobre(
        client.get(f"{API}/usuarios/{usuario_id}", headers=admin), 200
    )
    assert leido["nombre"] == "Nuevo"

    modificado = _afirmar_sobre(
        client.patch(
            f"{API}/usuarios/{usuario_id}",
            json={"nombre": "Cambiado"},
            headers=admin,
        ),
        200,
    )
    assert modificado["nombre"] == "Cambiado"

    roles = _afirmar_sobre(
        client.put(
            f"{API}/usuarios/{usuario_id}/roles",
            json={"roles": ["profesor"]},
            headers=admin,
        ),
        200,
    )
    assert roles["roles"] == ["profesor"]

    inactivo = _afirmar_sobre(
        client.patch(
            f"{API}/usuarios/{usuario_id}",
            json={"estado": "inactivo"},
            headers=admin,
        ),
        200,
    )
    assert inactivo["estado"] == "inactivo"

    reactivado = _afirmar_sobre(
        client.patch(
            f"{API}/usuarios/{usuario_id}",
            json={"estado": "activo"},
            headers=admin,
        ),
        200,
    )
    assert reactivado["estado"] == "activo"


def test_usuarios_rechazos_de_campo(client: TestClient, actores, db: Session):
    admin = _auth(actores["admin"])
    correo = _correo("dup")

    primero = _afirmar_sobre(
        client.post(
            f"{API}/usuarios",
            json={
                "nombre": "Uno",
                "apellido": "Uno",
                "correo_electronico": correo,
                "contrasena": CONTRASENA,
                "roles": ["administrador"],
            },
            headers=admin,
        ),
        201,
    )

    duplicado = client.post(
        f"{API}/usuarios",
        json={
            "nombre": "Dos",
            "apellido": "Dos",
            "correo_electronico": correo,
            "contrasena": CONTRASENA,
            "roles": ["administrador"],
        },
        headers=admin,
    )
    assert duplicado.status_code == 400
    assert duplicado.json()["campo"] == "correo_electronico"
    assert duplicado.json()["detail"]

    debil = client.post(
        f"{API}/usuarios",
        json={
            "nombre": "Tres",
            "apellido": "Tres",
            "correo_electronico": _correo("debil"),
            "contrasena": "corta",
            "roles": ["administrador"],
        },
        headers=admin,
    )
    assert debil.status_code == 400
    assert debil.json()["campo"] == "contrasena"

    rol_inexistente = client.post(
        f"{API}/usuarios",
        json={
            "nombre": "Cuatro",
            "apellido": "Cuatro",
            "correo_electronico": _correo("rol"),
            "contrasena": CONTRASENA,
            "roles": ["fantasma"],
        },
        headers=admin,
    )
    assert rol_inexistente.status_code == 400
    assert rol_inexistente.json()["campo"] == "roles"

    correo_invalido = client.post(
        f"{API}/usuarios",
        json={
            "nombre": "Cinco",
            "apellido": "Cinco",
            "correo_electronico": "no-es-correo",
            "contrasena": CONTRASENA,
            "roles": ["administrador"],
        },
        headers=admin,
    )
    assert correo_invalido.status_code == 400
    assert correo_invalido.json()["campo"] == "correo_electronico"

    # The actor is a different administrator, so the deactivation succeeds.
    inactivo = client.patch(
        f"{API}/usuarios/{primero['id']}",
        json={"estado": "inactivo"},
        headers=admin,
    )
    assert inactivo.status_code == 200
    assert inactivo.json()["estado"] == "inactivo"

    inexistente = client.get(f"{API}/usuarios/{uuid.uuid4()}", headers=admin)
    assert inexistente.status_code == 404
    assert inexistente.json() == {"detail": "Usuario no encontrado"}


# ---------------------------------------------------------------------------
# Pacientes
# ---------------------------------------------------------------------------


def test_pacientes_abm_completo(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])
    admin = _auth(actores["admin"])

    creado = _crear_paciente(client, actores["bioquimico"], dni="30.123.456")
    assert creado["dni"] == "30123456"
    assert creado["numero_registro"].startswith("PAC-")
    assert creado["estado"] == "activo"
    paciente_id = creado["id"]

    listado = _afirmar_sobre(
        client.get(f"{API}/pacientes", params={"q": "Pérez"}, headers=bio), 200
    )
    assert listado["total"] >= 1
    assert all("Pérez" in fila["apellido"] for fila in listado["items"])

    por_dni = _afirmar_sobre(
        client.get(f"{API}/pacientes", params={"dni": "30123456"}, headers=bio), 200
    )
    assert [fila["id"] for fila in por_dni["items"]] == [paciente_id]

    leido = _afirmar_sobre(
        client.get(f"{API}/pacientes/{paciente_id}", headers=bio), 200
    )
    assert leido["dni"] == "30123456"

    modificado = _afirmar_sobre(
        client.patch(
            f"{API}/pacientes/{paciente_id}",
            json={"telefono": "11 5555-4444", "sexo": "femenino"},
            headers=bio,
        ),
        200,
    )
    assert modificado["telefono"] == "11 5555-4444"
    assert modificado["sexo"] == "femenino"

    baja = _afirmar_sobre(
        client.post(
            f"{API}/pacientes/{paciente_id}/baja",
            json={"motivo": "Paciente fallecido"},
            headers=admin,
        ),
        200,
    )
    assert baja["estado"] == "inactivo"

    repetida = client.post(
        f"{API}/pacientes/{paciente_id}/baja",
        json={"motivo": "Otra vez"},
        headers=admin,
    )
    assert repetida.status_code == 400
    assert repetida.json()["detail"] == "El paciente ya está inactivo"


def test_pacientes_validaciones_de_campo(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])

    casos = [
        ({"dni": "12"}, "dni"),
        ({"telefono": "123"}, "telefono"),
        (
            {"fecha_nacimiento": (date.today() + timedelta(days=1)).isoformat()},
            "fecha_nacimiento",
        ),
        ({"correo_electronico": "mal"}, "correo_electronico"),
        ({"nombre": "   "}, "nombre"),
    ]
    for extra, campo in casos:
        respuesta = client.post(
            f"{API}/pacientes",
            json={
                "dni": str(uuid.uuid4().int % 90_000_000 + 10_000_000),
                "nombre": "Ana",
                "apellido": "Pérez",
                "fecha_nacimiento": "1990-01-01",
                "telefono": "+54 9 11 1234-5678",
                **extra,
            },
            headers=bio,
        )
        assert respuesta.status_code == 400, (extra, respuesta.text)
        assert respuesta.json()["campo"] == campo

    original = _crear_paciente(client, actores["bioquimico"])
    repetido = client.post(
        f"{API}/pacientes",
        json={
            "dni": original["dni"],
            "nombre": "Otra",
            "apellido": "Persona",
            "fecha_nacimiento": "1980-02-02",
            "telefono": "1123456789",
        },
        headers=bio,
    )
    assert repetido.status_code == 400
    assert repetido.json()["campo"] == "dni"

    inexistente = client.get(f"{API}/pacientes/{uuid.uuid4()}", headers=bio)
    assert inexistente.status_code == 404
    assert inexistente.json() == {"detail": "Paciente no encontrado"}


# ---------------------------------------------------------------------------
# Catálogos clínicos
# ---------------------------------------------------------------------------


def test_catalogos_abm_completo(client: TestClient, actores):
    admin = _auth(actores["admin"])
    bio = _auth(actores["bioquimico"])
    nombre = f"Análisis {uuid.uuid4().hex[:8]}"

    creado = _afirmar_sobre(
        client.post(f"{API}/tipos-analisis", json={"nombre": nombre}, headers=admin),
        201,
    )
    assert creado["estado"] == "activo"

    duplicado = client.post(
        f"{API}/tipos-analisis", json={"nombre": nombre.upper()}, headers=admin
    )
    assert duplicado.status_code == 400
    assert duplicado.json()["campo"] == "nombre"

    modificado = _afirmar_sobre(
        client.patch(
            f"{API}/tipos-analisis/{creado['id']}",
            json={"descripcion": "Dermatofitos"},
            headers=admin,
        ),
        200,
    )
    assert modificado["descripcion"] == "Dermatofitos"

    baja = _afirmar_sobre(
        client.post(f"{API}/tipos-analisis/{creado['id']}/baja", headers=admin), 200
    )
    assert baja["estado"] == "inactivo"
    repetida = _afirmar_sobre(
        client.post(f"{API}/tipos-analisis/{creado['id']}/baja", headers=admin), 200
    )
    assert repetida["estado"] == "inactivo"

    listado = _afirmar_sobre(
        client.get(
            f"{API}/tipos-analisis",
            params={"q": nombre, "estado": "inactivo"},
            headers=bio,
        ),
        200,
    )
    assert listado["total"] == 1

    estado_invalido = client.get(
        f"{API}/tipos-analisis", params={"estado": "otro"}, headers=bio
    )
    assert estado_invalido.status_code == 400
    assert estado_invalido.json()["detail"] == "El estado debe ser activo o inactivo"

    muestra = _crear_tipo_muestra(client, actores["admin"])
    assert muestra["estado"] == "activo"
    assert (
        client.post(
            f"{API}/tipos-muestra", json={"nombre": muestra["nombre"]}, headers=admin
        ).status_code
        == 400
    )
    assert (
        client.post(f"{API}/tipos-muestra/{muestra['id']}/baja", headers=admin).json()[
            "estado"
        ]
        == "inactivo"
    )

    solo_admin = client.post(
        f"{API}/tipos-analisis",
        json={"nombre": f"Otro {uuid.uuid4().hex[:6]}"},
        headers=bio,
    )
    assert solo_admin.status_code == 403


# ---------------------------------------------------------------------------
# Indicaciones médicas
# ---------------------------------------------------------------------------


def test_indicaciones_abm_completo(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])
    tipo = _crear_tipo_analisis(client, actores["admin"])

    # The development database is permanently seeded (feature 09 E2E): the
    # filtered count is captured before the create and asserted relative.
    antes = _afirmar_sobre(
        client.get(
            f"{API}/indicaciones-medicas",
            params={"q": "cremas", "estado": "activa"},
            headers=bio,
        ),
        200,
    )

    creada = _afirmar_sobre(
        client.post(
            f"{API}/indicaciones-medicas",
            json={
                "titulo": "Preparación previa",
                "contenido": "No aplicar cremas 24 h antes.",
                "tipo_analisis_id": tipo["id"],
            },
            headers=bio,
        ),
        201,
    )
    assert creada["estado"] == "activa"
    assert creada["tipo_analisis_nombre"] == tipo["nombre"]

    listado = _afirmar_sobre(
        client.get(
            f"{API}/indicaciones-medicas",
            params={"q": "cremas", "estado": "activa"},
            headers=bio,
        ),
        200,
    )
    assert listado["total"] == antes["total"] + 1
    assert any(item["id"] == creada["id"] for item in listado["items"])

    leida = _afirmar_sobre(
        client.get(f"{API}/indicaciones-medicas/{creada['id']}", headers=bio), 200
    )
    assert leida["titulo"] == "Preparación previa"

    modificada = _afirmar_sobre(
        client.patch(
            f"{API}/indicaciones-medicas/{creada['id']}",
            json={"titulo": "Preparación"},
            headers=bio,
        ),
        200,
    )
    assert modificada["titulo"] == "Preparación"

    baja = _afirmar_sobre(
        client.post(f"{API}/indicaciones-medicas/{creada['id']}/baja", headers=bio), 200
    )
    assert baja["estado"] == "inactiva"

    tipo_inexistente = client.post(
        f"{API}/indicaciones-medicas",
        json={
            "titulo": "X",
            "contenido": "Y",
            "tipo_analisis_id": str(uuid.uuid4()),
        },
        headers=bio,
    )
    assert tipo_inexistente.status_code == 400
    assert tipo_inexistente.json()["campo"] == "tipo_analisis_id"

    estado_invalido = client.get(
        f"{API}/indicaciones-medicas", params={"estado": "otro"}, headers=bio
    )
    assert estado_invalido.status_code == 400
    assert estado_invalido.json()["detail"] == "El estado debe ser activa o inactiva"

    inexistente = client.get(f"{API}/indicaciones-medicas/{uuid.uuid4()}", headers=bio)
    assert inexistente.status_code == 404
    assert inexistente.json() == {"detail": "No se encontró la indicación médica"}


# ---------------------------------------------------------------------------
# Lista de espera
# ---------------------------------------------------------------------------


def test_lista_espera_consulta_y_quita(client: TestClient, db: Session, actores):
    admin = _auth(actores["admin"])
    paciente = _crear_paciente(client, actores["bioquimico"])
    tipo = _crear_tipo_analisis(client, actores["admin"])

    entrada = ListaEspera(
        paciente_id=uuid.UUID(paciente["id"]),
        tipo_analisis_id=uuid.UUID(tipo["id"]),
        fecha_solicitud=utcnow(),
        estado="pendiente",
    )
    db.add(entrada)
    db.flush()

    listado = _afirmar_sobre(
        client.get(
            f"{API}/lista-espera",
            params={"estado": "pendiente"},
            headers=admin,
        ),
        200,
    )
    assert listado["total"] == 1
    assert listado["items"][0]["paciente_dni"] == paciente["dni"]

    quitada = _afirmar_sobre(
        client.post(f"{API}/lista-espera/{entrada.id}/quitar", headers=admin), 200
    )
    assert quitada["estado"] == "retirado"

    repetida = _afirmar_sobre(
        client.post(f"{API}/lista-espera/{entrada.id}/quitar", headers=admin), 200
    )
    assert repetida["estado"] == "retirado"

    inexistente = client.post(
        f"{API}/lista-espera/{uuid.uuid4()}/quitar", headers=admin
    )
    assert inexistente.status_code == 404
    assert inexistente.json() == {
        "detail": "No se encontró la entrada en la lista de espera"
    }

    solo_admin = client.get(f"{API}/lista-espera", headers=_auth(actores["bioquimico"]))
    assert solo_admin.status_code == 403


# ---------------------------------------------------------------------------
# Fichas clínicas
# ---------------------------------------------------------------------------


def test_fichas_abm_completo(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])
    paciente = _crear_paciente(client, actores["bioquimico"])

    campos = _afirmar_sobre(
        client.get(f"{API}/fichas-clinicas/campos", headers=bio), 200
    )
    assert {campo["campo"] for campo in campos} >= {"motivo_consulta", "sintomas"}

    ficha = _crear_ficha(client, actores["bioquimico"], paciente["id"])
    assert ficha["version_actual"] == 1
    assert ficha["datos"]["motivo_consulta"] == "Lesión en uña"

    listado = _afirmar_sobre(
        client.get(
            f"{API}/fichas-clinicas",
            params={"paciente_id": paciente["id"]},
            headers=bio,
        ),
        200,
    )
    assert listado["total"] == 1

    modificada = _afirmar_sobre(
        client.patch(
            f"{API}/fichas-clinicas/{ficha['id']}",
            json={"datos": {"sintomas": "Cambio de color y dolor"}},
            headers=bio,
        ),
        200,
    )
    assert modificada["version_actual"] == 2
    assert modificada["datos"]["sintomas"] == "Cambio de color y dolor"

    desconocido = client.patch(
        f"{API}/fichas-clinicas/{ficha['id']}",
        json={"datos": {"inventado": "x"}},
        headers=bio,
    )
    assert desconocido.status_code == 400
    assert desconocido.json()["campo"] == "inventado"

    incompleta = client.post(
        f"{API}/fichas-clinicas",
        json={"paciente_id": paciente["id"], "datos": {"sintomas": "Solo esto"}},
        headers=bio,
    )
    assert incompleta.status_code == 400
    assert incompleta.json()["campo"] == "motivo_consulta"

    paciente_inexistente = client.post(
        f"{API}/fichas-clinicas",
        json={
            "paciente_id": str(uuid.uuid4()),
            "datos": {"motivo_consulta": "X", "sintomas": "Y"},
        },
        headers=bio,
    )
    assert paciente_inexistente.status_code == 404
    assert paciente_inexistente.json() == {"detail": "Paciente no encontrado"}


# ---------------------------------------------------------------------------
# Análisis micológicos
# ---------------------------------------------------------------------------


def test_analisis_ciclo_completo(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])
    paciente = _crear_paciente(client, actores["bioquimico"])
    ficha = _crear_ficha(client, actores["bioquimico"], paciente["id"])
    tipo_analisis = _crear_tipo_analisis(client, actores["admin"])
    tipo_muestra = _crear_tipo_muestra(client, actores["admin"])

    hallazgos = _afirmar_sobre(client.get(f"{API}/tipos-hallazgo", headers=bio), 200)
    assert any(item["codigo"] == "cultivo" for item in hallazgos)

    muestra = _afirmar_sobre(
        client.post(
            f"{API}/muestras",
            json={
                "paciente_id": paciente["id"],
                "ficha_clinica_id": ficha["id"],
                "tipo_analisis_id": tipo_analisis["id"],
                "tipo_muestra_id": tipo_muestra["id"],
                "observaciones": "Uña del pie derecho",
            },
            headers=bio,
        ),
        201,
    )
    analisis = muestra["analisis"]
    assert analisis["estado"] == "pendiente"
    analisis_id = analisis["id"]

    listado = _afirmar_sobre(
        client.get(
            f"{API}/analisis",
            params={"paciente_id": paciente["id"], "estado": "pendiente"},
            headers=bio,
        ),
        200,
    )
    assert listado["total"] == 1

    detalle = _afirmar_sobre(
        client.get(f"{API}/analisis/{analisis_id}", headers=bio), 200
    )
    assert detalle["entrega"] is None

    en_proceso = _afirmar_sobre(
        client.patch(
            f"{API}/analisis/{analisis_id}/estado",
            json={
                "estado": "en_proceso",
                "hallazgos": [
                    {
                        "tipo_hallazgo": "examen_directo",
                        "dato": "Hifas septadas",
                    }
                ],
            },
            headers=bio,
        ),
        200,
    )
    assert en_proceso["estado"] == "en_proceso"
    assert len(en_proceso["hallazgos"]) == 1

    salto_invalido = client.patch(
        f"{API}/analisis/{analisis_id}/estado",
        json={"estado": "pendiente", "hallazgos": []},
        headers=bio,
    )
    assert salto_invalido.status_code == 400
    assert salto_invalido.json()["campo"] == "estado"

    terminado = _afirmar_sobre(
        client.patch(
            f"{API}/analisis/{analisis_id}/estado",
            json={
                "estado": "terminado",
                "hallazgos": [
                    {"tipo_hallazgo": "cultivo", "dato": "Trichophyton rubrum"}
                ],
            },
            headers=bio,
        ),
        200,
    )
    assert terminado["estado"] == "terminado"

    validado = _afirmar_sobre(
        client.post(f"{API}/analisis/{analisis_id}/validar", headers=bio), 200
    )
    assert validado["estado"] == "validado"
    assert validado["entrega"]["informe_generado"] is True
    assert validado["entrega"]["otp_vigente"] is True
    assert validado["entrega"]["descargado"] is False

    reenvio = _afirmar_sobre(
        client.post(f"{API}/analisis/{analisis_id}/reenviar-otp", headers=bio), 200
    )
    assert reenvio["entrega"]["otp_vigente"] is True

    addendum = _afirmar_sobre(
        client.post(
            f"{API}/analisis/{analisis_id}/addendum",
            json={"motivo": "Corrección", "contenido": "Se agrega identificación"},
            headers=bio,
        ),
        200,
    )
    assert addendum["addendum"]["motivo"] == "Corrección"
    assert addendum["version_actual"] == 2

    invalidar_validado = client.post(
        f"{API}/analisis/{analisis_id}/invalidar",
        json={"motivo": "Ya validado"},
        headers=bio,
    )
    assert invalidar_validado.status_code == 400
    assert invalidar_validado.json()["detail"] == (
        "El análisis validado es definitivo y no se invalida"
    )


def test_analisis_rechazo_e_invalidacion(client: TestClient, actores):
    bio = _auth(actores["bioquimico"])
    paciente = _crear_paciente(client, actores["bioquimico"])
    ficha = _crear_ficha(client, actores["bioquimico"], paciente["id"])
    tipo_analisis = _crear_tipo_analisis(client, actores["admin"])
    tipo_muestra = _crear_tipo_muestra(client, actores["admin"])

    muestra = _afirmar_sobre(
        client.post(
            f"{API}/muestras",
            json={
                "paciente_id": paciente["id"],
                "ficha_clinica_id": ficha["id"],
                "tipo_analisis_id": tipo_analisis["id"],
                "tipo_muestra_id": tipo_muestra["id"],
            },
            headers=bio,
        ),
        201,
    )
    pendiente = muestra["analisis"]["id"]

    sin_motivo = client.post(
        f"{API}/analisis/{pendiente}/rechazar",
        json={"motivo": " ", "observacion": "Muestra hemolizada"},
        headers=bio,
    )
    assert sin_motivo.status_code == 400
    assert sin_motivo.json()["campo"] == "motivo"

    rechazado = _afirmar_sobre(
        client.post(
            f"{API}/analisis/{pendiente}/rechazar",
            json={"motivo": "Calidad", "observacion": "Muestra hemolizada"},
            headers=bio,
        ),
        200,
    )
    assert rechazado["estado"] == "invalidado"

    sin_ficha = _crear_paciente(client, actores["bioquimico"])
    respuesta = client.post(
        f"{API}/muestras",
        json={
            "paciente_id": sin_ficha["id"],
            "tipo_analisis_id": tipo_analisis["id"],
            "tipo_muestra_id": tipo_muestra["id"],
        },
        headers=bio,
    )
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "ficha_clinica_id"

    inexistente = client.get(f"{API}/analisis/{uuid.uuid4()}", headers=bio)
    assert inexistente.status_code == 404
    assert inexistente.json() == {"detail": "No se encontró el análisis"}

    estado_invalido = client.get(
        f"{API}/analisis", params={"estado": "otro"}, headers=bio
    )
    assert estado_invalido.status_code == 400
    assert estado_invalido.json()["detail"] == "El estado del análisis no es válido"
