"""Insumo and LAB catalog rules (feature 10 fase 1: S3, S4, S8).

Everything the routers need to enforce UCE-LAB-05/06/12 lives here: name rules,
service-level uniqueness (A5 for ``insumo.nombre`` — level 3 declares no
constraint), list filters including the combined alert filter (A7), and the
read-time derivations of the lote flags (owner decision D2b: a lot past its
``fecha_vencimiento`` is not selectable for retiro).

Stock is never written: it is derived as SUM(lote.cantidad_actual), the level-3
decision recorded next to the ``insumo`` model.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.enums import EstadoActivo
from app.models.inventory import (
    CategoriaInsumo,
    Insumo,
    Lote,
    UbicacionAlmacenamiento,
)
from app.schemas.insumos import InsumoRead, LoteRead
from app.services.usuarios import ReglaDeUsuario, normalizar_texto

#: Module tag every LAB fase-1 audit row carries.
MODULO_AUDITORIA = "inventario"

CAMPO_NOMBRE = "nombre"


def normalizar_nombre(valor: str) -> str:
    """Trim the name and reject a blank one."""
    return normalizar_texto(CAMPO_NOMBRE, "El nombre", valor)


def limpiar_descripcion(valor: str | None) -> str | None:
    """Trim an optional description; a blank input is stored as absent."""
    if valor is None:
        return None
    normalizado = valor.strip()
    return normalizado or None


def nombre_en_uso[CatalogoT: (CategoriaInsumo, UbicacionAlmacenamiento, Insumo)](
    db: Session,
    modelo: type[CatalogoT],
    nombre: str,
    excluir: uuid.UUID | None = None,
) -> bool:
    """Whether *nombre* already exists in that table, ignoring *excluir*.

    Case-insensitive on purpose, mirroring the clinical-catalog rule: two names
    differing only in case are the same thing for a user.
    """
    statement = select(modelo.id).where(func.lower(modelo.nombre) == nombre.lower())
    if excluir is not None:
        statement = statement.where(modelo.id != excluir)
    return db.scalar(statement) is not None


def rechazo_nombre_duplicado(etiqueta: str, nombre: str) -> ReglaDeUsuario:
    """The ``400`` a duplicated name answers (UCE-LAB-06/LAB-12 exc. paso 5)."""
    return ReglaDeUsuario(
        f"Ya existe {etiqueta} con el nombre «{nombre}»", CAMPO_NOMBRE
    )


def rechazo_carrera_de_unicidad(etiqueta: str) -> ReglaDeUsuario:
    """The same rejection for a uniqueness race lost at flush time."""
    return ReglaDeUsuario(f"Ya existe {etiqueta} con ese nombre", CAMPO_NOMBRE)


def estado_valido(estado: str) -> None:
    """Reject any ``estado`` outside the closed ``activo``/``inactivo`` set."""
    if estado not in {EstadoActivo.ACTIVO.value, EstadoActivo.INACTIVO.value}:
        raise ReglaDeUsuario("El estado debe ser activo o inactivo", "estado")


# --------------------------------------------------------------------------
# Stock y lotes (derivaciones de lectura)
# --------------------------------------------------------------------------


def stock_actual(db: Session, insumo_id: uuid.UUID) -> Decimal:
    """Derived stock: SUM(lote.cantidad_actual) over the insumo's lots."""
    total = db.scalar(
        select(func.coalesce(func.sum(Lote.cantidad_actual), 0)).where(
            Lote.insumo_id == insumo_id
        )
    )
    return Decimal(total)


def stocks_de_insumos(
    db: Session, insumo_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Decimal]:
    """Bulk stock for a page of insumos: one aggregate query, no N+1."""
    if not insumo_ids:
        return {}
    filas = db.execute(
        select(Lote.insumo_id, func.sum(Lote.cantidad_actual))
        .where(Lote.insumo_id.in_(insumo_ids))
        .group_by(Lote.insumo_id)
    ).all()
    stocks = {insumo_id: Decimal(total) for insumo_id, total in filas}
    return {insumo_id: stocks.get(insumo_id, Decimal("0")) for insumo_id in insumo_ids}


def lotes_de_insumo(db: Session, insumo_id: uuid.UUID) -> list[Lote]:
    """The insumo's lots, FEFO-ordered (earliest expiry first)."""
    return list(
        db.scalars(
            select(Lote)
            .where(Lote.insumo_id == insumo_id)
            .order_by(Lote.fecha_vencimiento, Lote.fecha_ingreso, Lote.numero_lote)
        ).all()
    )


