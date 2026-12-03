"""Supply-category endpoints (UCE-LAB-12, RF-17 — S8).

Mutations are ``administrador``-only, as RF-17 says («el Administrador
gestiona»); reading is open to the three roles because the selectors of S1, S2
and S4 and the «tipo» filter of S3 consume this catalog (assumption A6).

Deactivating is a logical ``estado = inactivo``: level 3 keeps the row so
historical insumos keep resolving their category, and UCE-LAB-12 excepción del
paso 6 says so explicitly.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.models.enums import AccionAuditoria, EstadoActivo
from app.models.inventory import CategoriaInsumo
from app.schemas.insumos import (
    CategoriaInsumoCreate,
    CategoriaInsumoList,
    CategoriaInsumoRead,
    CategoriaInsumoUpdate,
)
from app.services.audit import registrar_auditoria
from app.services.insumos import (
    MODULO_AUDITORIA,
    estado_valido,
    limpiar_descripcion,
    nombre_en_uso,
    normalizar_nombre,
    rechazo_carrera_de_unicidad,
    rechazo_nombre_duplicado,
)
from app.services.usuarios import ReglaDeUsuario

router = APIRouter(prefix="/categorias-insumos", tags=["inventario"])

ENTIDAD = "categoria_insumo"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

#: A6: selectors read with the three roles; RF-17 mutations are administrator's.
LECTURA = ("bioquimico", "profesor", "administrador")
ESCRITURA = ("administrador",)


def _rechazo(regla: ReglaDeUsuario) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _condiciones(q: str | None, estado: str | None) -> list:
    condiciones: list = []
    if q and q.strip():
        condiciones.append(CategoriaInsumo.nombre.ilike(f"%{q.strip()}%"))
    if estado:
        estado_valido(estado)
        condiciones.append(CategoriaInsumo.estado == estado)
    return condiciones


@router.get("", response_model=CategoriaInsumoList)
def listar_categorias(
    q: str | None = None,
    estado: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> CategoriaInsumoList:
    """List the category catalog, ordered by name (UCE-LAB-12 paso 2)."""
    limite = min(limit, LIMITE_MAXIMO)
    try:
        condiciones = _condiciones(q, estado)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    total = (
        db.scalar(select(func.count()).select_from(CategoriaInsumo).where(*condiciones))
        or 0
    )
    filas = list(
        db.scalars(
            select(CategoriaInsumo)
            .where(*condiciones)
            .order_by(CategoriaInsumo.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )

    return CategoriaInsumoList(
        items=[CategoriaInsumoRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "",
    response_model=CategoriaInsumoRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_categoria(
    request: Request,
    datos: CategoriaInsumoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> CategoriaInsumoRead | JSONResponse:
    """Create a supply category (UCE-LAB-12, subflujo Crear)."""
    try:
        nombre = normalizar_nombre(datos.nombre)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    if nombre_en_uso(db, CategoriaInsumo, nombre):
        return _rechazo(rechazo_nombre_duplicado("una categoría", nombre))

    categoria = CategoriaInsumo(
        nombre=nombre,
        descripcion=limpiar_descripcion(datos.descripcion),
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(categoria)
    try:
        db.flush()
    except IntegrityError:
        # Level 3 declares the unique constraint (uq_categoria_insumo_nombre):
        # a lost race answers the same 400 instead of a 500.
        return _rechazo(rechazo_carrera_de_unicidad("una categoría"))

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD,
        entidad_id=categoria.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre)],
    )
    db.commit()

    return CategoriaInsumoRead.model_validate(categoria)


@router.patch("/{categoria_id}", response_model=CategoriaInsumoRead)
def actualizar_categoria(
    request: Request,
    categoria_id: uuid.UUID,
    datos: CategoriaInsumoUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> CategoriaInsumoRead | JSONResponse:
    """Modify a supply category (UCE-LAB-12, subflujo Modificar)."""
    categoria = db.get(CategoriaInsumo, categoria_id)
    if categoria is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La categoría de insumo no existe",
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
        if nombre_en_uso(db, CategoriaInsumo, nombre, excluir=categoria.id):
            return _rechazo(rechazo_nombre_duplicado("una categoría", nombre))
        if categoria.nombre != nombre:
            cambios.append(("nombre", categoria.nombre, nombre))
            categoria.nombre = nombre

    if "descripcion" in enviados:
        descripcion = limpiar_descripcion(str(enviados["descripcion"]))
        if categoria.descripcion != descripcion:
            cambios.append(("descripcion", categoria.descripcion, descripcion))
            categoria.descripcion = descripcion

    if "estado" in enviados:
        # Reactivation travels through PATCH; deactivation has its own /baja
        # path and both audit ``modificar``.
        estado = str(enviados["estado"])
        estado_valido(estado)
        if categoria.estado != estado:
            cambios.append(("estado", categoria.estado, estado))
            categoria.estado = estado

    if not cambios:
        return CategoriaInsumoRead.model_validate(categoria)

    try:
        db.flush()
    except IntegrityError:
        return _rechazo(rechazo_carrera_de_unicidad("una categoría"))

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=categoria.id,
        direccion_ip=client_ip(request),
        cambios=cambios,
    )
    db.commit()

    return CategoriaInsumoRead.model_validate(categoria)


@router.post("/{categoria_id}/baja", response_model=CategoriaInsumoRead)
def dar_de_baja_categoria(
    request: Request,
    categoria_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> CategoriaInsumoRead | JSONResponse:
    """Deactivate a category, keeping its insumos (UCE-LAB-12 exc. paso 6)."""
    categoria = db.get(CategoriaInsumo, categoria_id)
    if categoria is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La categoría de insumo no existe",
        )

    if categoria.estado == EstadoActivo.INACTIVO.value:
        # Idempotent: a second click is not an error and adds no audit row.
        return CategoriaInsumoRead.model_validate(categoria)

    anterior = categoria.estado
    categoria.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=categoria.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, categoria.estado)],
    )
    db.commit()

    return CategoriaInsumoRead.model_validate(categoria)
