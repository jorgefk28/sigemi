"""Tests for the LAB catalogs: categorías de insumos y ubicaciones (S8).

Rules pinned here (UCE-LAB-12, RF-17):

- reading is open to the three roles (A6: the selectors of S1/S2/S4 and the
  «tipo» filter of S3 consume both catalogs); mutations are
  ``administrador``-only, and a tokenless request answers the shared ``401``;
- the name is trimmed, cannot be blank and is unique case-insensitively, and
  the duplicate answers ``400`` + ``campo = "nombre"`` (excepción paso 5);
- deactivating is logical and idempotent: the row survives so historical
  insumos keep resolving their category (excepción paso 6), and a second click
  adds no audit row;
- every mutation writes its audit row with the ``inventario`` module tag.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.audit import Auditoria, CambioAuditoria
from app.models.inventory import CategoriaInsumo, UbicacionAlmacenamiento

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
CATEGORIAS_URL = f"{settings.api_v1_prefix}/categorias-insumos"
UBICACIONES_URL = f"{settings.api_v1_prefix}/ubicaciones-almacenamiento"


def _montar_rutas_lab() -> None:
    """Sew the LAB routers for tests until the integrator wires ``router.py``.

    Idempotent: once the real sewing exists the sentinels skip every include.
    """
    from app.api.v1 import categorias_insumos, insumos, movimientos, ubicaciones
    from app.main import app

    montadas = {getattr(ruta, "path", "") for ruta in app.routes}
    if f"{settings.api_v1_prefix}/insumos/alertas" not in montadas:
        app.include_router(insumos.router, prefix=settings.api_v1_prefix)
    if f"{CATEGORIAS_URL}" not in montadas:
        app.include_router(categorias_insumos.router, prefix=settings.api_v1_prefix)
    if f"{UBICACIONES_URL}" not in montadas:
        app.include_router(ubicaciones.router, prefix=settings.api_v1_prefix)
    if f"{settings.api_v1_prefix}/movimientos-inventario" not in montadas:
        app.include_router(movimientos.router, prefix=settings.api_v1_prefix)


_montar_rutas_lab()


def _token(client: TestClient, correo: str) -> str:
    response = client.post(
        LOGIN_URL, data={"username": correo, "password": "Secreta123"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auditorias(db: Session, entidad: str, entidad_id: uuid.UUID) -> list[Auditoria]:
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == entidad,
                Auditoria.entidad_id == entidad_id,
            )
        )
    )


def _crear_categoria(db: Session, nombre: str, *, estado: str = "activo"):
    fila = CategoriaInsumo(nombre=nombre, estado=estado)
    db.add(fila)
    db.flush()
    return fila


def _crear_ubicacion(db: Session, nombre: str, *, estado: str = "activo"):
    fila = UbicacionAlmacenamiento(nombre=nombre, estado=estado)
    db.add(fila)
    db.flush()
    return fila


# --------------------------------------------------------------------------
# Categorías: lectura (UCE-LAB-12 paso 2, asunción A6)
# --------------------------------------------------------------------------


def test_los_tres_roles_leen_categorias(
    client: TestClient, db: Session, usuario_factory
) -> None:
    _crear_categoria(db, "Reactivos de tinción")

    for roles in (("bioquimico",), ("profesor",), ("administrador",)):
        usuario = usuario_factory(roles=roles)
        response = client.get(
            CATEGORIAS_URL, headers=_headers(_token(client, usuario.correo_electronico))
        )
        assert response.status_code == 200, (roles, response.text)
        cuerpo = response.json()
        assert set(cuerpo) == {"items", "total", "limit", "offset"}
        assert cuerpo["total"] >= 1
        assert cuerpo["limit"] == 20
        assert {item["nombre"] for item in cuerpo["items"]} >= {"Reactivos de tinción"}


def test_sin_token_responde_401_en_categorias(client: TestClient) -> None:
    assert client.get(CATEGORIAS_URL).status_code == 401


def test_filtros_de_categorias_por_texto_y_estado(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    _crear_categoria(db, "Medios de cultivo")
    _crear_categoria(db, "Colorantes", estado="inactivo")

    por_texto = client.get(
        CATEGORIAS_URL, params={"q": "cultivo"}, headers=headers
    ).json()
    assert [item["nombre"] for item in por_texto["items"]] == ["Medios de cultivo"]

    por_estado = client.get(
        CATEGORIAS_URL, params={"estado": "inactivo"}, headers=headers
    ).json()
    assert [item["nombre"] for item in por_estado["items"]] == ["Colorantes"]

    invalido = client.get(CATEGORIAS_URL, params={"estado": "borrado"}, headers=headers)
    assert invalido.status_code == 400
    assert "activo o inactivo" in invalido.json()["detail"]


# --------------------------------------------------------------------------
# Categorías: escritura (RF-17 «el Administrador gestiona»)
# --------------------------------------------------------------------------


def test_roles_menores_no_crean_categorias(client: TestClient, usuario_factory) -> None:
    for roles in (("profesor",), ("bioquimico",)):
        usuario = usuario_factory(roles=roles)
        response = client.post(
            CATEGORIAS_URL,
            json={"nombre": "Descartables"},
            headers=_headers(_token(client, usuario.correo_electronico)),
        )
        assert response.status_code == 403, (roles, response.text)


def test_administrador_crea_categoria_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))

    response = client.post(
        CATEGORIAS_URL,
        json={"nombre": "  Colorantes  ", "descripcion": " VOC "},
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["nombre"] == "Colorantes"  # trimmed
    assert cuerpo["descripcion"] == "VOC"
    assert cuerpo["estado"] == "activo"

    fila = db.get(CategoriaInsumo, uuid.UUID(cuerpo["id"]))
    assert fila is not None and fila.nombre == "Colorantes"

    eventos = _auditorias(db, "categoria_insumo", fila.id)
    assert len(eventos) == 1
    assert eventos[0].accion == "crear"
    assert eventos[0].usuario_id == administrador.id
    assert eventos[0].modulo == "inventario"


def test_nombre_de_categoria_duplicado_o_vacio(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _crear_categoria(db, "Medios de cultivo")

    duplicado = client.post(
        CATEGORIAS_URL, json={"nombre": "MEDIOS DE CULTIVO"}, headers=headers
    )
    assert duplicado.status_code == 400, duplicado.text
    assert duplicado.json()["campo"] == "nombre"
    assert "Ya existe" in duplicado.json()["detail"]

    vacio = client.post(CATEGORIAS_URL, json={"nombre": "   "}, headers=headers)
    assert vacio.status_code == 400
    assert vacio.json()["campo"] == "nombre"


def test_administrador_modifica_categoria_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria = _crear_categoria(db, "Reactivos varios")

    response = client.patch(
        f"{CATEGORIAS_URL}/{categoria.id}",
        json={"nombre": "Reactivos generales", "descripcion": ""},
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 200, response.text
    assert response.json()["nombre"] == "Reactivos generales"
    # An empty string clears the optional description (repo PATCH convention).
    assert response.json()["descripcion"] is None

    eventos = _auditorias(db, "categoria_insumo", categoria.id)
    modificaciones = [evento for evento in eventos if evento.accion == "modificar"]
    assert len(modificaciones) == 1
    detalles = list(
        db.scalars(
            select(CambioAuditoria).where(
                CambioAuditoria.auditoria_id == modificaciones[0].id
            )
        )
    )
    cambios = {(detalle.campo, detalle.valor_nuevo) for detalle in detalles}
    assert ("nombre", "Reactivos generales") in cambios


def test_baja_logica_de_categoria_conserva_la_fila(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria = _crear_categoria(db, "Descartables")
    headers = _headers(_token(client, administrador.correo_electronico))

    primera = client.post(f"{CATEGORIAS_URL}/{categoria.id}/baja", headers=headers)
    assert primera.status_code == 200, primera.text
    assert primera.json()["estado"] == "inactivo"
    assert db.get(CategoriaInsumo, categoria.id) is not None  # baja lógica

    segunda = client.post(f"{CATEGORIAS_URL}/{categoria.id}/baja", headers=headers)
    assert segunda.status_code == 200  # idempotente
    eventos = _auditorias(db, "categoria_insumo", categoria.id)
    assert len(eventos) == 1  # el segundo clic no audita
    assert eventos[0].accion == "modificar"


# --------------------------------------------------------------------------
# Ubicaciones (RF-17 directo, hueco G4)
# --------------------------------------------------------------------------


def test_ubicaciones_se_leen_con_tres_roles_y_administra_administrador(
    client: TestClient, db: Session, usuario_factory
) -> None:
    _crear_ubicacion(db, "Heladera 4 °C")
    lector = usuario_factory(roles=("profesor",))
    respuesta = client.get(
        UBICACIONES_URL, headers=_headers(_token(client, lector.correo_electronico))
    )
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["total"] >= 1

    bioquimico = usuario_factory(roles=("bioquimico",))
    creacion = client.post(
        UBICACIONES_URL,
        json={"nombre": "Estantería A"},
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )
    assert creacion.status_code == 403

    administrador = usuario_factory(roles=("administrador",))
    creacion = client.post(
        UBICACIONES_URL,
        json={"nombre": "Estantería A"},
        headers=_headers(_token(client, administrador.correo_electronico)),
    )
    assert creacion.status_code == 201, creacion.text

    duplicado = client.post(
        UBICACIONES_URL,
        json={"nombre": "heladera 4 °c"},
        headers=_headers(_token(client, administrador.correo_electronico)),
    )
    assert duplicado.status_code == 400
    assert duplicado.json()["campo"] == "nombre"


def test_baja_logica_de_ubicacion_es_idempotente_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    ubicacion = _crear_ubicacion(db, "Freezer −20 °C")
    headers = _headers(_token(client, administrador.correo_electronico))

    primera = client.post(f"{UBICACIONES_URL}/{ubicacion.id}/baja", headers=headers)
    assert primera.status_code == 200, primera.text
    assert primera.json()["estado"] == "inactivo"
    assert db.get(UbicacionAlmacenamiento, ubicacion.id) is not None

    segunda = client.post(f"{UBICACIONES_URL}/{ubicacion.id}/baja", headers=headers)
    assert segunda.status_code == 200

    eventos = _auditorias(db, "ubicacion_almacenamiento", ubicacion.id)
    assert len(eventos) == 1
    assert eventos[0].accion == "modificar"
