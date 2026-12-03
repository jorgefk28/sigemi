"""Inventory schemas: catalogs, insumo, lote and alerts (feature 10, fase 1).

Level-3 sources: ``categoria_insumo``, ``ubicacion_almacenamiento``, ``insumo``
and ``lote``. Quantities travel as ``Decimal`` — pydantic serializes them as
JSON strings (``"2.50"``), which is lossless for the NUMERIC columns and is the
format the SPA must parse.

No field carries a Pydantic comparison bound: every business rule (positive
quantity, unique name, positive thresholds) answers ``400`` with ``campo``
from the service layer, never the automatic ``422``
(``AGENTS.md``, "Response contract").
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.schemas.access import Paginacion

# --------------------------------------------------------------------------
# Categorías de insumos (S8, UCE-LAB-12)
# --------------------------------------------------------------------------


class CategoriaInsumoRead(BaseModel):
    """One row of the ``categoria_insumo`` catalog."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nombre: str
    descripcion: str | None
    estado: str


class CategoriaInsumoCreate(BaseModel):
    """Payload for a new category (UCE-LAB-12 paso 4)."""

    nombre: str
    descripcion: str | None = None


class CategoriaInsumoUpdate(BaseModel):
    """Partial modification: only the fields that travelled change."""

    nombre: str | None = None
    descripcion: str | None = None


class CategoriaInsumoList(Paginacion):
    items: list[CategoriaInsumoRead]


# --------------------------------------------------------------------------
# Ubicaciones de almacenamiento (S8, respaldo directo RF-17)
# --------------------------------------------------------------------------


class UbicacionRead(BaseModel):
    """One row of the ``ubicacion_almacenamiento`` catalog."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nombre: str
    descripcion: str | None
    estado: str


class UbicacionCreate(BaseModel):
    nombre: str
    descripcion: str | None = None


class UbicacionUpdate(BaseModel):
    nombre: str | None = None
    descripcion: str | None = None


class UbicacionList(Paginacion):
    items: list[UbicacionRead]


# --------------------------------------------------------------------------
# Insumos (S3, S4)
# --------------------------------------------------------------------------


class InsumoRead(BaseModel):
    """One row of the ``insumo`` catalog."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nombre: str
    descripcion: str | None
    unidad_medida: str
    categoria_id: uuid.UUID
    ubicacion_id: uuid.UUID
    umbral_minimo: Decimal
    dias_alerta_vencimiento: int
    estado: str
    fecha_creacion: datetime


class InsumoCreate(BaseModel):
    """Payload for a new insumo (UCE-LAB-06 paso 4).

    ``umbral_minimo`` and ``dias_alerta_vencimiento`` carry the UCE-LAB-08
    defaults (stock mínimo = 1 unidad, alerta de vencimiento = 30 días);
    positivity is validated in the service, not here.
    """

    nombre: str
    descripcion: str | None = None
    unidad_medida: str
    categoria_id: uuid.UUID
    ubicacion_id: uuid.UUID
    umbral_minimo: Decimal = Decimal("1")
    dias_alerta_vencimiento: int = 30


class InsumoUpdate(BaseModel):
    """Partial modification; ``estado`` only moves through ``/baja``."""

    nombre: str | None = None
    descripcion: str | None = None
    unidad_medida: str | None = None
    categoria_id: uuid.UUID | None = None
    ubicacion_id: uuid.UUID | None = None
    umbral_minimo: Decimal | None = None
    dias_alerta_vencimiento: int | None = None


class InsumoList(Paginacion):
    items: list[InsumoRead]


class LoteRead(BaseModel):
    """One ``lote`` row plus the two derived flags the screens need.

    ``vencido`` and ``seleccionable`` are computed at read time (owner decision
    D2b: a lot whose ``fecha_vencimiento`` is past is not selectable for
    retiro); they are not persisted columns.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    numero_lote: str
    fecha_ingreso: date
    fecha_vencimiento: date
    cantidad_inicial: Decimal
    cantidad_actual: Decimal
    estado: str
    vencido: bool = False
    seleccionable: bool = False


class InsumoDetalle(InsumoRead):
    """Insumo detail (UCE-LAB-05 paso 6).

    ``stock_actual`` is derived as SUM(lote.cantidad_actual) — level 3 keeps no
    stock column. ``lote_sugerido`` is the FEFO suggestion (RF-18): the lot with
    the earliest ``fecha_vencimiento`` among selectable lots, or ``None``.
    Movimientos are not embedded: LAB-U02 links to the filtered trazabilidad
    view instead.
    """

    stock_actual: Decimal
    categoria_nombre: str
    ubicacion_nombre: str
    lotes: list[LoteRead]
    lote_sugerido: LoteRead | None = None


class InsumoUmbralesUpdate(BaseModel):
    """Payload for the threshold dialog (UCE-LAB-08 paso 3)."""

    umbral_minimo: Decimal | None = None
    dias_alerta_vencimiento: int | None = None


class InsumoUmbralesRead(BaseModel):
    """The two thresholds after the update."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    umbral_minimo: Decimal
    dias_alerta_vencimiento: int


# --------------------------------------------------------------------------
# Alertas de stock y vencimiento (S10, UCE-LAB-17)
# --------------------------------------------------------------------------


class AlertaItem(BaseModel):
    """One alert: an insumo under threshold, or a lot at/past its window.

    ``tipo`` is ``"stock"`` or ``"vencimiento"`` (paso 3). Stock alerts carry
    no lot; vencimiento alerts carry the lot and its date. ``vencido`` marks
    the lot whose date already passed — the extreme case of the same alert.
    """

    tipo: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    stock_actual: Decimal
    lote_id: uuid.UUID | None = None
    numero_lote: str | None = None
    fecha_vencimiento: date | None = None
    cantidad_lote: Decimal | None = None
    vencido: bool = False


class AlertaList(Paginacion):
    items: list[AlertaItem]
