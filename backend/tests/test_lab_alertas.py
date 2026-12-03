"""Tests for thresholds and the RF-09 alert feed (S6, S10).

Rules pinned here (UCE-LAB-08, UCE-LAB-17):

- thresholds are ``administrador``-only, must be positive (``400`` + ``campo``)
  and the insumo must exist (``404``); the change audits ``modificar`` and the
  feed recomputes with the values that survive (postcondición de LAB-08);
- the stock alert fires when the derived stock reaches ``umbral_minimo``
  (zero stock included — an insumo with no lots is below its minimum);
- the vencimiento alert fires for lots with stock inside the insumo's
  ``dias_alerta_vencimiento`` window; a lot already past its expiry is the
  extreme case of the same alert and stays visible (``vencido: true``), while
  a deactivated insumo never alerts (its inventory is out of operation);
- the feed is read-only for the three roles and answers the list envelope.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.inventory import CategoriaInsumo, Insumo, UbicacionAlmacenamiento

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
ALERTAS_URL = f"{settings.api_v1_prefix}/insumos/alertas"
INSUMOS_URL = f"{settings.api_v1_prefix}/insumos"

HOY = date.today()


def _montar_rutas_lab() -> None:
    """Sew the LAB routers for tests until the integrator wires ``router.py``."""
    from app.api.v1 import categorias_insumos, insumos, movimientos, ubicaciones
    from app.main import app

    montadas = {getattr(ruta, "path", "") for ruta in app.routes}
    if f"{ALERTAS_URL}" not in montadas:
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


def _base(db: Session):
    categoria = CategoriaInsumo(nombre="Reactivos")
    ubicacion = UbicacionAlmacenamiento(nombre="Estante 1")
    db.add_all([categoria, ubicacion])
    db.flush()
    return categoria, ubicacion


def _insumo(
    db: Session,
    categoria: CategoriaInsumo,
    ubicacion: UbicacionAlmacenamiento,
    *,
    nombre: str,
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


def _lote(db: Session, insumo: Insumo, numero: str, vencimiento, cantidad) -> None:
    from app.models.inventory import Lote

    db.add(
        Lote(
            insumo_id=insumo.id,
            numero_lote=numero,
            fecha_ingreso=HOY,
            fecha_vencimiento=vencimiento,
            cantidad_inicial=cantidad,
            cantidad_actual=cantidad,
        )
    )
    db.flush()


# --------------------------------------------------------------------------
# S6 — Umbrales (UCE-LAB-08)
# --------------------------------------------------------------------------


def test_administrador_actualiza_umbrales_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria, ubicacion = _base(db)
    insumo = _insumo(db, categoria, ubicacion, nombre="Azul de lactofenol")

    response = client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales",
        json={"umbral_minimo": 8, "dias_alerta_vencimiento": 15},
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert cuerpo["id"] == str(insumo.id)
    assert Decimal(cuerpo["umbral_minimo"]) == Decimal("8")
    assert cuerpo["dias_alerta_vencimiento"] == 15

    fila = db.get(Insumo, insumo.id)
    assert fila is not None
    assert fila.umbral_minimo == Decimal("8")

    from app.models.audit import Auditoria

    eventos = list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == "insumo",
                Auditoria.entidad_id == insumo.id,
                Auditoria.accion == "modificar",
            )
        )
    )
    assert len(eventos) == 1


def test_umbrales_invalidos_rechazan_con_campo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria, ubicacion = _base(db)
    insumo = _insumo(db, categoria, ubicacion, nombre="Agar Sabouraud")

    umbral = client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales",
        json={"umbral_minimo": 0},
        headers=headers,
    )
    assert umbral.status_code == 400, umbral.text
    assert umbral.json()["campo"] == "umbral_minimo"

    dias = client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales",
        json={"dias_alerta_vencimiento": -3},
        headers=headers,
    )
    assert dias.status_code == 400
    assert dias.json()["campo"] == "dias_alerta_vencimiento"

    vacio = client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales", json={}, headers=headers
    )
    assert vacio.status_code == 400
    assert "No se enviaron campos" in vacio.json()["detail"]

    inexistente = client.patch(
        f"{INSUMOS_URL}/{uuid.uuid4()}/umbrales",
        json={"umbral_minimo": 2},
        headers=headers,
    )
    assert inexistente.status_code == 404


def test_solo_administrador_configura_umbrales(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    categoria, ubicacion = _base(db)
    insumo = _insumo(db, categoria, ubicacion, nombre="Alcohol 96%")

    response = client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales",
        json={"umbral_minimo": 2},
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )
    assert response.status_code == 403


def test_los_umbrales_vigentes_recalculan_las_alertas(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """UCE-LAB-08 paso 7: el feed refleja los umbrales que sobreviven acá."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria, ubicacion = _base(db)
    insumo = _insumo(db, categoria, ubicacion, nombre="Tinta de China", dias=30)
    _lote(db, insumo, "L-25", HOY + timedelta(days=25), Decimal("50"))

    con_dias_30 = client.get(ALERTAS_URL, headers=headers).json()
    numeros = {item["numero_lote"] for item in con_dias_30["items"] if item["lote_id"]}
    assert "L-25" in numeros  # dentro de la ventana de 30 días

    client.patch(
        f"{INSUMOS_URL}/{insumo.id}/umbrales",
        json={"dias_alerta_vencimiento": 10},
        headers=headers,
    )

    con_dias_10 = client.get(ALERTAS_URL, headers=headers).json()
    numeros = {item["numero_lote"] for item in con_dias_10["items"] if item["lote_id"]}
    assert "L-25" not in numeros  # la ventana vigente lo excluye