def lotes_por_insumo(
    db: Session, insumo_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Lote]]:
    """Bulk FEFO-ordered lots for a page of insumos (one query, no N+1)."""
    agrupados: dict[uuid.UUID, list[Lote]] = {insumo_id: [] for insumo_id in insumo_ids}
    if not insumo_ids:
        return agrupados
    filas = db.scalars(
        select(Lote)
        .where(Lote.insumo_id.in_(insumo_ids))
        .order_by(Lote.fecha_vencimiento, Lote.fecha_ingreso, Lote.numero_lote)
    ).all()
    for lote in filas:
        agrupados[lote.insumo_id].append(lote)
    return agrupados


def serializar_lote(lote: Lote, hoy: date) -> LoteRead:
    """One lot row plus the two read-time flags of D2b.

    ``vencido`` compares the lot's expiry with *hoy*; ``seleccionable`` adds the
    stock condition (RF-18's suggestion only considers lots with stock). The
    ``estado`` column stays as stored — alerts and FEFO read the dates, never
    that column (A4).
    """
    vencido = lote.fecha_vencimiento < hoy
    return LoteRead.model_validate(lote).model_copy(
        update={
            "vencido": vencido,
            "seleccionable": (not vencido) and lote.cantidad_actual > 0,
        }
    )


def serializar_lotes(lotes: list[Lote], hoy: date) -> list[LoteRead]:
    return [serializar_lote(lote, hoy) for lote in lotes]


def lote_fefo(lotes: list[Lote], hoy: date) -> LoteRead | None:
    """The RF-18 suggestion: earliest expiry among selectable lots."""
    for lote in lotes:
        if lote.fecha_vencimiento >= hoy and lote.cantidad_actual > 0:
            return serializar_lote(lote, hoy)
    return None


def detalle_de_insumo(db: Session, insumo: Insumo) -> InsumoRead:
    """Assemble one insumo with its derivations (UCE-LAB-05 paso 6).

    Movimientos are not embedded: the screen links to the trazabilidad view
    filtered by ``insumo_id`` instead of duplicating the rows here.
    """
    return serializar_insumos(db, [insumo])[0]


def serializar_insumos(db: Session, insumos: list[Insumo]) -> list[InsumoRead]:
    """Build the read shape of a page of insumos with three queries total.

    Stock and lots are fetched in bulk, so the inventory list does not pay one
    round trip per row.
    """
    if not insumos:
        return []

    ids = [insumo.id for insumo in insumos]
    stocks = stocks_de_insumos(db, ids)
    lotes = lotes_por_insumo(db, ids)
    categorias = {
        categoria.id: categoria.nombre
        for categoria in db.scalars(
            select(CategoriaInsumo).where(
                CategoriaInsumo.id.in_({insumo.categoria_id for insumo in insumos})
            )
        ).all()
    }
    ubicaciones = {
        ubicacion.id: ubicacion.nombre
        for ubicacion in db.scalars(
            select(UbicacionAlmacenamiento).where(
                UbicacionAlmacenamiento.id.in_(
                    {insumo.ubicacion_id for insumo in insumos}
                )
            )
        ).all()
    }

    hoy = date.today()
    resultado: list[InsumoRead] = []
    for insumo in insumos:
        propios = lotes.get(insumo.id, [])
        resultado.append(
            InsumoRead(
                **InsumoRead.model_validate(insumo).model_dump(
                    exclude={
                        "categoria_nombre",
                        "ubicacion_nombre",
                        "stock_actual",
                        "lotes",
                        "lote_sugerido",
                    }
                ),
                categoria_nombre=categorias.get(insumo.categoria_id, ""),
                ubicacion_nombre=ubicaciones.get(insumo.ubicacion_id, ""),
                stock_actual=stocks.get(insumo.id, Decimal("0")),
                lotes=serializar_lotes(propios, hoy),
                lote_sugerido=lote_fefo(propios, hoy),
            )
        )
    return resultado


# --------------------------------------------------------------------------
# Listado de insumos (UCE-LAB-05 paso 3)
# --------------------------------------------------------------------------


def condiciones_insumos(
    *,
    q: str | None,
    categoria_id: uuid.UUID | None,
    estado: str | None,
    solo_alertas: bool,
) -> list:
    """Filters of the inventory list, named after the level-3 columns.

    ``solo_alertas`` is the single combined parameter of A7: «próximos a vencer
    o agotar» — one parameter covers the «o», so the two alert conditions join
    with ``or_``. Its definition is the alert definition of S10, restricted to
    active insumos.
    """
    from app.services.alertas import condicion_bajo_umbral, condicion_vencimiento

    if estado is not None:
        estado_valido(estado)

    condiciones: list = []
    if q and q.strip():
        condiciones.append(Insumo.nombre.ilike(f"%{q.strip()}%"))
    if categoria_id is not None:
        condiciones.append(Insumo.categoria_id == categoria_id)
    if estado is not None:
        condiciones.append(Insumo.estado == estado)
    if solo_alertas:
        condiciones.append(Insumo.estado == EstadoActivo.ACTIVO.value)
        condiciones.append(or_(condicion_bajo_umbral(), condicion_vencimiento()))
    return condiciones


