"""Inventory movement schemas: ingreso, retiro, devolución, trazabilidad.

Backs S1, S2, S5 and S7. Quantities travel as ``Decimal`` (JSON strings).

The screens' client (frozen against A8) uses **one** ``POST
/movimientos-inventario`` with a discriminated body (``tipo_movimiento``) and
renders one row type for every movement, so ``MovimientoFila`` is both the
trazabilidad row and the write response: it carries the joined display fields
(``usuario_nombre``, ``insumo_nombre``, ``unidad_medida``, ``ubicacion_nombre``)
and the composed ``analisis_destino`` — level 3 has no analysis code column, so
the label is built by the backend.

The three dedicated sub-paths (``/ingresos``, ``/retiros``, ``/devoluciones``)
stay because they are the readable surface of the same services; they answer
the same row plus their own extras (``alertas`` for the retiro's paso 6,
``aviso`` for the devolución's level-1 warning).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.schemas.access import Paginacion


class MovimientoRead(BaseModel):
    """One ``movimiento_inventario`` row exactly as written."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lote_id: uuid.UUID
    usuario_id: uuid.UUID
    ubicacion_id: uuid.UUID
    analisis_id: uuid.UUID | None
    devolucion_referencia_id: uuid.UUID | None
    tipo_movimiento: str
    cantidad: Decimal
    practica_educativa: bool
    fecha: datetime


class MovimientoFila(MovimientoRead):
    """One row of the chronological table (UCE-LAB-07 postcondición).

    The postcondición names fecha, tipo de movimiento, usuario, cantidad, lote
    afectado and the análisis/práctica destino, plus the devolución reference
    (nivel 3 L460). The display fields are joined so the table needs no second
    request.
    """

    usuario_nombre: str
    numero_lote: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    unidad_medida: str
    ubicacion_nombre: str
    analisis_destino: str | None = None


class IngresoCreate(BaseModel):
    """Payload for a lot ingress (UCE-LAB-01 paso 2).

    ``fecha_ingreso`` is the server's date; the caller only declares the
    expiry. The ubicación is recorded on the movement, not on the lot.
    """

    insumo_id: uuid.UUID
    numero_lote: str
    fecha_vencimiento: date
    cantidad: Decimal
    ubicacion_id: uuid.UUID


class RetiroCreate(BaseModel):
    """Payload for a withdrawal (UCE-LAB-02 paso 2).

    The destination is the analysis OR the educational practice: exactly one
    of ``analisis_id`` / ``practica_educativa`` must travel (nivel 3 L459-466).
    ``insumo_id`` is optional: when absent the service resolves it from the lot.
    """

    lote_id: uuid.UUID
    cantidad: Decimal
    ubicacion_id: uuid.UUID
    insumo_id: uuid.UUID | None = None
    analisis_id: uuid.UUID | None = None
    practica_educativa: bool = False


class RetiroRead(MovimientoFila):
    """The registered retiro plus the alerts the paso 6 asks to show."""

    alertas: list[str]


class DevolucionCreate(BaseModel):
    """Payload for a return (UCE-LAB-09): which retiro, how much.

    ``ubicacion_id`` travels from the client for form symmetry but the
    devolución inherits the retiro's location and destination: it reverses
    that specific use.
    """

    devolucion_referencia_id: uuid.UUID
    cantidad: Decimal
    ubicacion_id: uuid.UUID | None = None


class DevolucionRead(MovimientoFila):
    """The registered devolución plus the A1 warning when the lot expired."""

    aviso: str | None = None


class MovimientoCreate(BaseModel):
    """The unified write body the screens send (discriminated by type).

    One endpoint, three shapes. Every field beyond ``tipo_movimiento`` and
    ``cantidad`` is optional here on purpose: the rules that decide which are
    required per type live in the services, so a missing field answers a
    Spanish ``400`` naming its ``campo`` instead of an automatic ``422``.
    """

    tipo_movimiento: str
    cantidad: Decimal
    insumo_id: uuid.UUID | None = None
    numero_lote: str | None = None
    fecha_vencimiento: date | None = None
    lote_id: uuid.UUID | None = None
    ubicacion_id: uuid.UUID | None = None
    analisis_id: uuid.UUID | None = None
    practica_educativa: bool = False
    devolucion_referencia_id: uuid.UUID | None = None


class MovimientoList(Paginacion):
    items: list[MovimientoFila]


class RetiroConSaldo(BaseModel):
    """One retiro of the devolución selector (UCE-LAB-09 precondición).

    ``saldo_devolvible`` = the retiro's cantidad minus every devolución that
    references it; a lot past its expiry stays listed because UCE-LAB-09
    registers that return as «Vencido — no utilizable» (A1).
    """

    id: uuid.UUID
    fecha: datetime
    cantidad: Decimal
    usuario_id: uuid.UUID
    usuario_nombre: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    lote_id: uuid.UUID
    numero_lote: str
    fecha_vencimiento: date
    lote_vencido: bool
    ubicacion_id: uuid.UUID
    analisis_id: uuid.UUID | None
    analisis_destino: str | None = None
    practica_educativa: bool
    saldo_devolvible: Decimal


class RetiroSaldoList(Paginacion):
    items: list[RetiroConSaldo]
