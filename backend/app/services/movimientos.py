"""Inventory movement rules: ingreso, retiro FEFO, devolución, trazabilidad.

Feature 10 fase 1 — S1 (UC-LAB-01), S2 (UC-LAB-02), S5 (UC-LAB-07) and S7
(UC-LAB-09). The service owns the transaction's flushes; the router owns the
commit.

Every rejection is a ``ReglaDeUsuario`` with a Spanish, user-facing ``detail``
and the ``campo`` the SPA places the message on. The rules frozen here:

- **Ingreso (A2/D2c)**: a repeated lot number with the same expiry sums both
  quantities; a different expiry answers ``400`` — adding onto another expiry
  would lie to RF-18's FEFO computation.
- **Retiro (D2b)**: a lot past its ``fecha_vencimiento`` is not selectable, so
  the backend rejects it; the sufficiency check runs against the selected lot
  only (A3: one lot per withdrawal, no automatic split).
- **Devolución (A1)**: the saldo devolvible is the retiro's cantidad minus every
  devolución already referencing it; a lot past its expiry is still returnable,
  and the response carries the level-1 warning «Vencido — no utilizable».
- **Lote estado (A4)**: recomputed on every write — ``agotado`` at zero stock,
  ``vencido`` when already expired at write time — while alerts and FEFO always
  read the dates, never that column.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.models.access import Usuario
from app.models.catalogs import TipoAnalisis
from app.models.clinical import AnalisisMicologico
from app.models.enums import (
    AccionAuditoria,
    EstadoActivo,
    LoteEstado,
    TipoMovimiento,
)
from app.models.inventory import (
    Insumo,
    Lote,
    MovimientoInventario,
    UbicacionAlmacenamiento,
)
from app.services.alertas import MENSAJE_VENCIDO
from app.services.audit import registrar_auditoria
from app.services.insumos import MODULO_AUDITORIA, stock_actual
from app.services.usuarios import ReglaDeUsuario, normalizar_texto

ENTIDAD_LOTE = "lote"
ENTIDAD_MOVIMIENTO = "movimiento_inventario"

#: CSV contract of the trazabilidad export (UCE-LAB-07 paso 5).
#: «analisis» and «devolucion_referencia» travel as UUID strings (empty when
#: absent) so a spreadsheet can filter on them; `;` and the UTF-8 BOM follow the
#: repository's es-AR convention (feature 06).
COLUMNAS_TRAZABILIDAD: tuple[str, ...] = (
    "fecha",
    "tipo_movimiento",
    "usuario",
    "cantidad",
    "numero_lote",
    "insumo",
    "analisis",
    "practica_educativa",
    "devolucion_referencia",
)
SEPARADOR = ";"


def _refrescar_estado(lote: Lote, hoy: date) -> str | None:
    """Recompute ``lote.estado`` per A4; return the new value when it moves.

    A drained lot is ``agotado`` even if also expired: the stock fact decides
    what the shelf holds, and the date keeps deciding usability elsewhere.
    """
    if lote.cantidad_actual <= 0:
        objetivo = LoteEstado.AGOTADO.value
    elif lote.fecha_vencimiento < hoy:
        objetivo = LoteEstado.VENCIDO.value
    else:
        objetivo = LoteEstado.ACTIVO.value
    if lote.estado != objetivo:
        lote.estado = objetivo
        return objetivo
    return None


# --------------------------------------------------------------------------
# S1 — Ingreso de insumos (UCE-LAB-01)
# --------------------------------------------------------------------------


def registrar_ingreso(
    db: Session,
    *,
    actor_id: uuid.UUID,
    insumo_id: uuid.UUID,
    numero_lote: str,
    fecha_vencimiento: date,
    cantidad: Decimal,
    ubicacion_id: uuid.UUID,
    direccion_ip: str | None = None,
) -> MovimientoInventario:
    """Register a lot ingress: create or reinforce the lot, then the movement.

    UCE-LAB-01 paso 4 validates the insumo (exists and active) and the quantity
    (greater than zero). The insumo is never created behind the caller's back
    (excepción paso 3): the rejection tells the screen to offer UC-LAB-06.
    """
    insumo = db.get(Insumo, insumo_id)
    if insumo is None:
        raise ReglaDeUsuario(
            "El insumo no existe; puede crearlo desde el catálogo de insumos",
            "insumo_id",
        )
    if insumo.estado != EstadoActivo.ACTIVO.value:
        raise ReglaDeUsuario(
            "El insumo está inactivo y no admite ingresos", "insumo_id"
        )

    numero = normalizar_texto("numero_lote", "El número de lote", numero_lote)

    if cantidad <= 0:
        raise ReglaDeUsuario("La cantidad debe ser mayor a cero", "cantidad")

    if db.get(UbicacionAlmacenamiento, ubicacion_id) is None:
        raise ReglaDeUsuario("La ubicación de almacenamiento no existe", "ubicacion_id")

    hoy = date.today()
    lote = db.scalar(
        select(Lote).where(Lote.insumo_id == insumo_id, Lote.numero_lote == numero)
    )

    if lote is not None and lote.fecha_vencimiento != fecha_vencimiento:
        # Owner decision D2c: summing onto a different expiry would lie to the
        # FEFO computation of RF-18, so the operation is rejected instead.
        raise ReglaDeUsuario(
            f"Ya existe el lote «{numero}» con otra fecha de vencimiento; "
            "use otro número de lote",
            "numero_lote",
        )

    if lote is None:
        lote = Lote(
            insumo_id=insumo_id,
            numero_lote=numero,
            fecha_ingreso=hoy,
            fecha_vencimiento=fecha_vencimiento,
            cantidad_inicial=cantidad,
            cantidad_actual=cantidad,
            estado=LoteEstado.ACTIVO.value,
        )
        db.add(lote)
        db.flush()
        _refrescar_estado(lote, hoy)
        registrar_auditoria(
            db,
            usuario_id=actor_id,
            modulo=MODULO_AUDITORIA,
            accion=AccionAuditoria.CREAR,
            entidad_afectada=ENTIDAD_LOTE,
            entidad_id=lote.id,
            direccion_ip=direccion_ip,
            cambios=[("numero_lote", None, numero)],
        )
    else:
        anterior_actual = lote.cantidad_actual
        anterior_inicial = lote.cantidad_inicial
        lote.cantidad_actual = anterior_actual + cantidad
        lote.cantidad_inicial = anterior_inicial + cantidad
        _refrescar_estado(lote, hoy)
        registrar_auditoria(
            db,
            usuario_id=actor_id,
            modulo=MODULO_AUDITORIA,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_LOTE,
            entidad_id=lote.id,
            direccion_ip=direccion_ip,
            cambios=[
                ("cantidad_inicial", str(anterior_inicial), str(lote.cantidad_inicial)),
                ("cantidad_actual", str(anterior_actual), str(lote.cantidad_actual)),
            ],
        )

    movimiento = MovimientoInventario(
        lote_id=lote.id,
        usuario_id=actor_id,
        ubicacion_id=ubicacion_id,
        tipo_movimiento=TipoMovimiento.INGRESO.value,
        cantidad=cantidad,
        practica_educativa=False,
    )
    db.add(movimiento)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor_id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_MOVIMIENTO,
        entidad_id=movimiento.id,
        direccion_ip=direccion_ip,
        cambios=[("tipo_movimiento", None, TipoMovimiento.INGRESO.value)],
    )

    return movimiento


# --------------------------------------------------------------------------
# S2 — Retiro de insumos (UCE-LAB-02, RF-18)
# --------------------------------------------------------------------------


def registrar_retiro(
    db: Session,
    *,
    actor_id: uuid.UUID,
    lote_id: uuid.UUID,
    cantidad: Decimal,
    ubicacion_id: uuid.UUID,
    analisis_id: uuid.UUID | None,
    practica_educativa: bool,
    insumo_id: uuid.UUID | None = None,
    direccion_ip: str | None = None,
) -> tuple[MovimientoInventario, list[str]]:
    """Register a withdrawal against one selected lot (A3).

    Returns the movement and the paso-6 alerts to show (never blocking): the
    insumo dropping to or below its threshold, and the lot entering its
    pre-expiry window. ``insumo_id`` is optional — the lot already names its
    insumo, and the unified write body does not repeat it.
    """
    lote = db.get(Lote, lote_id)
    if lote is None:
        raise ReglaDeUsuario("El lote no existe", "lote_id")

    if insumo_id is not None and lote.insumo_id != insumo_id:
        raise ReglaDeUsuario("El lote no pertenece al insumo indicado", "lote_id")

    insumo = db.get(Insumo, lote.insumo_id)
    if insumo is None:
        raise ReglaDeUsuario("El insumo no existe", "insumo_id")
    if insumo.estado != EstadoActivo.ACTIVO.value:
        raise ReglaDeUsuario("El insumo está inactivo", "insumo_id")

    hoy = date.today()
    if lote.fecha_vencimiento < hoy:
        # Owner decision D2b: an expired lot is not selectable for retiro.
        raise ReglaDeUsuario("El lote está vencido y no puede retirarse", "lote_id")

    if cantidad <= 0:
        raise ReglaDeUsuario("La cantidad debe ser mayor a cero", "cantidad")

    if cantidad > lote.cantidad_actual:
        raise ReglaDeUsuario("Stock insuficiente en el lote seleccionado", "cantidad")

    if analisis_id is not None and practica_educativa:
        raise ReglaDeUsuario(
            "Indique el análisis o la práctica educativa de destino, no ambos"
        )
    if analisis_id is None and not practica_educativa:
        raise ReglaDeUsuario(
            "Debe indicar el análisis o la práctica educativa de destino"
        )
    if analisis_id is not None and db.get(AnalisisMicologico, analisis_id) is None:
        raise ReglaDeUsuario("El análisis no existe", "analisis_id")

    if db.get(UbicacionAlmacenamiento, ubicacion_id) is None:
        raise ReglaDeUsuario("La ubicación de almacenamiento no existe", "ubicacion_id")

    lote.cantidad_actual = lote.cantidad_actual - cantidad
    _refrescar_estado(lote, hoy)

    movimiento = MovimientoInventario(
        lote_id=lote.id,
        usuario_id=actor_id,
        ubicacion_id=ubicacion_id,
        analisis_id=analisis_id,
        tipo_movimiento=TipoMovimiento.RETIRO.value,
        cantidad=cantidad,
        practica_educativa=practica_educativa,
    )
    db.add(movimiento)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor_id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_MOVIMIENTO,
        entidad_id=movimiento.id,
        direccion_ip=direccion_ip,
        cambios=[("tipo_movimiento", None, TipoMovimiento.RETIRO.value)],
    )

    alertas: list[str] = []
    if stock_actual(db, insumo.id) <= insumo.umbral_minimo:
        alertas.append("El stock del insumo quedó por debajo del umbral mínimo")
    if lote.fecha_vencimiento <= hoy + timedelta(days=insumo.dias_alerta_vencimiento):
        alertas.append("El lote está próximo a su fecha de vencimiento")

    return movimiento, alertas


# --------------------------------------------------------------------------
# S7 — Devolución de insumos (UCE-LAB-09)
# --------------------------------------------------------------------------


def saldo_devolvible(db: Session, retiro: MovimientoInventario) -> Decimal:
    """Cantidad del retiro menos las devoluciones que ya lo referencian."""
    devuelto = db.scalar(
        select(func.coalesce(func.sum(MovimientoInventario.cantidad), 0)).where(
            MovimientoInventario.devolucion_referencia_id == retiro.id
        )
    )
    return retiro.cantidad - Decimal(devuelto)


def registrar_devolucion(
    db: Session,
    *,
    actor_id: uuid.UUID,
    devolucion_referencia_id: uuid.UUID,
    cantidad: Decimal,
    direccion_ip: str | None = None,
) -> tuple[MovimientoInventario, str | None]:
    """Return (part of) a withdrawal to its lot.

    The devolución inherits the retiro's lote, ubicación and destino — it
    reverses that specific use, so those fields are not re-declared. A lot past
    its expiry still takes the return, and the response carries the level-1
    warning (A1); no utilization-state column is written (D2b).
    """
    retiro = db.get(MovimientoInventario, devolucion_referencia_id)
    if retiro is None:
        raise ReglaDeUsuario("El retiro no existe", "devolucion_referencia_id")
    if retiro.tipo_movimiento != TipoMovimiento.RETIRO.value:
        raise ReglaDeUsuario(
            "El movimiento indicado no es un retiro",
            "devolucion_referencia_id",
        )

    if cantidad <= 0:
        raise ReglaDeUsuario("La cantidad debe ser mayor a cero", "cantidad")

    saldo = saldo_devolvible(db, retiro)
    if cantidad > saldo:
        raise ReglaDeUsuario(
            "La cantidad a devolver supera la cantidad retirada pendiente de devolución",
            "cantidad",
        )

    hoy = date.today()
    lote = db.get(Lote, retiro.lote_id)
    lote.cantidad_actual = lote.cantidad_actual + cantidad
    _refrescar_estado(lote, hoy)

    movimiento = MovimientoInventario(
        lote_id=retiro.lote_id,
        usuario_id=actor_id,
        ubicacion_id=retiro.ubicacion_id,
        analisis_id=retiro.analisis_id,
        devolucion_referencia_id=retiro.id,
        tipo_movimiento=TipoMovimiento.DEVOLUCION.value,
        cantidad=cantidad,
        practica_educativa=retiro.practica_educativa,
    )
    db.add(movimiento)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor_id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_MOVIMIENTO,
        entidad_id=movimiento.id,
        direccion_ip=direccion_ip,
        cambios=[("tipo_movimiento", None, TipoMovimiento.DEVOLUCION.value)],
    )

    aviso = None
    if lote.fecha_vencimiento < hoy:
        aviso = MENSAJE_VENCIDO

    return movimiento, aviso


# --------------------------------------------------------------------------
# S5 — Trazabilidad (UCE-LAB-07)
# --------------------------------------------------------------------------


def _condiciones_trazabilidad(
    *,
    insumo_id: uuid.UUID | None,
    tipo_movimiento: str | None,
    usuario_id: uuid.UUID | None,
    fecha_desde: date | None,
    fecha_hasta: date | None,
    movimiento_id: uuid.UUID | None = None,
) -> list:
    """Shared filters of the chronological table and its CSV export."""
    if fecha_desde is not None and fecha_hasta is not None:
        if fecha_desde > fecha_hasta:
            raise ReglaDeUsuario("El rango de fechas es inválido")
    if tipo_movimiento is not None and tipo_movimiento not in {
        TipoMovimiento.INGRESO.value,
        TipoMovimiento.RETIRO.value,
        TipoMovimiento.DEVOLUCION.value,
    }:
        raise ReglaDeUsuario(
            "El tipo de movimiento debe ser ingreso, retiro o devolucion",
            "tipo_movimiento",
        )

    condiciones: list = []
    if movimiento_id is not None:
        condiciones.append(MovimientoInventario.id == movimiento_id)
    if insumo_id is not None:
        condiciones.append(Lote.insumo_id == insumo_id)
    if tipo_movimiento is not None:
        condiciones.append(MovimientoInventario.tipo_movimiento == tipo_movimiento)
    if usuario_id is not None:
        condiciones.append(MovimientoInventario.usuario_id == usuario_id)
    if fecha_desde is not None:
        condiciones.append(
            MovimientoInventario.fecha >= datetime.combine(fecha_desde, time.min)
        )
    if fecha_hasta is not None:
        condiciones.append(
            MovimientoInventario.fecha <= datetime.combine(fecha_hasta, time.max)
        )
    return condiciones


def etiqueta_destino(
    practica_educativa: bool,
    tipo_analisis: str | None,
    fecha_analisis: datetime | None,
) -> str | None:
    """Compose the human label of a movement destination.

    Level 3 has no code column on ``analisis_micologico``, so the label is
    built here from the analysis type and date; the screens render it verbatim
    (contract frozen by the screens lane).
    """
    if practica_educativa:
        return "Práctica educativa"
    if tipo_analisis is None:
        return None
    if fecha_analisis is None:
        return tipo_analisis
    return f"{tipo_analisis} ({fecha_analisis:%d/%m/%Y})"


def _consulta_trazabilidad(**filtros):
    """The joined query behind the list, the selector and the export."""
    return (
        select(
            MovimientoInventario,
            Usuario.nombre,
            Usuario.apellido,
            Lote.numero_lote,
            Insumo.id,
            Insumo.nombre,
            Insumo.unidad_medida,
            UbicacionAlmacenamiento.nombre,
            TipoAnalisis.nombre,
            AnalisisMicologico.fecha_creacion,
        )
        .join(Usuario, Usuario.id == MovimientoInventario.usuario_id)
        .join(Lote, Lote.id == MovimientoInventario.lote_id)
        .join(Insumo, Insumo.id == Lote.insumo_id)
        .join(
            UbicacionAlmacenamiento,
            UbicacionAlmacenamiento.id == MovimientoInventario.ubicacion_id,
        )
        .outerjoin(
            AnalisisMicologico,
            AnalisisMicologico.id == MovimientoInventario.analisis_id,
        )
        .outerjoin(TipoAnalisis, TipoAnalisis.id == AnalisisMicologico.tipo_analisis_id)
        .where(*_condiciones_trazabilidad(**filtros))
        .order_by(MovimientoInventario.fecha.desc(), MovimientoInventario.id.desc())
    )


def filas_de_trazabilidad(
    db: Session,
    *,
    insumo_id: uuid.UUID | None = None,
    tipo_movimiento: str | None = None,
    usuario_id: uuid.UUID | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    movimiento_id: uuid.UUID | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, object]]:
    """The chronological rows (postcondición de UCE-LAB-07)."""
    consulta = _consulta_trazabilidad(
        insumo_id=insumo_id,
        tipo_movimiento=tipo_movimiento,
        usuario_id=usuario_id,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        movimiento_id=movimiento_id,
    )
    if limit is not None:
        consulta = consulta.limit(limit).offset(offset)

    filas: list[dict[str, object]] = []
    for (
        movimiento,
        nombre,
        apellido,
        numero_lote,
        insumo_id_fila,
        insumo_nombre,
        unidad_medida,
        ubicacion_nombre,
        tipo_analisis,
        fecha_analisis,
    ) in db.execute(consulta).all():
        filas.append(
            {
                "id": movimiento.id,
                "fecha": movimiento.fecha,
                "tipo_movimiento": movimiento.tipo_movimiento,
                "usuario_id": movimiento.usuario_id,
                "usuario_nombre": f"{nombre} {apellido}".strip(),
                "cantidad": movimiento.cantidad,
                "lote_id": movimiento.lote_id,
                "numero_lote": numero_lote,
                "insumo_id": insumo_id_fila,
                "insumo_nombre": insumo_nombre,
                "unidad_medida": unidad_medida,
                "ubicacion_id": movimiento.ubicacion_id,
                "ubicacion_nombre": ubicacion_nombre,
                "analisis_id": movimiento.analisis_id,
                "analisis_destino": etiqueta_destino(
                    movimiento.practica_educativa, tipo_analisis, fecha_analisis
                ),
                "practica_educativa": movimiento.practica_educativa,
                "devolucion_referencia_id": movimiento.devolucion_referencia_id,
            }
        )
    return filas


def fila_de_movimiento(db: Session, movimiento: MovimientoInventario) -> dict:
    """The single-row version of the trazabilidad shape (write responses)."""
    filas = filas_de_trazabilidad(db, movimiento_id=movimiento.id, limit=1)
    if not filas:
        raise RuntimeError("movimiento recién creado no visible en la consulta")
    return filas[0]


def total_de_trazabilidad(db: Session, **filtros) -> int:
    """How many rows the filtered table holds."""
    subconsulta = _consulta_trazabilidad(**filtros).subquery()
    return db.scalar(select(func.count()).select_from(subconsulta)) or 0


def a_csv(filas: list[dict[str, object]]) -> bytes:
    """Render the trazabilidad rows as the CSV the browser downloads.

    Same es-AR conventions as REP: ``;`` separator and a UTF-8 BOM. Assumption
    A9: the export never persists a report row — ``reporte_inventario`` backs
    UC-LAB-13 only.
    """
    buffer = io.StringIO()
    escritor = csv.writer(buffer, delimiter=SEPARADOR, lineterminator="\r\n")
    escritor.writerow(COLUMNAS_TRAZABILIDAD)
    for fila in filas:
        escritor.writerow(
            [
                fila["fecha"].strftime("%d/%m/%Y %H:%M") if fila["fecha"] else "",
                fila["tipo_movimiento"],
                fila["usuario_nombre"],
                fila["cantidad"],
                fila["numero_lote"],
                fila["insumo_nombre"],
                fila["analisis_id"] or "",
                "sí" if fila["practica_educativa"] else "no",
                fila["devolucion_referencia_id"] or "",
            ]
        )
    return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")


# --------------------------------------------------------------------------
# Selector de retiros para la devolución (UCE-LAB-09 precondición)
# --------------------------------------------------------------------------


def _saldo_expr():
    """Correlated «retiro.cantidad − Σ devoluciones» per movement row."""
    devolucion = aliased(MovimientoInventario)
    devuelto = (
        select(func.coalesce(func.sum(devolucion.cantidad), 0))
        .where(devolucion.devolucion_referencia_id == MovimientoInventario.id)
        .scalar_subquery()
    )
    return MovimientoInventario.cantidad - devuelto


def filas_de_retiros(
    db: Session,
    *,
    insumo_id: uuid.UUID | None = None,
    con_saldo: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, object]]:
    """Retiros with their saldo devolvible, for the LAB-U08 selector."""
    condiciones = [MovimientoInventario.tipo_movimiento == TipoMovimiento.RETIRO.value]
    if insumo_id is not None:
        condiciones.append(Lote.insumo_id == insumo_id)
    if con_saldo:
        condiciones.append(_saldo_expr() > 0)

    consulta = (
        select(
            MovimientoInventario,
            Usuario.nombre,
            Usuario.apellido,
            Lote.numero_lote,
            Lote.fecha_vencimiento,
            Insumo.id,
            Insumo.nombre,
            TipoAnalisis.nombre,
            AnalisisMicologico.fecha_creacion,
            _saldo_expr().label("saldo_devolvible"),
        )
        .join(Usuario, Usuario.id == MovimientoInventario.usuario_id)
        .join(Lote, Lote.id == MovimientoInventario.lote_id)
        .join(Insumo, Insumo.id == Lote.insumo_id)
        .outerjoin(
            AnalisisMicologico,
            AnalisisMicologico.id == MovimientoInventario.analisis_id,
        )
        .outerjoin(TipoAnalisis, TipoAnalisis.id == AnalisisMicologico.tipo_analisis_id)
        .where(*condiciones)
        .order_by(MovimientoInventario.fecha.desc(), MovimientoInventario.id.desc())
    )
    if limit is not None:
        consulta = consulta.limit(limit).offset(offset)

    hoy = date.today()
    filas: list[dict[str, object]] = []
    for (
        movimiento,
        nombre,
        apellido,
        numero_lote,
        fecha_vencimiento,
        insumo_id_fila,
        insumo_nombre,
        tipo_analisis,
        fecha_analisis,
        saldo,
    ) in db.execute(consulta).all():
        filas.append(
            {
                "id": movimiento.id,
                "fecha": movimiento.fecha,
                "cantidad": movimiento.cantidad,
                "usuario_id": movimiento.usuario_id,
                "usuario_nombre": f"{nombre} {apellido}".strip(),
                "insumo_id": insumo_id_fila,
                "insumo_nombre": insumo_nombre,
                "lote_id": movimiento.lote_id,
                "numero_lote": numero_lote,
                "fecha_vencimiento": fecha_vencimiento,
                "lote_vencido": fecha_vencimiento < hoy,
                "ubicacion_id": movimiento.ubicacion_id,
                "analisis_id": movimiento.analisis_id,
                "analisis_destino": etiqueta_destino(
                    movimiento.practica_educativa, tipo_analisis, fecha_analisis
                ),
                "practica_educativa": movimiento.practica_educativa,
                "saldo_devolvible": saldo,
            }
        )
    return filas


def total_de_retiros(
    db: Session, *, insumo_id: uuid.UUID | None = None, con_saldo: bool = False
) -> int:
    """How many retiros the selector holds under the same filters."""
    condiciones = [MovimientoInventario.tipo_movimiento == TipoMovimiento.RETIRO.value]
    if insumo_id is not None:
        condiciones.append(Lote.insumo_id == insumo_id)
    if con_saldo:
        condiciones.append(_saldo_expr() > 0)

    consulta = (
        select(func.count())
        .select_from(MovimientoInventario)
        .join(Lote, Lote.id == MovimientoInventario.lote_id)
        .where(*condiciones)
    )
    return db.scalar(consulta) or 0
