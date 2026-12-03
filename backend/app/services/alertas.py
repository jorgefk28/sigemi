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


def _alertas_vencimiento(db: Session, hoy: date) -> list[AlertaItem]:
    """One item per (insumo, lote) pair inside the expiry window."""
    filas = db.execute(
        select(
            Insumo.id,
            Insumo.nombre,
            Lote.id,
            Lote.numero_lote,
            Lote.fecha_vencimiento,
            Lote.cantidad_actual,
        )
        .join(Lote, Lote.insumo_id == Insumo.id)
        .where(
            *_condiciones_comunes(),
            Lote.cantidad_actual > 0,
            Lote.fecha_vencimiento
            <= func.current_date() + Insumo.dias_alerta_vencimiento,
        )
        .order_by(Lote.fecha_vencimiento, Insumo.nombre)
    ).all()

    from app.services.insumos import stock_actual

    items: list[AlertaItem] = []
    for fila in filas:
        insumo_id, nombre, lote_id, numero, vencimiento, cantidad = fila
        items.append(
            AlertaItem(
                tipo=ALERTA_VENCIMIENTO,
                insumo_id=insumo_id,
                insumo_nombre=nombre,
                stock_actual=stock_actual(db, insumo_id),
                lote_id=lote_id,
                numero_lote=numero,
                fecha_vencimiento=vencimiento,
                cantidad_lote=Decimal(cantidad),
                vencido=vencimiento < hoy,
            )
        )
    return items


def _alertas_stock(db: Session) -> list[AlertaItem]:
    """One item per active insumo whose derived stock reached its threshold."""
    from app.services.insumos import stock_actual

    filas = db.scalars(
        select(Insumo)
        .where(*_condiciones_comunes(), condicion_bajo_umbral())
        .order_by(Insumo.nombre)
    ).all()

    return [
        AlertaItem(
            tipo=ALERTA_STOCK,
            insumo_id=insumo.id,
            insumo_nombre=insumo.nombre,
            stock_actual=stock_actual(db, insumo.id),
        )
        for insumo in filas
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
    vencimiento = _alertas_vencimiento(db, hoy)
    stock = _alertas_stock(db)
    total = len(vencimiento) + len(stock)
    return (vencimiento + stock)[offset : offset + limit], total
