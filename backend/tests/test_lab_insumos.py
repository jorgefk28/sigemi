"""Tests for the insumo endpoints (S3, S4 — UCE-LAB-05/06).

Rules pinned here:

- reading (list and detail) is open to the three roles; creating, modifying
  and deactivating are ``administrador``-only;
- the name is unique case-insensitively **in the service** (A5: level 3
  declares no constraint on ``insumo.nombre``), answering ``400`` with
  ``campo``; the thresholds must be positive, and the category/ubicación
  references must exist (``400`` + ``campo`` each);
- the thresholds default to the UCE-LAB-08 values (1 unidad, 30 días);
- the list answers the repository envelope with the paso-3 filters, including
  the combined ``solo_alertas`` of A7;
- the detail derives stock as SUM(lote.cantidad_actual), flags each lot
  read-time (D2b: ``vencido``/``seleccionable``) and carries the FEFO
  suggestion (RF-18);
- deactivating is logical, audited as ``modificar`` and idempotent.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.audit import Auditoria, CambioAuditoria
from app.models.inventory import (
    CategoriaInsumo,
    Insumo,
    Lote,
    UbicacionAlmacenamiento,
)

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
INSUMOS_URL = f"{settings.api_v1_prefix}/insumos"

HOY = date.today()


def _montar_rutas_lab() -> None:
    """Sew the LAB routers for tests until the integrator wires ``router.py``."""
    from app.api.v1 import categorias_insumos, insumos, movimientos, ubicaciones
    from app.main import app

    montadas = {getattr(ruta, "path", "") for ruta in app.routes}
    if f"{INSUMOS_URL}/alertas" not in montadas:
        app.include_router(insumos.router, prefix=settings.api_v1_prefix)
    if f"{settings.api_v1_prefix}/categorias-insumos" not in montadas:
        app.include_router(categorias_insumos.router, prefix=settings.api_v1_prefix)
    if f"{settings.api_v1_prefix}/ubicaciones-almacenamiento" not in montadas:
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


def _categoria(db: Session, nombre: str = "Reactivos") -> CategoriaInsumo:
    fila = CategoriaInsumo(nombre=nombre)
    db.add(fila)
    db.flush()
    return fila


def _ubicacion(db: Session, nombre: str = "Estante 1") -> UbicacionAlmacenamiento:
    fila = UbicacionAlmacenamiento(nombre=nombre)
    db.add(fila)
    db.flush()
    return fila


def _insumo(
    db: Session,
    categoria: CategoriaInsumo,
    ubicacion: UbicacionAlmacenamiento,
    *,
    nombre: str = "Alcohol 96%",
    umbral: Decimal = Decimal("5"),
    dias: int = 30,
    estado: str = "activo",
) -> Insumo:
    fila = Insumo(
        nombre=nombre,
        unidad_medida="ml",
        categoria_id=categoria.id,
        ubicacion_id=ubicacion.id,
        umbral_minimo=umbral,
        dias_alerta_vencimiento=dias,
        estado=estado,
    )
    db.add(fila)
    db.flush()
    return fila


def _lote(
    db: Session,
    insumo: Insumo,
    numero: str,
    vencimiento: date,
    cantidad: Decimal,
) -> Lote:
    fila = Lote(
        insumo_id=insumo.id,
        numero_lote=numero,
        fecha_ingreso=HOY,
        fecha_vencimiento=vencimiento,
        cantidad_inicial=cantidad,
        cantidad_actual=cantidad,
    )
    db.add(fila)
    db.flush()
    return fila


def _auditorias(db: Session, entidad_id: uuid.UUID) -> list[Auditoria]:
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == "insumo",
                Auditoria.entidad_id == entidad_id,
            )
        )
    )


# --------------------------------------------------------------------------
# S4 — Alta (UCE-LAB-06)
# --------------------------------------------------------------------------


def test_administrador_crea_insumo_con_umbrales_por_defecto(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)

    response = client.post(
        INSUMOS_URL,
        json={
            "nombre": " Alcohol etílico ",
            "descripcion": "Reactive grade",
            "unidad_medida": "ml",
            "categoria_id": str(categoria.id),
            "ubicacion_id": str(ubicacion.id),
        },
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["nombre"] == "Alcohol etílico"
    assert Decimal(cuerpo["umbral_minimo"]) == Decimal("1")  # default LAB-08
    assert cuerpo["dias_alerta_vencimiento"] == 30  # default LAB-08
    assert cuerpo["estado"] == "activo"

    fila = db.get(Insumo, uuid.UUID(cuerpo["id"]))
    assert fila is not None
    eventos = _auditorias(db, fila.id)
    assert [evento.accion for evento in eventos] == ["crear"]


def test_solo_administrador_escribe_el_catalogo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    datos = {
        "nombre": "Azul de lactofenol",
        "unidad_medida": "g",
        "categoria_id": str(categoria.id),
        "ubicacion_id": str(ubicacion.id),
    }

    for roles in (("profesor",), ("bioquimico",)):
        usuario = usuario_factory(roles=roles)
        response = client.post(
            INSUMOS_URL,
            json=datos,
            headers=_headers(_token(client, usuario.correo_electronico)),
        )
        assert response.status_code == 403, (roles, response.text)


def test_alta_rechaza_duplicado_y_campos_invalidos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    _insumo(db, categoria, ubicacion, nombre="Azul de lactofenol")

    base = {
        "nombre": "Otro nombre",
        "unidad_medida": "g",
        "categoria_id": str(categoria.id),
        "ubicacion_id": str(ubicacion.id),
    }

    duplicado = dict(base, nombre="AZUL DE LACTOFENOL")
    respuesta = client.post(INSUMOS_URL, json=duplicado, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "nombre"  # A5: regla en servicio
    assert "Ya existe" in respuesta.json()["detail"]

    vacio = dict(base, nombre="   ")
    respuesta = client.post(INSUMOS_URL, json=vacio, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "nombre"

    umbral = dict(base, umbral_minimo=0)
    respuesta = client.post(INSUMOS_URL, json=umbral, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "umbral_minimo"

    dias = dict(base, dias_alerta_vencimiento=0)
    respuesta = client.post(INSUMOS_URL, json=dias, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "dias_alerta_vencimiento"

    categoria_mala = dict(base, categoria_id=str(uuid.uuid4()))
    respuesta = client.post(INSUMOS_URL, json=categoria_mala, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "categoria_id"

    ubicacion_mala = dict(base, ubicacion_id=str(uuid.uuid4()))
    respuesta = client.post(INSUMOS_URL, json=ubicacion_mala, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "ubicacion_id"

    unidad_vacia = dict(base, unidad_medida="  ")
    respuesta = client.post(INSUMOS_URL, json=unidad_vacia, headers=headers)
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "unidad_medida"


# --------------------------------------------------------------------------
# S3 — Listado y detalle (UCE-LAB-05)
# --------------------------------------------------------------------------


def test_los_tres_roles_leen_el_inventario(
    client: TestClient, db: Session, usuario_factory
) -> None:
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    _insumo(db, categoria, ubicacion)

    for roles in (("bioquimico",), ("profesor",), ("administrador",)):
        usuario = usuario_factory(roles=roles)
        response = client.get(
            INSUMOS_URL, headers=_headers(_token(client, usuario.correo_electronico))
        )
        assert response.status_code == 200, (roles, response.text)
        cuerpo = response.json()
        assert set(cuerpo) == {"items", "total", "limit", "offset"}
        assert cuerpo["limit"] == 20
        assert cuerpo["total"] >= 1


def test_filtros_del_inventario(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    reactivos = _categoria(db, "Reactivos")
    descartables = _categoria(db, "Descartables")
    ubicacion = _ubicacion(db)
    _insumo(db, reactivos, ubicacion, nombre="Azul de lactofenol")
    _insumo(db, descartables, ubicacion, nombre="Guantes de nitrilo")
    _insumo(db, reactivos, ubicacion, nombre="Agar Sabouraud", estado="inactivo")

    por_texto = client.get(INSUMOS_URL, params={"q": "guantes"}, headers=headers).json()
    assert [item["nombre"] for item in por_texto["items"]] == ["Guantes de nitrilo"]

    por_categoria = client.get(
        INSUMOS_URL, params={"categoria_id": str(descartables.id)}, headers=headers
    ).json()
    assert [item["nombre"] for item in por_categoria["items"]] == ["Guantes de nitrilo"]

    por_estado = client.get(
        INSUMOS_URL, params={"estado": "inactivo"}, headers=headers
    ).json()
    assert [item["nombre"] for item in por_estado["items"]] == ["Agar Sabouraud"]

    invalido = client.get(INSUMOS_URL, params={"estado": "roto"}, headers=headers)
    assert invalido.status_code == 400
    assert "activo o inactivo" in invalido.json()["detail"]


def test_solo_alertas_filtra_por_vencer_o_agotar(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A7: un único parámetro cubre el «próximos a vencer O agotar» del paso 3."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)

    saludable = _insumo(db, categoria, ubicacion, nombre="Saludable")
    _lote(db, saludable, "L-sano", HOY + timedelta(days=200), Decimal("50"))

    agotado = _insumo(
        db, categoria, ubicacion, nombre="Por agotar", umbral=Decimal("10")
    )
    _lote(db, agotado, "L-bajo", HOY + timedelta(days=200), Decimal("2"))

    por_vencer = _insumo(db, categoria, ubicacion, nombre="Por vencer")
    _lote(db, por_vencer, "L-vence", HOY + timedelta(days=3), Decimal("50"))

    respuesta = client.get(INSUMOS_URL, params={"solo_alertas": True}, headers=headers)
    assert respuesta.status_code == 200, respuesta.text
    nombres = {item["nombre"] for item in respuesta.json()["items"]}
    assert nombres == {"Por agotar", "Por vencer"}


def test_detalle_deriva_stock_y_sugiere_fefo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    insumo = _insumo(db, categoria, ubicacion, nombre="Agar Sabouraud")
    lejano = _lote(db, insumo, "L-60", HOY + timedelta(days=60), Decimal("20"))
    cercano = _lote(db, insumo, "L-5", HOY + timedelta(days=5), Decimal("10"))
    _lote(db, insumo, "L-vencido", HOY - timedelta(days=1), Decimal("3"))

    response = client.get(
        f"{INSUMOS_URL}/{insumo.id}",
        headers=_headers(_token(client, profesor.correo_electronico)),
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert Decimal(cuerpo["stock_actual"]) == Decimal("33")
    assert cuerpo["categoria_nombre"] == "Reactivos"
    assert cuerpo["ubicacion_nombre"] == "Estante 1"

    lotes = {lote["numero_lote"]: lote for lote in cuerpo["lotes"]}
    assert lotes["L-5"]["seleccionable"] is True
    assert lotes["L-60"]["seleccionable"] is True
    assert lotes["L-vencido"]["vencido"] is True  # D2b: no seleccionable
    assert lotes["L-vencido"]["seleccionable"] is False

    # RF-18: la sugerencia es el vencimiento más próximo con stock.
    assert cuerpo["lote_sugerido"]["id"] == str(cercano.id)
    assert cuerpo["lote_sugerido"]["numero_lote"] == "L-5"
    assert lejano.id != uuid.UUID(cuerpo["lote_sugerido"]["id"])


def test_detalle_de_insumo_inexistente_da_404(
    client: TestClient, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    response = client.get(
        f"{INSUMOS_URL}/{uuid.uuid4()}",
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "El insumo no existe"


# --------------------------------------------------------------------------
# S4 — Modificación y baja lógica
# --------------------------------------------------------------------------


def test_administrador_modifica_insumo_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria = _categoria(db)
    otra_categoria = _categoria(db, "Otra categoría")
    ubicacion = _ubicacion(db)
    insumo = _insumo(db, categoria, ubicacion, umbral=Decimal("5"), dias=30)

    response = client.patch(
        f"{INSUMOS_URL}/{insumo.id}",
        json={
            "umbral_minimo": 8,
            "dias_alerta_vencimiento": 15,
            "categoria_id": str(otra_categoria.id),
            "descripcion": "",
        },
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert Decimal(cuerpo["umbral_minimo"]) == Decimal("8")
    assert cuerpo["dias_alerta_vencimiento"] == 15
    assert cuerpo["categoria_id"] == str(otra_categoria.id)
    assert cuerpo["descripcion"] is None

    eventos = _auditorias(db, insumo.id)
    modificaciones = [evento for evento in eventos if evento.accion == "modificar"]
    assert len(modificaciones) == 1
    detalles = list(
        db.scalars(
            select(CambioAuditoria).where(
                CambioAuditoria.auditoria_id == modificaciones[0].id
            )
        )
    )
    campos = {detalle.campo for detalle in detalles}
    assert {"umbral_minimo", "dias_alerta_vencimiento", "categoria_id"} <= campos


def test_modificacion_rechaza_duplicado_y_campos_invalidos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    _insumo(db, categoria, ubicacion, nombre="Ocupado")
    insumo = _insumo(db, categoria, ubicacion, nombre="Libre")

    duplicado = client.patch(
        f"{INSUMOS_URL}/{insumo.id}", json={"nombre": "ocupado"}, headers=headers
    )
    assert duplicado.status_code == 400
    assert duplicado.json()["campo"] == "nombre"

    umbral = client.patch(
        f"{INSUMOS_URL}/{insumo.id}", json={"umbral_minimo": -1}, headers=headers
    )
    assert umbral.status_code == 400
    assert umbral.json()["campo"] == "umbral_minimo"

    vacio = client.patch(f"{INSUMOS_URL}/{insumo.id}", json={}, headers=headers)
    assert vacio.status_code == 400
    assert "No se enviaron campos" in vacio.json()["detail"]


def test_baja_logica_de_insumo_audita_y_es_idempotente(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria = _categoria(db)
    ubicacion = _ubicacion(db)
    insumo = _insumo(db, categoria, ubicacion)
    _lote(db, insumo, "L-1", HOY + timedelta(days=30), Decimal("4"))
    headers = _headers(_token(client, administrador.correo_electronico))

    primera = client.post(f"{INSUMOS_URL}/{insumo.id}/baja", headers=headers)
    assert primera.status_code == 200, primera.text
    assert primera.json()["estado"] == "inactivo"
    assert db.get(Insumo, insumo.id) is not None  # conserva la fila y sus lotes
    assert len(list(db.scalars(select(Lote).where(Lote.insumo_id == insumo.id)))) == 1

    segunda = client.post(f"{INSUMOS_URL}/{insumo.id}/baja", headers=headers)
    assert segunda.status_code == 200

    eventos = _auditorias(db, insumo.id)
    assert [evento.accion for evento in eventos] == ["modificar"]
