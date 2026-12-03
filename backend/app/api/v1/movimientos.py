"""Inventory movement endpoints: ingreso (S1), retiro (S2), devolución (S7)
and trazabilidad with CSV export (S5).

Roles follow each UC's precondición: the ingreso is
``administrador``-only (UCE-LAB-01); the retiro and the devolución accept
``profesor``, ``bioquimico`` and ``administrador`` (UCE-LAB-02/09); the
trazabilidad table is readable by the three roles (UCE-LAB-07).

Consultas never audit — only the UCEs that list an audit paso do (LAB-01/02/09;
the silencio of LAB-05/07 is not deduced). The export of S5 persists nothing
(assumption A9: ``reporte_inventario`` backs UC-LAB-13 only).
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.schemas.movimientos import (
    DevolucionCreate,
    DevolucionRead,
    IngresoCreate,
    MovimientoFila,
    MovimientoList,
    MovimientoRead,
    RetiroConSaldo,
    RetiroCreate,
    RetiroRead,
    RetiroSaldoList,
)
from app.services.movimientos import (
    a_csv,
    filas_de_retiros,
    filas_de_trazabilidad,
    registrar_devolucion,
    registrar_ingreso,
    registrar_retiro,
    total_de_retiros,
    total_de_trazabilidad,
)
from app.services.usuarios import ReglaDeUsuario

router = APIRouter(prefix="/movimientos-inventario", tags=["inventario"])

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

#: UCE-LAB-01 precondición: only the administrator registers ingresos.
INGRESO = ("administrador",)
#: UCE-LAB-02/09 precondición: profesor, bioquímico o administrador.
RETIRO = ("profesor", "bioquimico", "administrador")
#: UCE-LAB-05/07/17 precondición: the three roles read.
LECTURA = ("bioquimico", "profesor", "administrador")


def _rechazo(regla: ReglaDeUsuario) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


# --------------------------------------------------------------------------
# S5 — Trazabilidad (UCE-LAB-07)
# --------------------------------------------------------------------------


@router.get("", response_model=MovimientoList)
def listar_movimientos(
    insumo_id: uuid.UUID | None = None,
    tipo_movimiento: str | None = None,
    usuario_id: uuid.UUID | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> MovimientoList | JSONResponse:
    """The chronological table (UCE-LAB-07 paso 4, postcondición).

    Newest first: a lab consults trazabilidad to see what just happened. An
    inverted range answers ``400`` (excepción paso 2) and an unknown
    ``tipo_movimiento`` answers ``400`` with its ``campo``.
    """
    limite = min(limit, LIMITE_MAXIMO)
    filtros = {
        "insumo_id": insumo_id,
        "tipo_movimiento": tipo_movimiento,
        "usuario_id": usuario_id,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
    }
    try:
        filas = filas_de_trazabilidad(db, limit=limite, offset=offset, **filtros)
        total = total_de_trazabilidad(db, **filtros)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    return MovimientoList(
        items=[MovimientoFila(**fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.get("/retiros", response_model=RetiroSaldoList)
def listar_retiros(
    insumo_id: uuid.UUID | None = None,
    con_saldo: bool = False,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*RETIRO)),
) -> RetiroSaldoList:
    """The devolución selector: retiros with their saldo devolvible.

    UCE-LAB-09 precondición needs «un retiro previo registrado», and a lot past
    its expiry stays listed: that return is still registered, warned as
    «Vencido — no utilizable» (A1/D2b).
    """
    limite = min(limit, LIMITE_MAXIMO)
    filas = filas_de_retiros(
        db, insumo_id=insumo_id, con_saldo=con_saldo, limit=limite, offset=offset
    )
    total = total_de_retiros(db, insumo_id=insumo_id, con_saldo=con_saldo)

    return RetiroSaldoList(
        items=[RetiroConSaldo(**fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.get("/exportar")
def exportar_movimientos(
    insumo_id: uuid.UUID | None = None,
    tipo_movimiento: str | None = None,
    usuario_id: uuid.UUID | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> Response:
    """Export the filtered table as CSV (UCE-LAB-07 paso 5).

    ``;`` separator and UTF-8 BOM follow the repository's es-AR convention
    (feature 06). Nothing is persisted and nothing is audited (A9).
    """
    filtros = {
        "insumo_id": insumo_id,
        "tipo_movimiento": tipo_movimiento,
        "usuario_id": usuario_id,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
    }
    try:
        contenido = a_csv(filas_de_trazabilidad(db, **filtros))
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    nombre = "trazabilidad-insumos"
    if fecha_desde:
        nombre += f"-{fecha_desde}"
    if fecha_hasta:
        nombre += f"-{fecha_hasta}"

    return Response(
        content=contenido,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}.csv"'},
    )


# --------------------------------------------------------------------------
# S1 — Ingreso (UCE-LAB-01)
# --------------------------------------------------------------------------


@router.post(
    "/ingresos", response_model=MovimientoRead, status_code=status.HTTP_201_CREATED
)
def ingresar(
    request: Request,
    datos: IngresoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*INGRESO)),
) -> MovimientoRead | JSONResponse:
    """Register a lot ingress (UCE-LAB-01 pasos 2-7).

    The repeated-lot rule is the owner's D2c: same expiry sums both quantities
    onto the existing lot; a different expiry answers ``400`` because adding
    onto it would lie to the FEFO computation of RF-18.
    """
    try:
        movimiento = registrar_ingreso(
            db,
            actor_id=actor.id,
            insumo_id=datos.insumo_id,
            numero_lote=datos.numero_lote,
            fecha_vencimiento=datos.fecha_vencimiento,
            cantidad=datos.cantidad,
            ubicacion_id=datos.ubicacion_id,
            direccion_ip=client_ip(request),
        )
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    db.commit()
    return MovimientoRead.model_validate(movimiento)


# --------------------------------------------------------------------------
# S2 — Retiro (UCE-LAB-02, RF-18)
# --------------------------------------------------------------------------


@router.post("/retiros", response_model=RetiroRead, status_code=status.HTTP_201_CREATED)
def retirar(
    request: Request,
    datos: RetiroCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*RETIRO)),
) -> RetiroRead | JSONResponse:
    """Register a withdrawal against the selected lot (UCE-LAB-02 pasos 2-7).

    The sufficiency check runs on that lot only (A3: no automatic split), an
    expired lot answers ``400`` (D2b: not selectable), and the response carries
    the paso-6 alerts — under-threshold stock or a lot entering its pre-expiry
    window — without blocking the operation.
    """
    try:
        movimiento, alertas = registrar_retiro(
            db,
            actor_id=actor.id,
            insumo_id=datos.insumo_id,
            lote_id=datos.lote_id,
            cantidad=datos.cantidad,
            ubicacion_id=datos.ubicacion_id,
            analisis_id=datos.analisis_id,
            practica_educativa=datos.practica_educativa,
            direccion_ip=client_ip(request),
        )
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    db.commit()
    base = MovimientoRead.model_validate(movimiento).model_dump()
    return RetiroRead(**base, alertas=alertas)


# --------------------------------------------------------------------------
# S7 — Devolución (UCE-LAB-09)
# --------------------------------------------------------------------------


@router.post(
    "/devoluciones", response_model=DevolucionRead, status_code=status.HTTP_201_CREATED
)
def devolver(
    request: Request,
    datos: DevolucionCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*RETIRO)),
) -> DevolucionRead | JSONResponse:
    """Return (part of) a withdrawal to its lot (UCE-LAB-09 pasos 2-6).

    The amount cannot exceed the retiro's saldo devolvible (precondición +
    excepción paso 4), and a lot past its expiry still takes the return with
    the level-1 warning «Vencido — no utilizable» in the response (A1).
    """
    try:
        movimiento, aviso = registrar_devolucion(
            db,
            actor_id=actor.id,
            retiro_referencia_id=datos.retiro_referencia_id,
            cantidad=datos.cantidad,
            direccion_ip=client_ip(request),
        )
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    db.commit()
    base = MovimientoRead.model_validate(movimiento).model_dump()
    return DevolucionRead(**base, aviso=aviso)
