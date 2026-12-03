"""Unavailable-period and agenda-block endpoints (UCE-REC-08, REC-27, REC-30).

Two resources of REC-U10 live here. ``periodo_inhabilitado`` declares
feriados and recesos (REC-30 paso 6); ``bloqueo_agenda`` declares a block on
one space, on one group, or global (REC-30 paso 7). The day/franja block of
REC-U01 uses the same ``/bloqueos-agenda`` route with no space and no group:
it is one storage, two screens (``A13``).

Both answer the overlap **inside** the representation, never as a rejection:
UCE-REC-30 excepciones de los pasos 6 y 7 say the overlap is informed and the
Administrator decides whether to keep both.

A block over a range with active turnos is rejected (UCE-REC-08 excepción del
paso 6). The list the dialog needs comes from the calendar read
(``GET /agenda/turnos``), so the error body keeps the pinned
``{"detail": "..."}`` shape.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.models.agenda import BloqueoAgenda, PeriodoInhabilitado
from app.models.enums import AccionAuditoria, EstadoActivo
from app.schemas.agenda import (
    BloqueoAgendaCreate,
    BloqueoAgendaList,
    BloqueoAgendaRead,
    BloqueoAgendaUpdate,
    PeriodoInhabilitadoCreate,
    PeriodoInhabilitadoList,
    PeriodoInhabilitadoRead,
    PeriodoInhabilitadoUpdate,
)
from app.services.agenda import (
    ReglaDeAgenda,
    normalizar_nombre,
    resolver_espacio,
    resolver_grupo,
    resolver_tipo_bloqueo,
    serializar_bloqueo,
    serializar_periodo,
    solapamientos_bloqueo,
    solapamientos_periodo,
    turnos_activos_en_rango,
    validar_alcance_bloqueo,
    validar_rango,
    validar_recurrencia,
)
from app.services.audit import registrar_auditoria

router = APIRouter(tags=["agenda"])

MODULO = "agenda"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

ADMIN = ("administrador",)

ENTIDAD_PERIODO = "periodo_inhabilitado"
ENTIDAD_BLOQUEO = "bloqueo_agenda"


def _rechazo(regla: ReglaDeAgenda) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _estado(estado: str | None) -> list:
    if not estado:
        return []
    permitidos = {EstadoActivo.ACTIVO.value, EstadoActivo.INACTIVO.value}
    if estado not in permitidos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El estado debe ser activo o inactivo",
        )
    return [estado]


# ---------------------------------------------------------------------------
# Periodos inhabilitados
# ---------------------------------------------------------------------------


@router.get("/periodos-inhabilitados", response_model=PeriodoInhabilitadoList)
def listar_periodos(
    estado: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> PeriodoInhabilitadoList:
    """List unavailable periods (UCE-REC-30 paso 6)."""
    limite = min(limit, LIMITE_MAXIMO)
    condiciones = []
    if estado:
        condiciones.append(PeriodoInhabilitado.estado == estado)
    if fecha_desde is not None:
        condiciones.append(PeriodoInhabilitado.fecha_fin >= fecha_desde)
    if fecha_hasta is not None:
        condiciones.append(PeriodoInhabilitado.fecha_inicio <= fecha_hasta)

    total = (
        db.scalar(
            select(func.count()).select_from(PeriodoInhabilitado).where(*condiciones)
        )
        or 0
    )
    filas = list(
        db.scalars(
            select(PeriodoInhabilitado)
            .where(*condiciones)
            .order_by(PeriodoInhabilitado.fecha_inicio)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return PeriodoInhabilitadoList(
        items=[serializar_periodo(db, fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/periodos-inhabilitados",
    response_model=PeriodoInhabilitadoRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_periodo(
    request: Request,
    datos: PeriodoInhabilitadoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> PeriodoInhabilitadoRead | JSONResponse:
    """Declare an unavailable period (UCE-REC-30 paso 6)."""
    try:
        resolver_tipo_bloqueo(db, datos.tipo_bloqueo_id)
        recurrencia = validar_recurrencia(datos.recurrencia)
        validar_rango(
            datos.fecha_inicio, datos.fecha_fin, datos.hora_inicio, datos.hora_fin
        )
        motivo = normalizar_nombre(datos.motivo, "El motivo")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    periodo = PeriodoInhabilitado(
        tipo_bloqueo_id=datos.tipo_bloqueo_id,
        usuario_id=actor.id,
        fecha_inicio=datos.fecha_inicio,
        fecha_fin=datos.fecha_fin,
        hora_inicio=datos.hora_inicio,
        hora_fin=datos.hora_fin,
        motivo=motivo,
        recurrencia=recurrencia,
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(periodo)
    db.flush()

    solapamientos = solapamientos_periodo(
        db,
        fecha_inicio=periodo.fecha_inicio,
        fecha_fin=periodo.fecha_fin,
        hora_inicio=periodo.hora_inicio,
        hora_fin=periodo.hora_fin,
        excluir=periodo.id,
    )

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_PERIODO,
        entidad_id=periodo.id,
        direccion_ip=client_ip(request),
        cambios=[
            ("fecha_inicio", None, str(periodo.fecha_inicio)),
            ("fecha_fin", None, str(periodo.fecha_fin)),
            ("motivo", None, motivo),
        ],
    )
    db.commit()
    return serializar_periodo(db, periodo, solapamientos)


@router.patch(
    "/periodos-inhabilitados/{periodo_id}", response_model=PeriodoInhabilitadoRead
)
def actualizar_periodo(
    request: Request,
    periodo_id: uuid.UUID,
    datos: PeriodoInhabilitadoUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> PeriodoInhabilitadoRead | JSONResponse:
    """Modify an unavailable period (UCE-REC-30 paso 6)."""
    periodo = _obtener_periodo(db, periodo_id)
    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    fecha_inicio = enviados.get("fecha_inicio", periodo.fecha_inicio)
    fecha_fin = enviados.get("fecha_fin", periodo.fecha_fin)
    hora_inicio = enviados.get("hora_inicio", periodo.hora_inicio)
    hora_fin = enviados.get("hora_fin", periodo.hora_fin)

    try:
        if enviados.get("tipo_bloqueo_id") is not None:
            resolver_tipo_bloqueo(db, enviados["tipo_bloqueo_id"])
        recurrencia = (
            validar_recurrencia(enviados["recurrencia"])
            if enviados.get("recurrencia") is not None
            else periodo.recurrencia
        )
        validar_rango(fecha_inicio, fecha_fin, hora_inicio, hora_fin)
        motivo = (
            normalizar_nombre(enviados["motivo"], "El motivo")
            if enviados.get("motivo") is not None
            else periodo.motivo
        )
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    cambios: list[tuple[str, str | None, str | None]] = []
    for campo, anterior, nuevo in (
        ("tipo_bloqueo_id", periodo.tipo_bloqueo_id, enviados.get("tipo_bloqueo_id")),
        ("fecha_inicio", periodo.fecha_inicio, fecha_inicio),
        ("fecha_fin", periodo.fecha_fin, fecha_fin),
        ("hora_inicio", periodo.hora_inicio, hora_inicio),
        ("hora_fin", periodo.hora_fin, hora_fin),
        ("recurrencia", periodo.recurrencia, recurrencia),
        ("motivo", periodo.motivo, motivo),
    ):
        if nuevo is not None and anterior != nuevo:
            cambios.append((campo, str(anterior), str(nuevo)))

    periodo.tipo_bloqueo_id = enviados.get("tipo_bloqueo_id", periodo.tipo_bloqueo_id)
    periodo.fecha_inicio = fecha_inicio
    periodo.fecha_fin = fecha_fin
    periodo.hora_inicio = hora_inicio
    periodo.hora_fin = hora_fin
    periodo.recurrencia = recurrencia
    periodo.motivo = motivo

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_PERIODO,
            entidad_id=periodo.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()

    solapamientos = solapamientos_periodo(
        db,
        fecha_inicio=periodo.fecha_inicio,
        fecha_fin=periodo.fecha_fin,
        hora_inicio=periodo.hora_inicio,
        hora_fin=periodo.hora_fin,
        excluir=periodo.id,
    )
    return serializar_periodo(db, periodo, solapamientos)


@router.post(
    "/periodos-inhabilitados/{periodo_id}/baja", response_model=PeriodoInhabilitadoRead
)
def dar_de_baja_periodo(
    request: Request,
    periodo_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> PeriodoInhabilitadoRead:
    """Deactivate a period logically (UCE-REC-30 postcondición), audited."""
    periodo = _obtener_periodo(db, periodo_id)
    if periodo.estado == EstadoActivo.INACTIVO.value:
        return serializar_periodo(db, periodo)

    anterior = periodo.estado
    periodo.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD_PERIODO,
        entidad_id=periodo.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, periodo.estado)],
    )
    db.commit()
    return serializar_periodo(db, periodo)


def _obtener_periodo(db: Session, periodo_id: uuid.UUID) -> PeriodoInhabilitado:
    periodo = db.get(PeriodoInhabilitado, periodo_id)
    if periodo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el periodo inhabilitado",
        )
    return periodo


# ---------------------------------------------------------------------------
# Bloqueos de agenda
# ---------------------------------------------------------------------------


@router.get("/bloqueos-agenda", response_model=BloqueoAgendaList)
def listar_bloqueos(
    estado: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    espacio_id: uuid.UUID | None = None,
    grupo_espacio_id: uuid.UUID | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> BloqueoAgendaList:
    """List agenda blocks (UCE-REC-30 paso 7)."""
    limite = min(limit, LIMITE_MAXIMO)
    condiciones = []
    if estado:
        condiciones.append(BloqueoAgenda.estado == estado)
    if fecha_desde is not None:
        condiciones.append(BloqueoAgenda.fecha_fin >= fecha_desde)
    if fecha_hasta is not None:
        condiciones.append(BloqueoAgenda.fecha_inicio <= fecha_hasta)
    if espacio_id is not None:
        condiciones.append(BloqueoAgenda.espacio_id == espacio_id)
    if grupo_espacio_id is not None:
        condiciones.append(BloqueoAgenda.grupo_espacio_id == grupo_espacio_id)

    total = (
        db.scalar(select(func.count()).select_from(BloqueoAgenda).where(*condiciones))
        or 0
    )
    filas = list(
        db.scalars(
            select(BloqueoAgenda)
            .where(*condiciones)
            .order_by(BloqueoAgenda.fecha_inicio)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return BloqueoAgendaList(
        items=[serializar_bloqueo(db, fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/bloqueos-agenda",
    response_model=BloqueoAgendaRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_bloqueo(
    request: Request,
    datos: BloqueoAgendaCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> BloqueoAgendaRead | JSONResponse:
    """Block a day/franja, a space or a group (UCE-REC-08, UCE-REC-30 paso 7)."""
    try:
        resolver_tipo_bloqueo(db, datos.tipo_bloqueo_id)
        validar_alcance_bloqueo(datos.espacio_id, datos.grupo_espacio_id)
        if datos.espacio_id is not None:
            resolver_espacio(db, datos.espacio_id)
        if datos.grupo_espacio_id is not None:
            resolver_grupo(db, datos.grupo_espacio_id)
        validar_rango(
            datos.fecha_inicio, datos.fecha_fin, datos.hora_inicio, datos.hora_fin
        )
        motivo = normalizar_nombre(datos.motivo, "El motivo")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    activos = turnos_activos_en_rango(
        db,
        fecha_inicio=datos.fecha_inicio,
        fecha_fin=datos.fecha_fin,
        hora_inicio=datos.hora_inicio,
        hora_fin=datos.hora_fin,
    )
    if activos:
        return _rechazo(
            ReglaDeAgenda(
                "No se puede aplicar el bloqueo: hay turnos activos en el período"
            )
        )

    bloqueo = BloqueoAgenda(
        tipo_bloqueo_id=datos.tipo_bloqueo_id,
        espacio_id=datos.espacio_id,
        grupo_espacio_id=datos.grupo_espacio_id,
        usuario_id=actor.id,
        fecha_inicio=datos.fecha_inicio,
        fecha_fin=datos.fecha_fin,
        hora_inicio=datos.hora_inicio,
        hora_fin=datos.hora_fin,
        motivo=motivo,
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(bloqueo)
    db.flush()

    solapamientos = solapamientos_bloqueo(
        db,
        espacio_id=bloqueo.espacio_id,
        grupo_espacio_id=bloqueo.grupo_espacio_id,
        fecha_inicio=bloqueo.fecha_inicio,
        fecha_fin=bloqueo.fecha_fin,
        hora_inicio=bloqueo.hora_inicio,
        hora_fin=bloqueo.hora_fin,
        excluir=bloqueo.id,
    )

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.BLOQUEAR,
        entidad_afectada=ENTIDAD_BLOQUEO,
        entidad_id=bloqueo.id,
        direccion_ip=client_ip(request),
        cambios=[
            ("fecha_inicio", None, str(bloqueo.fecha_inicio)),
            ("fecha_fin", None, str(bloqueo.fecha_fin)),
            ("motivo", None, motivo),
        ],
    )
    db.commit()
    return serializar_bloqueo(db, bloqueo, solapamientos)


@router.patch("/bloqueos-agenda/{bloqueo_id}", response_model=BloqueoAgendaRead)
def actualizar_bloqueo(
    request: Request,
    bloqueo_id: uuid.UUID,
    datos: BloqueoAgendaUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> BloqueoAgendaRead | JSONResponse:
    """Modify an agenda block (UCE-REC-30 paso 7)."""
    bloqueo = _obtener_bloqueo(db, bloqueo_id)
    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    espacio_id = enviados.get("espacio_id", bloqueo.espacio_id)
    grupo_espacio_id = enviados.get("grupo_espacio_id", bloqueo.grupo_espacio_id)
    fecha_inicio = enviados.get("fecha_inicio", bloqueo.fecha_inicio)
    fecha_fin = enviados.get("fecha_fin", bloqueo.fecha_fin)
    hora_inicio = enviados.get("hora_inicio", bloqueo.hora_inicio)
    hora_fin = enviados.get("hora_fin", bloqueo.hora_fin)

    try:
        if enviados.get("tipo_bloqueo_id") is not None:
            resolver_tipo_bloqueo(db, enviados["tipo_bloqueo_id"])
        validar_alcance_bloqueo(espacio_id, grupo_espacio_id)
        if espacio_id is not None:
            resolver_espacio(db, espacio_id)
        if grupo_espacio_id is not None:
            resolver_grupo(db, grupo_espacio_id)
        validar_rango(fecha_inicio, fecha_fin, hora_inicio, hora_fin)
        motivo = (
            normalizar_nombre(enviados["motivo"], "El motivo")
            if enviados.get("motivo") is not None
            else bloqueo.motivo
        )
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    cambios: list[tuple[str, str | None, str | None]] = []
    for campo, anterior, nuevo in (
        ("tipo_bloqueo_id", bloqueo.tipo_bloqueo_id, enviados.get("tipo_bloqueo_id")),
        ("espacio_id", bloqueo.espacio_id, espacio_id),
        ("grupo_espacio_id", bloqueo.grupo_espacio_id, grupo_espacio_id),
        ("fecha_inicio", bloqueo.fecha_inicio, fecha_inicio),
        ("fecha_fin", bloqueo.fecha_fin, fecha_fin),
        ("hora_inicio", bloqueo.hora_inicio, hora_inicio),
        ("hora_fin", bloqueo.hora_fin, hora_fin),
        ("motivo", bloqueo.motivo, motivo),
    ):
        if anterior != nuevo:
            cambios.append((campo, str(anterior), str(nuevo)))

    bloqueo.tipo_bloqueo_id = enviados.get("tipo_bloqueo_id", bloqueo.tipo_bloqueo_id)
    bloqueo.espacio_id = espacio_id
    bloqueo.grupo_espacio_id = grupo_espacio_id
    bloqueo.fecha_inicio = fecha_inicio
    bloqueo.fecha_fin = fecha_fin
    bloqueo.hora_inicio = hora_inicio
    bloqueo.hora_fin = hora_fin
    bloqueo.motivo = motivo

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_BLOQUEO,
            entidad_id=bloqueo.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()

    solapamientos = solapamientos_bloqueo(
        db,
        espacio_id=bloqueo.espacio_id,
        grupo_espacio_id=bloqueo.grupo_espacio_id,
        fecha_inicio=bloqueo.fecha_inicio,
        fecha_fin=bloqueo.fecha_fin,
        hora_inicio=bloqueo.hora_inicio,
        hora_fin=bloqueo.hora_fin,
        excluir=bloqueo.id,
    )
    return serializar_bloqueo(db, bloqueo, solapamientos)


@router.post(
    "/bloqueos-agenda/{bloqueo_id}/desbloquear", response_model=BloqueoAgendaRead
)
@router.post("/bloqueos-agenda/{bloqueo_id}/baja", response_model=BloqueoAgendaRead)
def desbloquear(
    request: Request,
    bloqueo_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> BloqueoAgendaRead:
    """Unblock a range, audited and idempotent.

    One transition, two screens: REC-U01 calls it ``desbloquear`` (UCE-REC-27
    pasos 5-8) and REC-U10's Bloqueos tab calls it ``baja`` (UCE-REC-30
    postcondición). Level 3 carries the state in ``bloqueo_agenda.estado``, so
    both names reach the same logical transition.
    """
    bloqueo = _obtener_bloqueo(db, bloqueo_id)
    if bloqueo.estado == EstadoActivo.INACTIVO.value:
        return serializar_bloqueo(db, bloqueo)

    anterior = bloqueo.estado
    bloqueo.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD_BLOQUEO,
        entidad_id=bloqueo.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, bloqueo.estado)],
    )
    db.commit()
    return serializar_bloqueo(db, bloqueo)


def _obtener_bloqueo(db: Session, bloqueo_id: uuid.UUID) -> BloqueoAgenda:
    bloqueo = db.get(BloqueoAgenda, bloqueo_id)
    if bloqueo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el bloqueo de agenda",
        )
    return bloqueo