# --------------------------------------------------------------------------
# S10 — Alertas (UCE-LAB-17, RF-09)
# --------------------------------------------------------------------------


def test_los_tres_roles_ven_el_sobre_de_alertas(
    client: TestClient, usuario_factory
) -> None:
    for roles in (("bioquimico",), ("profesor",), ("administrador",)):
        usuario = usuario_factory(roles=roles)
        response = client.get(
            ALERTAS_URL, headers=_headers(_token(client, usuario.correo_electronico))
        )
        assert response.status_code == 200, (roles, response.text)
        assert set(response.json()) == {"items", "total", "limit", "offset"}


def test_alerta_de_stock_por_debajo_del_umbral(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Incluye el caso agotado: un insumo sin lotes está bajo su mínimo."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    categoria, ubicacion = _base(db)
    _insumo(db, categoria, ubicacion, nombre="Sin stock", umbral=Decimal("1"))

    response = client.get(
        ALERTAS_URL, headers=_headers(_token(client, bioquimico.correo_electronico))
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert cuerpo["total"] == 1
    item = cuerpo["items"][0]
    assert item["tipo"] == "stock"
    assert item["insumo_nombre"] == "Sin stock"
    assert Decimal(item["stock_actual"]) == Decimal("0")
    assert item["lote_id"] is None  # la alerta de stock es por insumo


def test_alertas_de_vencimiento_con_ventana_y_vencidos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """La ventana no tiene cota inferior: el vencido es el caso extremo."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria, ubicacion = _base(db)

    dentro = _insumo(db, categoria, ubicacion, nombre="Por vencer")
    _lote(db, dentro, "L-vence", HOY + timedelta(days=3), Decimal("10"))

    vencido = _insumo(
        db, categoria, ubicacion, nombre="Ya vencido", umbral=Decimal("0")
    )
    _lote(db, vencido, "L-vencio", HOY - timedelta(days=2), Decimal("4"))

    lejos = _insumo(db, categoria, ubicacion, nombre="Lejos de vencer")
    _lote(db, lejos, "L-lejos", HOY + timedelta(days=200), Decimal("10"))

    cuerpo = client.get(ALERTAS_URL, headers=headers).json()

    # umbral 0 => el vencido no dispara además la alerta de stock.
    numeros = {item["numero_lote"]: item for item in cuerpo["items"]}
    assert set(numeros) == {"L-vence", "L-vencio"}
    assert numeros["L-vence"]["tipo"] == "vencimiento"
    assert numeros["L-vence"]["vencido"] is False
    assert numeros["L-vencio"]["vencido"] is True
    assert numeros["L-vencio"]["fecha_vencimiento"] == str(HOY - timedelta(days=2))


def test_insumo_inactivo_no_alerta(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    categoria, ubicacion = _base(db)
    insumo = _insumo(
        db, categoria, ubicacion, nombre="Retirado del uso", estado="inactivo"
    )
    _lote(db, insumo, "L-vence", HOY + timedelta(days=1), Decimal("10"))

    cuerpo = client.get(
        ALERTAS_URL, headers=_headers(_token(client, administrador.correo_electronico))
    ).json()

    assert cuerpo["total"] == 0
    assert cuerpo["items"] == []


def test_feed_ordenado_y_paginado(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Vencimiento primero (urgencia creciente), después stock por nombre."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    categoria, ubicacion = _base(db)

    dentro = _insumo(db, categoria, ubicacion, nombre="B-por-vencer")
    _lote(db, dentro, "L-3", HOY + timedelta(days=3), Decimal("10"))
    _insumo(db, categoria, ubicacion, nombre="A-stock", umbral=Decimal("9"))
    _insumo(db, categoria, ubicacion, nombre="C-stock", umbral=Decimal("9"))
    _lote(
        db,
        _insumo(db, categoria, ubicacion, nombre="D-stock", umbral=Decimal("9")),
        "L-x",
        HOY + timedelta(days=300),
        Decimal("2"),
    )

    primera = client.get(ALERTAS_URL, params={"limit": 2}, headers=headers).json()
    assert [item["insumo_nombre"] for item in primera["items"]] == [
        "B-por-vencer",
        "A-stock",
    ]
    assert primera["total"] == 4

    segunda = client.get(
        ALERTAS_URL, params={"limit": 2, "offset": 2}, headers=headers
    ).json()
    assert [item["insumo_nombre"] for item in segunda["items"]] == [
        "C-stock",
        "D-stock",
    ]
