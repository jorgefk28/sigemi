"""Report endpoints (UCE-REP-01, RF-15; UCE-LAB-13 for the inventory type).

Two operations of the same generator (pattern P8): preview a few rows and export
the whole set. Two types are available: the **clinical** report (feature 06) and
the **inventory** report (feature 10 S9). The waste report still reads a
subsystem with no data (fase 2), and offering it would produce an empty file
that looks like a bug.

Both are ``bioquimico``/``administrador``: UCE-REP-01 and UCE-LAB-13
preconditions say so. The inventory type goes further than the clinical one on
purpose: UCE-LAB-13 paso 6 asks to register the report and the event, so its
export persists ``reporte_inventario`` and audits; the clinical UCE is silent
about it and does neither.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.schemas.insumos import (
    ReporteInventarioPreview,
    ReporteInventarioRow,
)
from app.schemas.reportes import ReporteClinicoPreview, ReporteClinicoRow
from app.services.insumos_reporte import (
    COLUMNAS_STOCK,
    SinDatosDeReporte,
    generar_reporte,
    resumen,
)
from app.services.reportes import (
    COLUMNAS,
    a_csv,
    filas_clinicas,
    total_clinico,
)
from app.services.usuarios import ReglaDeUsuario

router = APIRouter(prefix="/reportes", tags=["reportes"])

LIMITE_PREVIA = 10
LIMITE_MAXIMO = 100

ROLES = ("bioquimico", "administrador")

TIPOS_DISPONIBLES = ("clinico", "inventario")
TIPOS_PENDIENTES = ("desechos",)

TIPO_INVENTARIO = "inventario"


def _verificar_tipo(tipo: str) -> None:
    if tipo in TIPOS_DISPONIBLES:
        return
    if tipo in TIPOS_PENDIENTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "El reporte de desechos depende de un subsistema que todavía no "
                "tiene datos"
            ),
        )
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail="Tipo de reporte desconocido"
    )


def _previa_inventario(
    db: Session,
    fecha_desde: date | None,
    fecha_hasta: date | None,
    limit: int,
    offset: int,
) -> ReporteInventarioPreview:
    """Stock table plus the section counts (UCE-LAB-13 paso 4)."""
    desde, hasta = _rango_por_defecto(fecha_desde, fecha_hasta)
    datos = resumen(db, desde, hasta)

    filas = datos["stock"][offset : offset + limit]
    return ReporteInventarioPreview(
        items=[ReporteInventarioRow(**fila) for fila in filas],
        total=len(datos["stock"]),
        limit=limit,
        offset=offset,
        columnas=list(COLUMNAS_STOCK),
        movimientos=datos["movimientos"],
        total_movimientos=datos["total_movimientos"],
        total_bajo_umbral=len(datos["bajo_umbral"]),
        total_por_vencer=len(datos["por_vencer"]),
    )


def _rango_por_defecto(
    fecha_desde: date | None, fecha_hasta: date | None
) -> tuple[date, date]:
    """Fill an absent bound: the period defaults to the current month.

    ``reporte_inventario`` requires both bounds (level 3, NOT NULL) and REP-U01
    sends them optionally. Declared assumption: without a period the report
    means «the current month up to today», which is the window the screen shows
    by default and the one a lab reviews at month end.
    """
    hoy = date.today()
    inicio = fecha_desde or hoy.replace(day=1)
    fin = fecha_hasta or hoy
    return inicio, fin


@router.get("/{tipo}", response_model=None)
def previsualizar(
    tipo: str,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    limit: int = Query(LIMITE_PREVIA, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> ReporteClinicoPreview | ReporteInventarioPreview:
    """Preview the processed set (UCE-REP-01 pasos 4-6, UCE-LAB-13 paso 4)."""
    _verificar_tipo(tipo)
    limite = min(limit, LIMITE_MAXIMO)

    if tipo == TIPO_INVENTARIO:
        return _previa_inventario(db, fecha_desde, fecha_hasta, limite, offset)

    filas = filas_clinicas(db, fecha_desde, fecha_hasta, limit=limite, offset=offset)

    return ReporteClinicoPreview(
        items=[ReporteClinicoRow.model_validate(fila) for fila in filas],
        total=total_clinico(db, fecha_desde, fecha_hasta),
        limit=limite,
        offset=offset,
        columnas=list(COLUMNAS),
    )


@router.get("/{tipo}/exportar")
def exportar(
    tipo: str,
    request: Request,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    formato: str = "csv",
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
) -> Response:
    """Export the whole set (UCE-REP-01 pasos 7-9, UCE-LAB-13 pasos 5-6).

    The inventory type accepts ``csv`` or ``pdf`` (paso 5) and persists its row
    plus the audit event (paso 6). The clinical type answers CSV as before and
    keeps UCE-REP-01's silence about registering the export.
    """
    _verificar_tipo(tipo)

    if tipo == TIPO_INVENTARIO:
        desde, hasta = _rango_por_defecto(fecha_desde, fecha_hasta)
        try:
            _fila, contenido, nombre = generar_reporte(
                db,
                usuario_id=actor.id,
                fecha_desde=desde,
                fecha_hasta=hasta,
                formato=formato,
                direccion_ip=client_ip(request),
            )
        except SinDatosDeReporte as sin_datos:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=sin_datos.detail
            ) from None
        except ReglaDeUsuario as regla:
            # Field-scoped rejection (bad format): the SPA reads ``campo``.
            contenido_error: dict[str, str] = {"detail": regla.detail}
            if regla.campo is not None:
                contenido_error["campo"] = regla.campo
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST, content=contenido_error
            )

        db.commit()

        media_type = (
            "text/csv; charset=utf-8" if formato == "csv" else "application/pdf"
        )
        return Response(
            content=contenido,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
        )

    contenido = a_csv(filas_clinicas(db, fecha_desde, fecha_hasta))
    nombre = f"reporte-{tipo}{'-' + str(fecha_desde) if fecha_desde else ''}.csv"

    return Response(
        content=contenido,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )
