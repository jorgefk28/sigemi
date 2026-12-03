"""Care-space, group and block-type endpoints (UCE-REC-30 pasos 4-5).

Three resources of REC-U10 live here because they are the same pattern
(``A14``): a listing with filters plus an alta/edición form. ``espacio_atencion``
also offers a logical baja because level 3 declares its ``estado`` column.

**Schema gap reported, not invented**: level 3 gives ``tipo_bloqueo`` and
``grupo_espacio`` only ``id``, ``nombre`` and ``descripcion`` — no ``estado``.
REC-U10 describes a logical baja for both, but there is no column to carry it,
and a physical delete would orphan the ``periodo_inhabilitado`` /
``bloqueo_agenda`` rows that reference them. Alta and edición are implemented;
the baja waits for a level-3 amendment (recorded in the feature log, L10).

Every write audits; the whole group is administrator-only, per the
precondition of UCE-REC-30 (sesión activa con rol de Administrador).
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
from app.models.agenda import EspacioAtencion, GrupoEspacio, TipoBloqueo
from app.models.enums import AccionAuditoria, EstadoActivo
from app.schemas.agenda import (
    EspacioAtencionCreate,
    EspacioAtencionList,
    EspacioAtencionRead,
    EspacioAtencionUpdate,
    GrupoEspacioCreate,
    GrupoEspacioList,
    GrupoEspacioRead,
    GrupoEspacioUpdate,
    TipoBloqueoCreate,
    TipoBloqueoList,
    TipoBloqueoRead,
    TipoBloqueoUpdate,
)
from app.services.agenda import (
    ReglaDeAgenda,
    grupo_en_uso,
    normalizar_descripcion,
    normalizar_nombre,
    resolver_grupo,
    serializar_espacio,
    serializar_espacios,
    tipo_bloqueo_en_uso,
    validar_capacidad,
    validar_tipo_espacio,
)
from app.services.audit import registrar_auditoria

router = APIRouter(tags=["agenda"])

MODULO = "agenda"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

ADMIN = ("administrador",)

ENTIDAD_ESPACIO = "espacio_atencion"
ENTIDAD_GRUPO = "grupo_espacio"
ENTIDAD_TIPO_BLOQUEO = "tipo_bloqueo"


def _rechazo(regla: ReglaDeAgenda) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _limite(limit: int) -> int:
    return min(limit, LIMITE_MAXIMO)


def _condiciones(modelo, q: str | None, estado: str | None) -> list:
    """Filters shared by the three listings: free text on the name and state."""
    condiciones = []
    if q and q.strip():
        condiciones.append(modelo.nombre.ilike(f"%{q.strip()}%"))
    if estado:
        permitidos = {EstadoActivo.ACTIVO.value, EstadoActivo.INACTIVO.value}
        if estado not in permitidos:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El estado debe ser activo o inactivo",
            )
        condiciones.append(modelo.estado == estado)
    return condiciones


# ---------------------------------------------------------------------------
# Grupos de espacios
# ---------------------------------------------------------------------------


@router.get("/grupos-espacio", response_model=GrupoEspacioList)
def listar_grupos(
    q: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> GrupoEspacioList:
    """List the space groups (UCE-REC-30 paso 4)."""
    limite = _limite(limit)
    condiciones = []
    if q and q.strip():
        condiciones.append(GrupoEspacio.nombre.ilike(f"%{q.strip()}%"))

    total = (
        db.scalar(select(func.count()).select_from(GrupoEspacio).where(*condiciones))
        or 0
    )
    filas = list(
        db.scalars(
            select(GrupoEspacio)
            .where(*condiciones)
            .order_by(GrupoEspacio.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return GrupoEspacioList(
        items=[GrupoEspacioRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/grupos-espacio",
    response_model=GrupoEspacioRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_grupo(
    request: Request,
    datos: GrupoEspacioCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> GrupoEspacioRead | JSONResponse:
    """Create a space group (UCE-REC-30 paso 4)."""
    try:
        nombre = normalizar_nombre(datos.nombre, "El nombre")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    if grupo_en_uso(db, nombre):
        return _rechazo(ReglaDeAgenda("Ya existe un grupo con ese nombre", "nombre"))

    grupo = GrupoEspacio(
        nombre=nombre, descripcion=normalizar_descripcion(datos.descripcion)
    )
    db.add(grupo)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return _rechazo(ReglaDeAgenda("Ya existe un grupo con ese nombre", "nombre"))

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_GRUPO,
        entidad_id=grupo.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre)],
    )
    db.commit()
    return GrupoEspacioRead.model_validate(grupo)


@router.patch("/grupos-espacio/{grupo_id}", response_model=GrupoEspacioRead)
def actualizar_grupo(
    request: Request,
    grupo_id: uuid.UUID,
    datos: GrupoEspacioUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> GrupoEspacioRead | JSONResponse:
    """Modify a space group (UCE-REC-30 paso 4)."""
    grupo = db.get(GrupoEspacio, grupo_id)
    if grupo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el grupo de espacios",
        )

    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    cambios: list[tuple[str, str | None, str | None]] = []
    if "nombre" in enviados and enviados["nombre"] is not None:
        try:
            nombre = normalizar_nombre(enviados["nombre"], "El nombre")
        except ReglaDeAgenda as regla:
            return _rechazo(regla)
        if grupo_en_uso(db, nombre, excluir=grupo.id):
            return _rechazo(
                ReglaDeAgenda("Ya existe un grupo con ese nombre", "nombre")
            )
        if grupo.nombre != nombre:
            cambios.append(("nombre", grupo.nombre, nombre))
            grupo.nombre = nombre

    if "descripcion" in enviados:
        descripcion = normalizar_descripcion(enviados["descripcion"])
        if grupo.descripcion != descripcion:
            cambios.append(("descripcion", grupo.descripcion, descripcion))
            grupo.descripcion = descripcion

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_GRUPO,
            entidad_id=grupo.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()
    return GrupoEspacioRead.model_validate(grupo)


# ---------------------------------------------------------------------------
# Espacios de atención
# ---------------------------------------------------------------------------


@router.get("/espacios-atencion", response_model=EspacioAtencionList)
def listar_espacios(
    q: str | None = None,
    estado: str | None = None,
    grupo_espacio_id: uuid.UUID | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> EspacioAtencionList:
    """List care spaces with their group resolved (UCE-REC-30 paso 4)."""
    limite = _limite(limit)
    condiciones = _condiciones(EspacioAtencion, q, estado)
    if grupo_espacio_id is not None:
        condiciones.append(EspacioAtencion.grupo_espacio_id == grupo_espacio_id)

    total = (
        db.scalar(select(func.count()).select_from(EspacioAtencion).where(*condiciones))
        or 0
    )
    filas = list(
        db.scalars(
            select(EspacioAtencion)
            .where(*condiciones)
            .order_by(EspacioAtencion.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return EspacioAtencionList(
        items=serializar_espacios(db, filas),
        total=total,
        limit=limite,
        offset=offset,
    )


@router.get("/espacios-atencion/{espacio_id}", response_model=EspacioAtencionRead)
def obtener_espacio(
    espacio_id: uuid.UUID,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> EspacioAtencionRead:
    """Return one care space, used by the edition form on a cold load."""
    return serializar_espacio(db, _obtener_espacio(db, espacio_id))


def _obtener_espacio(db: Session, espacio_id: uuid.UUID) -> EspacioAtencion:
    espacio = db.get(EspacioAtencion, espacio_id)
    if espacio is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el espacio de atención",
        )
    return espacio


@router.post(
    "/espacios-atencion",
    response_model=EspacioAtencionRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_espacio(
    request: Request,
    datos: EspacioAtencionCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> EspacioAtencionRead | JSONResponse:
    """Create a care space (UCE-REC-30 paso 4)."""
    try:
        nombre = normalizar_nombre(datos.nombre, "El nombre")
        tipo = validar_tipo_espacio(datos.tipo_espacio)
        capacidad = validar_capacidad(datos.capacidad_paralela)
        resolver_grupo(db, datos.grupo_espacio_id)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    espacio = EspacioAtencion(
        nombre=nombre,
        tipo_espacio=tipo,
        capacidad_paralela=capacidad,
        grupo_espacio_id=datos.grupo_espacio_id,
        descripcion=normalizar_descripcion(datos.descripcion),
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(espacio)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_ESPACIO,
        entidad_id=espacio.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre), ("tipo_espacio", None, tipo)],
    )
    db.commit()
    return serializar_espacio(db, espacio)


@router.patch("/espacios-atencion/{espacio_id}", response_model=EspacioAtencionRead)
def actualizar_espacio(
    request: Request,
    espacio_id: uuid.UUID,
    datos: EspacioAtencionUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> EspacioAtencionRead | JSONResponse:
    """Modify a care space (UCE-REC-30 paso 4)."""
    espacio = _obtener_espacio(db, espacio_id)

    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    cambios: list[tuple[str, str | None, str | None]] = []
    try:
        if enviados.get("nombre") is not None:
            nombre = normalizar_nombre(enviados["nombre"], "El nombre")
            if espacio.nombre != nombre:
                cambios.append(("nombre", espacio.nombre, nombre))
                espacio.nombre = nombre

        if enviados.get("tipo_espacio") is not None:
            tipo = validar_tipo_espacio(enviados["tipo_espacio"])
            if espacio.tipo_espacio != tipo:
                cambios.append(("tipo_espacio", espacio.tipo_espacio, tipo))
                espacio.tipo_espacio = tipo

        if enviados.get("capacidad_paralela") is not None:
            capacidad = validar_capacidad(enviados["capacidad_paralela"])
            if espacio.capacidad_paralela != capacidad:
                cambios.append(
                    (
                        "capacidad_paralela",
                        str(espacio.capacidad_paralela),
                        str(capacidad),
                    )
                )
                espacio.capacidad_paralela = capacidad

        if "grupo_espacio_id" in enviados:
            resolver_grupo(db, enviados["grupo_espacio_id"])
            if espacio.grupo_espacio_id != enviados["grupo_espacio_id"]:
                cambios.append(
                    (
                        "grupo_espacio_id",
                        str(espacio.grupo_espacio_id),
                        str(enviados["grupo_espacio_id"]),
                    )
                )
                espacio.grupo_espacio_id = enviados["grupo_espacio_id"]

        if "descripcion" in enviados:
            descripcion = normalizar_descripcion(enviados["descripcion"])
            if espacio.descripcion != descripcion:
                cambios.append(("descripcion", espacio.descripcion, descripcion))
                espacio.descripcion = descripcion
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_ESPACIO,
            entidad_id=espacio.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()
    return serializar_espacio(db, espacio)


@router.post("/espacios-atencion/{espacio_id}/baja", response_model=EspacioAtencionRead)
def dar_de_baja_espacio(
    request: Request,
    espacio_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> EspacioAtencionRead:
    """Deactivate a space logically (UCE-REC-30 postcondición), audited."""
    espacio = _obtener_espacio(db, espacio_id)

    if espacio.estado == EstadoActivo.INACTIVO.value:
        return serializar_espacio(db, espacio)

    anterior = espacio.estado
    espacio.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD_ESPACIO,
        entidad_id=espacio.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, espacio.estado)],
    )
    db.commit()
    return serializar_espacio(db, espacio)


# ---------------------------------------------------------------------------
# Tipos de bloqueo
# ---------------------------------------------------------------------------


@router.get("/tipos-bloqueo", response_model=TipoBloqueoList)
def listar_tipos_bloqueo(
    q: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> TipoBloqueoList:
    """List the block-type catalog (UCE-REC-30 paso 5)."""
    limite = _limite(limit)
    condiciones = []
    if q and q.strip():
        condiciones.append(TipoBloqueo.nombre.ilike(f"%{q.strip()}%"))

    total = (
        db.scalar(select(func.count()).select_from(TipoBloqueo).where(*condiciones))
        or 0
    )
    filas = list(
        db.scalars(
            select(TipoBloqueo)
            .where(*condiciones)
            .order_by(TipoBloqueo.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return TipoBloqueoList(
        items=[TipoBloqueoRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/tipos-bloqueo",
    response_model=TipoBloqueoRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_tipo_bloqueo(
    request: Request,
    datos: TipoBloqueoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> TipoBloqueoRead | JSONResponse:
    """Create a block type (UCE-REC-30 paso 5)."""
    try:
        nombre = normalizar_nombre(datos.nombre, "El nombre")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    if tipo_bloqueo_en_uso(db, nombre):
        return _rechazo(
            ReglaDeAgenda("Ya existe un tipo de bloqueo con ese nombre", "nombre")
        )

    tipo = TipoBloqueo(
        nombre=nombre, descripcion=normalizar_descripcion(datos.descripcion)
    )
    db.add(tipo)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return _rechazo(
            ReglaDeAgenda("Ya existe un tipo de bloqueo con ese nombre", "nombre")
        )

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_TIPO_BLOQUEO,
        entidad_id=tipo.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre)],
    )
    db.commit()
    return TipoBloqueoRead.model_validate(tipo)


@router.patch("/tipos-bloqueo/{tipo_id}", response_model=TipoBloqueoRead)
def actualizar_tipo_bloqueo(
    request: Request,
    tipo_id: uuid.UUID,
    datos: TipoBloqueoUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> TipoBloqueoRead | JSONResponse:
    """Modify a block type (UCE-REC-30 paso 5)."""
    tipo = _obtener_tipo_bloqueo(db, tipo_id)

    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    cambios: list[tuple[str, str | None, str | None]] = []
    if enviados.get("nombre") is not None:
        try:
            nombre = normalizar_nombre(enviados["nombre"], "El nombre")
        except ReglaDeAgenda as regla:
            return _rechazo(regla)
        if tipo_bloqueo_en_uso(db, nombre, excluir=tipo.id):
            return _rechazo(
                ReglaDeAgenda("Ya existe un tipo de bloqueo con ese nombre", "nombre")
            )
        if tipo.nombre != nombre:
            cambios.append(("nombre", tipo.nombre, nombre))
            tipo.nombre = nombre

    if "descripcion" in enviados:
        descripcion = normalizar_descripcion(enviados["descripcion"])
        if tipo.descripcion != descripcion:
            cambios.append(("descripcion", tipo.descripcion, descripcion))
            tipo.descripcion = descripcion

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_TIPO_BLOQUEO,
            entidad_id=tipo.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()
    return TipoBloqueoRead.model_validate(tipo)


def _obtener_tipo_bloqueo(db: Session, tipo_id: uuid.UUID) -> TipoBloqueo:
    tipo = db.get(TipoBloqueo, tipo_id)
    if tipo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el tipo de bloqueo",
        )
    return tipo
