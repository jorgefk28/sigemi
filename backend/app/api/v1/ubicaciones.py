"""Storage-location endpoints (RF-17 — S8, gap G4).

``ubicacion_almacenamiento`` has no dedicated UC (declared gap G4): RF-17 backs
it directly, so this catalog follows the same shape as the categories. Mutations
are ``administrador``-only (RF-17); reading is open to the three roles because
the ingreso and retiro flows and the insumo form consume the selector (A6).

The catalog is shared with equipment at level 2 (§3): fase 1 uses it for the
inventory only, and no equipment endpoint exists (G6).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.models.enums import AccionAuditoria, EstadoActivo
from app.models.inventory import UbicacionAlmacenamiento
from app.schemas.insumos import (
    UbicacionCreate,
    UbicacionList,
    UbicacionRead,
    UbicacionUpdate,
)
from app.services.audit import registrar_auditoria
from app.services.insumos import (
    MODULO_AUDITORIA,
    estado_valido,
    limpiar_descripcion,
    nombre_en_uso,
    normalizar_nombre,
    rechazo_nombre_duplicado,
)
from app.services.usuarios import ReglaDeUsuario

router = APIRouter(prefix="/ubicaciones-almacenamiento", tags=["inventario"])

ENTIDAD = "ubicacion_almacenamiento"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

#: A6: selectors read with the three roles; RF-17 mutations are administrator's.
LECTURA = ("bioquimico", "profesor", "administrador")
ESCRITURA = ("administrador",)


def _rechazo(regla) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _condiciones(q: str | None, estado: str | None) -> list:
    condiciones: list = []
    if q and q.strip():
        condiciones.append(UbicacionAlmacenamiento.nombre.ilike(f"%{q.strip()}%"))
    if estado:
        estado_valido(estado)
        condiciones.append(UbicacionAlmacenamiento.estado == estado)
    return condiciones


@router.get("", response_model=UbicacionList)
def listar_ubicaciones(
    q: str | None = None,
    estado: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> UbicacionList:
    """List the storage locations, ordered by name."""
    limite = min(limit, LIMITE_MAXIMO)
    try:
        condiciones = _condiciones(q, estado)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    total = (
        db.scalar(
            select(func.count())
            .select_from(UbicacionAlmacenamiento)
            .where(*condiciones)
        )
        or 0
    )
    filas = list(
        db.scalars(
            select(UbicacionAlmacenamiento)
            .where(*condiciones)
            .order_by(UbicacionAlmacenamiento.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )

    return UbicacionList(
        items=[UbicacionRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post("", response_model=UbicacionRead, status_code=status.HTTP_201_CREATED)
def crear_ubicacion(
    request: Request,
    datos: UbicacionCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> UbicacionRead | JSONResponse:
    """Create a storage location (RF-17)."""
    try:
        nombre = normalizar_nombre(datos.nombre)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    if nombre_en_uso(db, UbicacionAlmacenamiento, nombre):
        return _rechazo(rechazo_nombre_duplicado("una ubicación", nombre))

    ubicacion = UbicacionAlmacenamiento(
        nombre=nombre,
        descripcion=limpiar_descripcion(datos.descripcion),
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(ubicacion)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD,
        entidad_id=ubicacion.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre)],
    )
    db.commit()

    return UbicacionRead.model_validate(ubicacion)


@router.patch("/{ubicacion_id}", response_model=UbicacionRead)
def actualizar_ubicacion(
    request: Request,
    ubicacion_id: uuid.UUID,
    datos: UbicacionUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> UbicacionRead | JSONResponse:
    """Modify a storage location (RF-17)."""
    ubicacion = db.get(UbicacionAlmacenamiento, ubicacion_id)
    if ubicacion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La ubicación de almacenamiento no existe",
        )

    enviados = datos.model_dump(exclude_unset=True, exclude_none=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    cambios: list[tuple[str, str | None, str | None]] = []

    if "nombre" in enviados:
        try:
            nombre = normalizar_nombre(str(enviados["nombre"]))
        except ReglaDeUsuario as regla:
            return _rechazo(regla)
        if nombre_en_uso(db, UbicacionAlmacenamiento, nombre, excluir=ubicacion.id):
            return _rechazo(rechazo_nombre_duplicado("una ubicación", nombre))
        if ubicacion.nombre != nombre:
            cambios.append(("nombre", ubicacion.nombre, nombre))
            ubicacion.nombre = nombre

    if "descripcion" in enviados:
        descripcion = limpiar_descripcion(str(enviados["descripcion"]))
        if ubicacion.descripcion != descripcion:
            cambios.append(("descripcion", ubicacion.descripcion, descripcion))
            ubicacion.descripcion = descripcion

    if "estado" in enviados:
        # Reactivation travels through PATCH; deactivation has its own /baja
        # path and both audit ``modificar``.
        estado = str(enviados["estado"])
        estado_valido(estado)
        if ubicacion.estado != estado:
            cambios.append(("estado", ubicacion.estado, estado))
            ubicacion.estado = estado

    if not cambios:
        return UbicacionRead.model_validate(ubicacion)

    db.flush()
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=ubicacion.id,
        direccion_ip=client_ip(request),
        cambios=cambios,
    )
    db.commit()

    return UbicacionRead.model_validate(ubicacion)


@router.post("/{ubicacion_id}/baja", response_model=UbicacionRead)
def dar_de_baja_ubicacion(
    request: Request,
    ubicacion_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> UbicacionRead | JSONResponse:
    """Deactivate a location, keeping its historical movements (baja lógica)."""
    ubicacion = db.get(UbicacionAlmacenamiento, ubicacion_id)
    if ubicacion is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La ubicación de almacenamiento no existe",
        )

    if ubicacion.estado == EstadoActivo.INACTIVO.value:
        # Idempotent: a second click is not an error and adds no audit row.
        return UbicacionRead.model_validate(ubicacion)

    anterior = ubicacion.estado
    ubicacion.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=ubicacion.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, ubicacion.estado)],
    )
    db.commit()

    return UbicacionRead.model_validate(ubicacion)
