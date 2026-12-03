"""Inventory report content, rendering and persistence (S9, UCE-LAB-13).

The generator is REP-U01's «Inventario» type (feature 06, pattern P8): this
module holds everything the endpoint needs, so ``reportes.py`` only routes.

Content is the description of UCE-LAB-13: current stock, movements of the
period, insumos under threshold and lots close to expiry. The four sections are
computed from the same read-time derivations the inventory screens use — stock
is SUM(lote.cantidad_actual), never a column.

**Persistence differs from the clinical report on purpose.** UCE-REP-01 has no
audit/register step (that history stayed out of scope by silence), but
UCE-LAB-13 paso 6 says «El sistema registra el reporte y el evento en la tabla
de auditoría»: every export writes one ``reporte_inventario`` row and one audit
row. That is why ``reporte_inventario`` exists in level 3 (decisión cerrada).

**Storage (assumption A10 / gap G5).** Files go under ``backend/storage/
reportes`` and ``ruta_archivo`` keeps the relative name, mirroring
``informes_dir``. The setting belongs to the integrator; until it exists this
module falls back to the assumption's path through ``getattr``, so adding the
setting later needs no change here.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.db.base import utcnow
from app.models.enums import AccionAuditoria, TipoMovimiento
from app.models.inventory import CategoriaInsumo, Insumo, Lote, MovimientoInventario
from app.models.waste import ReporteInventario
from app.services.alertas import listar_alertas
from app.services.audit import registrar_auditoria
from app.services.insumos import MODULO_AUDITORIA
from app.services.usuarios import ReglaDeUsuario

ENTIDAD_REPORTE = "reporte_inventario"

#: Assumption A10: relative to the backend directory, like ``informes_dir``.
DIR_POR_DEFECTO = "storage/reportes"

#: The accepted formats (UCE-LAB-13 paso 5 + excepción paso 5).
FORMATOS = ("csv", "pdf")

#: An empty report is the excepción del paso 4, not a blank file.
MENSAJE_SIN_DATOS = "No hay datos de inventario para el período solicitado"
SEPARADOR = ";"

#: Columns of the stock section: the CSV contract and the PDF table header.
COLUMNAS_STOCK: tuple[str, ...] = (
    "insumo",
    "categoria",
    "unidad_medida",
    "stock_actual",
    "umbral_minimo",
    "estado",
)


def validar_formato(formato: str) -> None:
    """Reject an unknown format (UCE-LAB-13 excepción paso 5)."""
    if formato not in FORMATOS:
        raise ReglaDeUsuario("El formato del reporte debe ser csv o pdf", "formato")


def validar_rango(fecha_desde: date, fecha_hasta: date) -> None:
    if fecha_desde > fecha_hasta:
        raise ReglaDeUsuario("El rango de fechas es inválido", "fecha_desde")


def _dir_reportes() -> Path:
    """Resolve the storage directory, honouring the setting once it exists."""
    configurado = Path(getattr(settings, "reportes_dir", DIR_POR_DEFECTO))
    if configurado.is_absolute():
        return configurado
    return BACKEND_DIR / configurado


# --------------------------------------------------------------------------
# Contenido (UCE-LAB-13 descripción + paso 4)
# --------------------------------------------------------------------------


def _stock_actual_expr():
    """SUM(lote.cantidad_actual) correlated to each ``Insumo`` row."""
    return (
        select(func.coalesce(func.sum(Lote.cantidad_actual), 0))
        .where(Lote.insumo_id == Insumo.id)
        .scalar_subquery()
    )


def filas_stock(db: Session) -> list[dict[str, object]]:
    """Current stock of every insumo, category and threshold included."""
    filas = db.execute(
        select(
            Insumo.nombre,
            CategoriaInsumo.nombre,
            Insumo.unidad_medida,
            _stock_actual_expr().label("stock_actual"),
            Insumo.umbral_minimo,
            Insumo.estado,
        )
        .join(CategoriaInsumo, CategoriaInsumo.id == Insumo.categoria_id)
        .order_by(Insumo.nombre)
    ).all()

    return [
        {
            "insumo": nombre,
            "categoria": categoria,
            "unidad_medida": unidad,
            "stock_actual": Decimal(stock),
            "umbral_minimo": Decimal(umbral),
            "estado": estado,
        }
        for nombre, categoria, unidad, stock, umbral, estado in filas
    ]


def cantidad_movimientos(
    db: Session, fecha_desde: date, fecha_hasta: date
) -> dict[str, int]:
    """Movements of the period, counted per type (paso 4: «consolida»)."""
    filas = db.execute(
        select(
            MovimientoInventario.tipo_movimiento,
            func.count(),
        )
        .where(
            MovimientoInventario.fecha
            >= datetime.combine(fecha_desde, datetime.min.time()),
            MovimientoInventario.fecha
            <= datetime.combine(fecha_hasta, datetime.max.time()),
        )
        .group_by(MovimientoInventario.tipo_movimiento)
    ).all()

    conteo = {
        TipoMovimiento.INGRESO.value: 0,
        TipoMovimiento.RETIRO.value: 0,
        TipoMovimiento.DEVOLUCION.value: 0,
    }
    for tipo, cantidad in filas:
        conteo[tipo] = cantidad
    return conteo


def resumen(db: Session, fecha_desde: date, fecha_hasta: date) -> dict[str, object]:
    """The four sections of the report, as plain data.

    Empty detection is the exception of paso 4: if there is no insumo and no
    movement in the period, the flow stops instead of exporting an empty file.
    """
    stock = filas_stock(db)
    movimientos = cantidad_movimientos(db, fecha_desde, fecha_hasta)
    items_alertas, _total = listar_alertas(db, limit=10_000, offset=0)

    bajo_umbral = [item for item in items_alertas if item.tipo == "stock"]
    por_vencer = [item for item in items_alertas if item.tipo == "vencimiento"]

    return {
        "stock": stock,
        "movimientos": movimientos,
        "total_movimientos": sum(movimientos.values()),
        "bajo_umbral": bajo_umbral,
        "por_vencer": por_vencer,
        "sin_datos": not stock and sum(movimientos.values()) == 0,
    }


# --------------------------------------------------------------------------
# Renderizado
# --------------------------------------------------------------------------


def _decimal(valor: object) -> str:
    """Quantities without trailing zeros: 20.00 reads as 20."""
    if isinstance(valor, Decimal):
        return format(valor.normalize(), "f")
    return str(valor)


def a_csv(datos: dict[str, object]) -> bytes:
    """Render the four sections in one CSV, es-AR conventions (``;`` + BOM)."""
    buffer = io.StringIO()
    escritor = csv.writer(buffer, delimiter=SEPARADOR, lineterminator="\r\n")

    escritor.writerow(["Stock actual"])
    escritor.writerow(COLUMNAS_STOCK)
    for fila in datos["stock"]:
        escritor.writerow(
            [
                fila["insumo"],
                fila["categoria"],
                fila["unidad_medida"],
                _decimal(fila["stock_actual"]),
                _decimal(fila["umbral_minimo"]),
                fila["estado"],
            ]
        )

    escritor.writerow([])
    escritor.writerow(["Movimientos del período"])
    escritor.writerow(["tipo_movimiento", "cantidad"])
    for tipo, cantidad in datos["movimientos"].items():
        escritor.writerow([tipo, cantidad])
    escritor.writerow(["total", datos["total_movimientos"]])

    escritor.writerow([])
    escritor.writerow(["Insumos bajo umbral"])
    escritor.writerow(["insumo", "stock_actual"])
    for item in datos["bajo_umbral"]:
        escritor.writerow([item.insumo_nombre, _decimal(item.stock_actual)])

    escritor.writerow([])
    escritor.writerow(["Insumos próximos a vencer"])
    escritor.writerow(["insumo", "lote", "fecha_vencimiento", "cantidad"])
    for item in datos["por_vencer"]:
        escritor.writerow(
            [
                item.insumo_nombre,
                item.numero_lote,
                item.fecha_vencimiento,
                _decimal(item.cantidad_lote or 0),
            ]
        )

    return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")


def a_pdf(datos: dict[str, object]) -> bytes:
    """Render the four sections as an A4 document (``fpdf2``, no new dep)."""
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    def linea(texto: str, estilo: str = "", tamano: int = 11) -> None:
        pdf.set_font("Helvetica", estilo, tamano)
        pdf.multi_cell(0, text=texto, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def seccion(titulo: str) -> None:
        pdf.ln(2)
        linea(titulo, estilo="B", tamano=12)

    linea("SIGEMI - Reporte de Inventario", estilo="B", tamano=15)
    linea(f"Período: {datos['fecha_desde']:%d/%m/%Y} - {datos['fecha_hasta']:%d/%m/%Y}")

    seccion("Stock actual")
    for fila in datos["stock"]:
        linea(
            f"{fila['insumo']} ({fila['categoria']}): "
            f"{_decimal(fila['stock_actual'])} {fila['unidad_medida']} "
            f"[umbral {_decimal(fila['umbral_minimo'])}]"
        )

    seccion("Movimientos del período")
    for tipo, cantidad in datos["movimientos"].items():
        linea(f"{tipo}: {cantidad}")
    linea(f"Total: {datos['total_movimientos']}", estilo="B")

    seccion("Insumos bajo umbral")
    if datos["bajo_umbral"]:
        for item in datos["bajo_umbral"]:
            linea(f"{item.insumo_nombre}: stock {_decimal(item.stock_actual)}")
    else:
        linea("Sin insumos bajo umbral")

    seccion("Insumos próximos a vencer")
    if datos["por_vencer"]:
        for item in datos["por_vencer"]:
            etiqueta = " - Vencido - no utilizable" if item.vencido else ""
            linea(
                f"{item.insumo_nombre} - lote {item.numero_lote} - "
                f"{item.fecha_vencimiento:%d/%m/%Y}"
                f" ({_decimal(item.cantidad_lote or 0)}){etiqueta}"
            )
    else:
        linea("Sin lotes próximos a vencer")

    return bytes(pdf.output())


# --------------------------------------------------------------------------
# Generación y persistencia (UCE-LAB-13 pasos 5-6)
# --------------------------------------------------------------------------


def generar_reporte(
    db: Session,
    *,
    usuario_id: uuid.UUID,
    fecha_desde: date,
    fecha_hasta: date,
    formato: str,
    direccion_ip: str | None = None,
) -> tuple[ReporteInventario, bytes, str]:
    """Build, store, register and audit one inventory report export.

    Returns the persisted row, the file content and the download file name.
    Raises ``ReglaDeUsuario`` for an unknown format or an inverted range and
    ``SinDatosDeReporte`` when the period has nothing to report (excepción
    paso 4 — the caller answers the message, not an empty file).
    """
    validar_formato(formato)
    validar_rango(fecha_desde, fecha_hasta)

    datos = resumen(db, fecha_desde, fecha_hasta)
    if datos["sin_datos"]:
        raise SinDatosDeReporte(MENSAJE_SIN_DATOS)

    datos["fecha_desde"] = fecha_desde
    datos["fecha_hasta"] = fecha_hasta

    contenido = a_csv(datos) if formato == "csv" else a_pdf(datos)

    nombre = f"inventario-{fecha_desde.isoformat()}-{fecha_hasta.isoformat()}.{formato}"
    destino = _dir_reportes() / nombre
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(contenido)

    fila = ReporteInventario(
        usuario_id=usuario_id,
        rango_fecha_inicio=fecha_desde,
        rango_fecha_fin=fecha_hasta,
        ruta_archivo=destino.name,
        fecha_generacion=utcnow(),
    )
    db.add(fila)
    db.flush()

    # UCE-LAB-13 paso 6: register the event. The clinical report does not audit
    # (UCE-REP-01 is silent); this one is explicitly asked to.
    registrar_auditoria(
        db,
        usuario_id=usuario_id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_REPORTE,
        entidad_id=fila.id,
        direccion_ip=direccion_ip,
        cambios=[("ruta_archivo", None, destino.name)],
    )

    return fila, contenido, nombre


class SinDatosDeReporte(Exception):
    """The period holds nothing to report (UCE-LAB-13 excepción paso 4)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail
