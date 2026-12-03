"""RF-09 alert computation: stock under threshold and expiring lots (S10).

Two definitions, both derived at read time — nothing is persisted:

- **stock**: the insumo's derived stock (SUM ``lote.cantidad_actual``) is at or
  below ``umbral_minimo`` (RF-09 «alcance un umbral mínimo»); reaching zero is
  the extreme case, so an agotado insumo alerts too.
- **vencimiento**: a lot with stock whose ``fecha_vencimiento`` is inside the
  insumo's ``dias_alerta_vencimiento`` window. The window has no lower bound on
  purpose: a lot already past its expiry is the extreme case of the same alert,
  and hiding it would make unusable stock invisible (D2b made expired lots
  unselectable, not unreportable).

Both are restricted to active insumos: a deactivated insumo is out of the
operational inventory (UCE-LAB-06 postcondición) and must not drive purchasing
or disposal actions. The ``estado`` column of the lot is never consulted (A4).

Every item carries the insumo's thresholds and unit, so LAB-U12 and the Panel
render the comparison («stock 2 de mínimo 5») without a second request.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.orm import Session

from app.models.enums import EstadoActivo
from app.models.inventory import Insumo, Lote
from app.schemas.insumos import AlertaItem

ALERTA_STOCK = "stock"
ALERTA_VENCIMIENTO = "vencimiento"

#: What a vencimiento alert item says when the lot already expired.
MENSAJE_VENCIDO = "Vencido — no utilizable"


def _stock_subquery():
    """SUM(lote.cantidad_actual) correlated to each ``Insumo`` row."""
    return (
        select(func.coalesce(func.sum(Lote.cantidad_actual), 0))
        .where(Lote.insumo_id == Insumo.id)
        .scalar_subquery()
    )


def condicion_bajo_umbral() -> ColumnElement[bool]:
    """The stock alert condition, usable inside any ``Insumo`` query."""
    return _stock_subquery() <= Insumo.umbral_minimo


def condicion_vencimiento() -> ColumnElement[bool]:
    """The vencimiento alert condition: a stocked lot inside its window."""
    return exists(
        select(Lote.id).where(
            Lote.insumo_id == Insumo.id,
            Lote.cantidad_actual > 0,
            Lote.fecha_vencimiento
            <= func.current_date() + Insumo.dias_alerta_vencimiento,
        )
    )


def _condiciones_comunes() -> list:
    return [Insumo.estado == EstadoActivo.ACTIVO.value]


def stocks(db: Session, insumos: list[Insumo]) -> dict:
    """Bulk derived stock for the insumos of the feed."""
    from app.services.insumos import stocks_de_insumos

    return stocks_de_insumos(db, [insumo.id for insumo in insumos])


def _alertas_vencimiento(db: Session, hoy: date, stocks_map: dict) -> list[AlertaItem]:
    """One item per (insumo, lote) pair inside the expiry window."""
    filas = db.execute(
        select(Insumo, Lote)
        .join(Lote, Lote.insumo_id == Insumo.id)
        .where(
            *_condiciones_comunes(),
            Lote.cantidad_actual > 0,
            Lote.fecha_vencimiento
            <= func.current_date() + Insumo.dias_alerta_vencimiento,
        )
        .order_by(Lote.fecha_vencimiento, Insumo.nombre)
    ).all()

    return [
        AlertaItem(
            tipo=ALERTA_VENCIMIENTO,
            insumo_id=insumo.id,
            insumo_nombre=insumo.nombre,
            unidad_medida=insumo.unidad_medida,
            stock_actual=stocks_map.get(insumo.id, Decimal("0")),
            umbral_minimo=insumo.umbral_minimo,
            dias_alerta_vencimiento=insumo.dias_alerta_vencimiento,
            lote_id=lote.id,
            numero_lote=lote.numero_lote,
            fecha_vencimiento=lote.fecha_vencimiento,
            cantidad_lote=Decimal(lote.cantidad_actual),
            vencido=lote.fecha_vencimiento < hoy,
        )
        for insumo, lote in filas
    ]


def _alertas_stock(db: Session, stocks_map: dict) -> list[AlertaItem]:
    """One item per active insumo whose derived stock reached its threshold."""
    insumos = db.scalars(
        select(Insumo)
        .where(*_condiciones_comunes(), condicion_bajo_umbral())
        .order_by(Insumo.nombre)
    ).all()

    return [
        AlertaItem(
            tipo=ALERTA_STOCK,
            insumo_id=insumo.id,
            insumo_nombre=insumo.nombre,
            unidad_medida=insumo.unidad_medida,
            stock_actual=stocks_map.get(insumo.id, Decimal("0")),
            umbral_minimo=insumo.umbral_minimo,
            dias_alerta_vencimiento=insumo.dias_alerta_vencimiento,
        )
        for insumo in insumos
    ]


def listar_alertas(
    db: Session, limit: int, offset: int
) -> tuple[list[AlertaItem], int]:
    """The alert feed of LAB-U12 and the Panel (UCE-LAB-17 pasos 3-5).

    Vencimiento alerts come first (most urgent expiry at the top, including
    already-expired lots), then stock alerts by insumo name. The merged feed is
    sliced in Python: the two families have different shapes and a lab
    inventory is far below the size where a SQL UNION would pay for itself.
    """
    hoy = date.today()
    activos = list(db.scalars(select(Insumo).where(*_condiciones_comunes())).all())
    stocks_map = stocks(db, activos)

    vencimiento = _alertas_vencimiento(db, hoy, stocks_map)
    stock = _alertas_stock(db, stocks_map)
    total = len(vencimiento) + len(stock)
    return (vencimiento + stock)[offset : offset + limit], total
