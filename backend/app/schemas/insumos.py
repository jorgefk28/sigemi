"""Inventory schemas: catalogs, insumo, lote and alerts (feature 10, fase 1).

Level-3 sources: ``categoria_insumo``, ``ubicacion_almacenamiento``, ``insumo``
and ``lote``. Quantities travel as ``Decimal`` — pydantic serializes them as
JSON strings (``"2.50"``), which is lossless for the NUMERIC columns and is the
format the SPA parses with ``Number(...)``.

``InsumoRead`` carries the read-time derivations (stock, category and location
names, lots and the FEFO suggestion) so the inventory list and the detail share
one shape: the screens render stock and expiry in the list, not only in the
detail (contract frozen by the screens lane against A8).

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
    """Partial modification: only the fields that travelled change.

    ``estado`` carries reactivation: deactivation has its own ``/baja`` path,
    and turning a category back on is the same ``modificar`` audited there.
    """

    nombre: str | None = None
    descripcion: str | None = None
    estado: str | None = None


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
    estado: str | None = None


class UbicacionList(Paginacion):
    items: list[UbicacionRead]


# --------------------------------------------------------------------------
# Insumos (S3, S4)
# --------------------------------------------------------------------------


class LoteRead(BaseModel):
    """One ``lote`` row plus the two read-time flags the screens need.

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


class InsumoRead(BaseModel):
    """One ``insumo`` row with its read-time derivations.

    ``stock_actual`` is SUM(lote.cantidad_actual) — level 3 keeps no stock
    column. ``categoria_nombre``/``ubicacion_nombre`` save the screen a second
    fetch for the selector labels. ``lote_sugerido`` is the FEFO suggestion
    (RF-18): the selectable lot with the earliest expiry, or ``None``.
    """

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
    categoria_nombre: str = ""
    ubicacion_nombre: str = ""
    stock_actual: Decimal = Decimal("0")
    lotes: list[LoteRead] = []
    lote_sugerido: LoteRead | None = None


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
    """Partial modification.

    ``estado`` carries reactivation, mirroring the category catalogs: the
    ``/baja`` path is the deactivation, and turning an insumo back on is the
    same ``modificar`` the write flows audit.
    """

    nombre: str | None = None
    descripcion: str | None = None
    unidad_medida: str | None = None
    categoria_id: uuid.UUID | None = None
    ubicacion_id: uuid.UUID | None = None
    umbral_minimo: Decimal | None = None
    dias_alerta_vencimiento: int | None = None
    estado: str | None = None


class InsumoList(Paginacion):
    items: list[InsumoRead]


class InsumoDetalle(InsumoRead):
    """Insumo detail (UCE-LAB-05 paso 6).

    Same shape as the list row: the detail adds nothing the list does not
    already carry, so the screen renders one type. Movimientos are not
    embedded — LAB-U02 links to the filtered trazabilidad view instead.
    """


class InsumoUmbralesUpdate(BaseModel):
    """Payload for the threshold dialog (UCE-LAB-08 paso 3)."""

    umbral_minimo: Decimal | None = None
    dias_alerta_vencimiento: int | None = None


# --------------------------------------------------------------------------
# Alertas de stock y vencimiento (S10, UCE-LAB-17)
# --------------------------------------------------------------------------


class AlertaItem(BaseModel):
    """One alert: an insumo under threshold, or a lot at/past its window.

    ``tipo`` is ``"stock"`` or ``"vencimiento"`` (paso 3). Stock alerts carry
    no lot; vencimiento alerts carry the lot and its date. ``vencido`` marks
    the lot whose date already passed — the extreme case of the same alert.
    The insumo's thresholds travel with every item so the screen shows the
    comparison without a second fetch.
    """

    tipo: str
    insumo_id: uuid.UUID
    insumo_nombre: str
    unidad_medida: str = ""
    stock_actual: Decimal
    umbral_minimo: Decimal = Decimal("0")
    dias_alerta_vencimiento: int = 0
    lote_id: uuid.UUID | None = None
    numero_lote: str | None = None
    fecha_vencimiento: date | None = None
    cantidad_lote: Decimal | None = None
    vencido: bool = False


class AlertaList(Paginacion):
    items: list[AlertaItem]


# --------------------------------------------------------------------------
# Reporte de inventario (S9, UCE-LAB-13 — previsualización de REP-U01)
# --------------------------------------------------------------------------


class ReporteInventarioRow(BaseModel):
    """One stock row of the inventory report preview."""

    insumo: str
    categoria: str
    unidad_medida: str
    stock_actual: Decimal
    umbral_minimo: Decimal
    estado: str


class ReporteInventarioPreview(Paginacion):
    """The preview of the «Inventario» type (UCE-LAB-13 paso 4).

    The stock table is paginated like every list; the other three sections of
    the UCE description travel as counts, because the preview's job is to show
    what the export will contain before writing the file.
    """

    items: list[ReporteInventarioRow]
    columnas: list[str]
    movimientos: dict[str, int]
    total_movimientos: int
    total_bajo_umbral: int
    total_por_vencer: int
