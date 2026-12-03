"""Inventory movement schemas: ingreso, retiro, devolución, trazabilidad.

Backs S1, S2, S5 and S7. Quantities travel as ``Decimal`` (JSON strings);
the retiro response appends ``alertas`` (UCE-LAB-02 paso 6) and the devolución
response appends ``aviso`` (UCE-LAB-09 excepción paso 5, assumption A1).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.schemas.access import Paginacion


class MovimientoRead(BaseModel):
    """One ``movimiento_inventario`` row as written."""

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
    """

    insumo_id: uuid.UUID
    lote_id: uuid.UUID
    cantidad: Decimal
    ubicacion_id: uuid.UUID
    analisis_id: uuid.UUID | None = None
    practica_educativa: bool = False


class RetiroRead(BaseModel):
    """The registered retiro plus the alerts the paso 6 asks to show."""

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
    alertas: list[str]


class DevolucionCreate(BaseModel):
    """Payload for a return (UCE-LAB-09): which retiro, how much."""

    retiro_referencia_id: uuid.UUID
    cantidad: Decimal


class DevolucionRead(BaseModel):
    """The registered devolución plus the A1 warning when the lot expired."""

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
    aviso: str | None = None


class MovimientoFila(BaseModel):
    """One row of the chronological table (UCE-LAB-07 postcondición).

    ``usuario`` and ``insumo_nombre`` are joined for display; the postcondición
    names usuario, cantidad, lote afectado and the análisis/práctica destino,
    plus the devolución reference (nivel 3 L460).
    """

    id: uuid.UUID
    fecha: datetime
    tipo_movimiento: str
    usuario_id: uuid.UUID
    usuario: str
    cantidad: Decimal
    lote_id: uuid.UUID
    numero_lote: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    ubicacion_id: uuid.UUID
    analisis_id: uuid.UUID | None
    practica_educativa: bool
    devolucion_referencia_id: uuid.UUID | None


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
    usuario: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    lote_id: uuid.UUID
    numero_lote: str
    fecha_vencimiento: date
    lote_vencido: bool
    ubicacion_id: uuid.UUID
    analisis_id: uuid.UUID | None
    practica_educativa: bool
    saldo_devolvible: Decimal


class RetiroSaldoList(Paginacion):
    items: list[RetiroConSaldo]