# --------------------------------------------------------------------------
# Mutaciones del insumo (UCE-LAB-06, UCE-LAB-08)
# --------------------------------------------------------------------------


def validar_umbral_minimo(valor: Decimal) -> None:
    """UCE-LAB-08 paso 4: the minimum threshold must be greater than zero."""
    if valor <= 0:
        raise ReglaDeUsuario("El umbral mínimo debe ser mayor a cero", "umbral_minimo")


def validar_dias_alerta(valor: int) -> None:
    """UCE-LAB-08 paso 4: the anticipation days must be greater than zero."""
    if valor <= 0:
        raise ReglaDeUsuario(
            "Los días de anticipación deben ser mayores a cero",
            "dias_alerta_vencimiento",
        )


def categoria_existente(db: Session, categoria_id: uuid.UUID) -> None:
    if db.get(CategoriaInsumo, categoria_id) is None:
        raise ReglaDeUsuario("La categoría de insumo no existe", "categoria_id")


def ubicacion_existente(db: Session, ubicacion_id: uuid.UUID) -> None:
    if db.get(UbicacionAlmacenamiento, ubicacion_id) is None:
        raise ReglaDeUsuario("La ubicación de almacenamiento no existe", "ubicacion_id")


def cambios_de_insumo(
    db: Session, insumo: Insumo, enviados: dict
) -> list[tuple[str, str | None, str | None]]:
    """Apply a PATCH payload to *insumo* and return its audit ``cambios``.

    Raises ``ReglaDeUsuario`` for every rejected field; an empty payload is
    rejected by the router before reaching this function.
    """
    cambios: list[tuple[str, str | None, str | None]] = []

    if "nombre" in enviados:
        nombre = normalizar_nombre(str(enviados["nombre"]))
        if nombre_en_uso(db, Insumo, nombre, excluir=insumo.id):
            raise rechazo_nombre_duplicado("un insumo", nombre)
        if insumo.nombre != nombre:
            cambios.append(("nombre", insumo.nombre, nombre))
            insumo.nombre = nombre

    if "descripcion" in enviados:
        descripcion = limpiar_descripcion(str(enviados["descripcion"]))
        if insumo.descripcion != descripcion:
            cambios.append(("descripcion", insumo.descripcion, descripcion))
            insumo.descripcion = descripcion

    if "unidad_medida" in enviados:
        unidad = normalizar_texto(
            "unidad_medida", "La unidad de medida", str(enviados["unidad_medida"])
        )
        if insumo.unidad_medida != unidad:
            cambios.append(("unidad_medida", insumo.unidad_medida, unidad))
            insumo.unidad_medida = unidad

    if "categoria_id" in enviados:
        categoria_existente(db, enviados["categoria_id"])
        if insumo.categoria_id != enviados["categoria_id"]:
            cambios.append(
                (
                    "categoria_id",
                    str(insumo.categoria_id),
                    str(enviados["categoria_id"]),
                )
            )
            insumo.categoria_id = enviados["categoria_id"]

    if "ubicacion_id" in enviados:
        ubicacion_existente(db, enviados["ubicacion_id"])
        if insumo.ubicacion_id != enviados["ubicacion_id"]:
            cambios.append(
                (
                    "ubicacion_id",
                    str(insumo.ubicacion_id),
                    str(enviados["ubicacion_id"]),
                )
            )
            insumo.ubicacion_id = enviados["ubicacion_id"]

    if "umbral_minimo" in enviados:
        umbral = Decimal(str(enviados["umbral_minimo"]))
        validar_umbral_minimo(umbral)
        if insumo.umbral_minimo != umbral:
            cambios.append(("umbral_minimo", str(insumo.umbral_minimo), str(umbral)))
            insumo.umbral_minimo = umbral

    if "dias_alerta_vencimiento" in enviados:
        dias = int(enviados["dias_alerta_vencimiento"])
        validar_dias_alerta(dias)
        if insumo.dias_alerta_vencimiento != dias:
            cambios.append(
                (
                    "dias_alerta_vencimiento",
                    str(insumo.dias_alerta_vencimiento),
                    str(dias),
                )
            )
            insumo.dias_alerta_vencimiento = dias

    if "estado" in enviados:
        # Reactivation travels through PATCH; deactivation has its own /baja
        # path and both audit ``modificar``.
        estado = str(enviados["estado"])
        estado_valido(estado)
        if insumo.estado != estado:
            cambios.append(("estado", insumo.estado, estado))
            insumo.estado = estado

    return cambios
