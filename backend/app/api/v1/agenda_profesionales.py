"""Professional availability and absence endpoints (UCE-REC-30 paso 8).

REC-U10's "Profesionales" tab configures, per professional, a weekly
availability and punctual absences. The professional is a ``profesional`` row
1:1 with a ``bioquimico`` user (level 3 L200), so the selector is fed by
``GET /profesionales``, which lists only users that hold that role **and** have
the row.

``ausencia_profesional.reprogramacion_aplicada`` is exposed but never written
here: level 1 gives no sequence that offers rescheduling on an absence
(assumption A19, residual gap G12). The column stays ``false``.

Every write audits (UCE-REC-30 paso 9); the whole tab is administrator-only.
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
from app.models.access import Profesional, Rol, Usuario, UsuarioRol
from app.models.agenda import AusenciaProfesional, DisponibilidadProfesional
from app.models.enums import AccionAuditoria, EstadoActivo, RolCodigo
from app.schemas.agenda import (
    AusenciaProfesionalCreate,
    AusenciaProfesionalList,
    AusenciaProfesionalRead,
    AusenciaProfesionalUpdate,
    DisponibilidadProfesionalCreate,
    DisponibilidadProfesionalList,
    DisponibilidadProfesionalRead,
    DisponibilidadProfesionalUpdate,
    ProfesionalList,
    ProfesionalRead,
)
from app.services.agenda import (
    ReglaDeAgenda,
    normalizar_nombre,
    validar_rango,
)
from app.services.audit import registrar_auditoria

router = APIRouter(tags=["agenda"])

MODULO = "agenda"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

ADMIN = ("administrador",)

ENTIDAD_DISPONIBILIDAD = "disponibilidad_profesional"
ENTIDAD_AUSENCIA = "ausencia_profesional"

LETRAS = ("L", "M", "X", "J", "V", "S", "D")


def _rechazo(regla: ReglaDeAgenda) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _resolver_profesional(db: Session, profesional_id: uuid.UUID) -> Profesional:
    profesional = db.get(Profesional, profesional_id)
    if profesional is None:
        raise ReglaDeAgenda("No se encontró el profesional", "profesional_id")
    return profesional


def _validar_dia(valor: str) -> str:
    if valor not in LETRAS:
        raise ReglaDeAgenda(
            "El día de la semana debe ser una letra de L a D", "dia_semana"
        )
    return valor


def _validar_maximo(valor: int) -> int:
    if valor < 1:
        raise ReglaDeAgenda(
            "El máximo de turnos por franja debe ser al menos uno",
            "max_turnos_por_franja",
        )
    return valor


def _validar_bandas(
    inicio_manana: object,
    fin_manana: object,
    inicio_tarde: object,
    fin_tarde: object,
) -> None:
    """Both bands must be complete and increasing, when declared."""
    for etiqueta, inicio, fin, campo_fin in (
        ("mañana", inicio_manana, fin_manana, "horario_fin_manana"),
        ("tarde", inicio_tarde, fin_tarde, "horario_fin_tarde"),
    ):
        if (inicio is None) != (fin is None):
            raise ReglaDeAgenda(
                f"La franja de la {etiqueta} debe tener inicio y fin",
                campo_fin,
            )
        if inicio is not None and fin is not None and fin <= inicio:  # type: ignore[operator]
            raise ReglaDeAgenda(
                f"El horario de fin de la {etiqueta} debe ser posterior al de inicio",
                campo_fin,
            )


# ---------------------------------------------------------------------------
# Profesionales (selector de REC-U10)
# ---------------------------------------------------------------------------


@router.get("/profesionales", response_model=ProfesionalList)
def listar_profesionales(
    q: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> ProfesionalList:
    """List professionals: users with the ``bioquimico`` role and the row."""
    limite = min(limit, LIMITE_MAXIMO)
    statement = (
        select(Profesional, Usuario)
        .join(Usuario, Usuario.id == Profesional.usuario_id)
        .join(UsuarioRol, UsuarioRol.usuario_id == Usuario.id)
        .join(Rol, Rol.id == UsuarioRol.rol_id)
        .where(Rol.codigo == RolCodigo.BIOQUIMICO.value)
    )
    if q and q.strip():
        patron = f"%{q.strip()}%"
        statement = statement.where(
            (Usuario.nombre.ilike(patron))
            | (Usuario.apellido.ilike(patron))
            | (Profesional.matricula.ilike(patron))
        )

    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    filas = db.execute(
        statement.order_by(Usuario.apellido, Usuario.nombre)
        .limit(limite)
        .offset(offset)
    ).all()

    return ProfesionalList(
        items=[
            ProfesionalRead(
                id=profesional.id,
                usuario_id=usuario.id,
                nombre=usuario.nombre,
                apellido=usuario.apellido,
                matricula=profesional.matricula,
                especialidad=profesional.especialidad,
                estado=profesional.estado,
            )
            for profesional, usuario in filas
        ],
        total=total,
        limit=limite,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# Disponibilidad semanal
# ---------------------------------------------------------------------------


@router.get(
    "/profesionales/{profesional_id}/disponibilidades",
    response_model=DisponibilidadProfesionalList,
)
def listar_disponibilidades(
    profesional_id: uuid.UUID,
    estado: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> DisponibilidadProfesionalList:
    """List weekly availability rows (UCE-REC-30 paso 8)."""
    limite = min(limit, LIMITE_MAXIMO)
    condiciones = []
    if profesional_id is not None:
        condiciones.append(DisponibilidadProfesional.profesional_id == profesional_id)
    if estado:
        condiciones.append(DisponibilidadProfesional.estado == estado)

    total = (
        db.scalar(
            select(func.count())
            .select_from(DisponibilidadProfesional)
            .where(*condiciones)
        )
        or 0
    )
    filas = list(
        db.scalars(
            select(DisponibilidadProfesional)
            .where(*condiciones)
            .order_by(
                DisponibilidadProfesional.profesional_id,
                DisponibilidadProfesional.dia_semana,
            )
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return DisponibilidadProfesionalList(
        items=[DisponibilidadProfesionalRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/profesionales/{profesional_id}/disponibilidades",
    response_model=DisponibilidadProfesionalRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_disponibilidad(
    request: Request,
    profesional_id: uuid.UUID,
    datos: DisponibilidadProfesionalCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> DisponibilidadProfesionalRead | JSONResponse:
    """Declare a professional's weekly availability (UCE-REC-30 paso 8)."""
    try:
        _resolver_profesional(db, profesional_id)
        dia = _validar_dia(datos.dia_semana)
        maximo = _validar_maximo(datos.max_turnos_por_franja)
        _validar_bandas(
            datos.horario_inicio_manana,
            datos.horario_fin_manana,
            datos.horario_inicio_tarde,
            datos.horario_fin_tarde,
        )
        if datos.horario_inicio_manana is None and datos.horario_inicio_tarde is None:
            raise ReglaDeAgenda(
                "Debe declarar al menos una franja horaria",
                "horario_inicio_manana",
            )
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    fila = DisponibilidadProfesional(
        profesional_id=profesional_id,
        dia_semana=dia,
        horario_inicio_manana=datos.horario_inicio_manana,
        horario_fin_manana=datos.horario_fin_manana,
        horario_inicio_tarde=datos.horario_inicio_tarde,
        horario_fin_tarde=datos.horario_fin_tarde,
        max_turnos_por_franja=maximo,
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(fila)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_DISPONIBILIDAD,
        entidad_id=fila.id,
        direccion_ip=client_ip(request),
        cambios=[("dia_semana", None, dia)],
    )
    db.commit()
    return DisponibilidadProfesionalRead.model_validate(fila)


@router.patch(
    "/profesionales/{profesional_id}/disponibilidades/{fila_id}",
    response_model=DisponibilidadProfesionalRead,
)
def actualizar_disponibilidad(
    request: Request,
    profesional_id: uuid.UUID,
    fila_id: uuid.UUID,
    datos: DisponibilidadProfesionalUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> DisponibilidadProfesionalRead | JSONResponse:
    """Modify a weekly availability row (UCE-REC-30 paso 8)."""
    fila = _obtener_disponibilidad(db, profesional_id, fila_id)
    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    dia = enviados.get("dia_semana", fila.dia_semana)
    maximo = enviados.get("max_turnos_por_franja", fila.max_turnos_por_franja)
    inicio_manana = enviados.get("horario_inicio_manana", fila.horario_inicio_manana)
    fin_manana = enviados.get("horario_fin_manana", fila.horario_fin_manana)
    inicio_tarde = enviados.get("horario_inicio_tarde", fila.horario_inicio_tarde)
    fin_tarde = enviados.get("horario_fin_tarde", fila.horario_fin_tarde)

    try:
        dia = _validar_dia(dia)
        maximo = _validar_maximo(maximo)
        _validar_bandas(inicio_manana, fin_manana, inicio_tarde, fin_tarde)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    cambios: list[tuple[str, str | None, str | None]] = []
    for campo, anterior, nuevo in (
        ("dia_semana", fila.dia_semana, dia),
        ("horario_inicio_manana", fila.horario_inicio_manana, inicio_manana),
        ("horario_fin_manana", fila.horario_fin_manana, fin_manana),
        ("horario_inicio_tarde", fila.horario_inicio_tarde, inicio_tarde),
        ("horario_fin_tarde", fila.horario_fin_tarde, fin_tarde),
        ("max_turnos_por_franja", fila.max_turnos_por_franja, maximo),
    ):
        if anterior != nuevo:
            cambios.append((campo, str(anterior), str(nuevo)))

    fila.dia_semana = dia
    fila.horario_inicio_manana = inicio_manana
    fila.horario_fin_manana = fin_manana
    fila.horario_inicio_tarde = inicio_tarde
    fila.horario_fin_tarde = fin_tarde
    fila.max_turnos_por_franja = maximo

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_DISPONIBILIDAD,
            entidad_id=fila.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()
    return DisponibilidadProfesionalRead.model_validate(fila)


@router.post(
    "/profesionales/{profesional_id}/disponibilidades/{fila_id}/baja",
    response_model=DisponibilidadProfesionalRead,
)
def dar_de_baja_disponibilidad(
    request: Request,
    profesional_id: uuid.UUID,
    fila_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> DisponibilidadProfesionalRead:
    """Deactivate a weekly availability row logically, audited."""
    fila = _obtener_disponibilidad(db, profesional_id, fila_id)
    if fila.estado == EstadoActivo.INACTIVO.value:
        return DisponibilidadProfesionalRead.model_validate(fila)

    anterior = fila.estado
    fila.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD_DISPONIBILIDAD,
        entidad_id=fila.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, fila.estado)],
    )
    db.commit()
    return DisponibilidadProfesionalRead.model_validate(fila)


def _obtener_disponibilidad(
    db: Session, profesional_id: uuid.UUID, fila_id: uuid.UUID
) -> DisponibilidadProfesional:
    fila = db.get(DisponibilidadProfesional, fila_id)
    if fila is None or fila.profesional_id != profesional_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la disponibilidad del profesional",
        )
    return fila


# ---------------------------------------------------------------------------
# Ausencias
# ---------------------------------------------------------------------------


@router.get(
    "/profesionales/{profesional_id}/ausencias",
    response_model=AusenciaProfesionalList,
)
def listar_ausencias(
    profesional_id: uuid.UUID,
    estado: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ADMIN)),
) -> AusenciaProfesionalList:
    """List recorded absences (UCE-REC-30 paso 8)."""
    limite = min(limit, LIMITE_MAXIMO)
    condiciones = [AusenciaProfesional.profesional_id == profesional_id]
    if estado:
        condiciones.append(AusenciaProfesional.estado == estado)
    if fecha_desde is not None:
        condiciones.append(AusenciaProfesional.fecha_fin >= fecha_desde)
    if fecha_hasta is not None:
        condiciones.append(AusenciaProfesional.fecha_inicio <= fecha_hasta)

    total = (
        db.scalar(
            select(func.count()).select_from(AusenciaProfesional).where(*condiciones)
        )
        or 0
    )
    filas = list(
        db.scalars(
            select(AusenciaProfesional)
            .where(*condiciones)
            .order_by(AusenciaProfesional.fecha_inicio)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return AusenciaProfesionalList(
        items=[AusenciaProfesionalRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.post(
    "/profesionales/{profesional_id}/ausencias",
    response_model=AusenciaProfesionalRead,
    status_code=status.HTTP_201_CREATED,
)
def crear_ausencia(
    request: Request,
    profesional_id: uuid.UUID,
    datos: AusenciaProfesionalCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> AusenciaProfesionalRead | JSONResponse:
    """Register a punctual absence (UCE-REC-30 paso 8)."""
    try:
        _resolver_profesional(db, profesional_id)
        validar_rango(
            datos.fecha_inicio, datos.fecha_fin, datos.hora_inicio, datos.hora_fin
        )
        motivo = normalizar_nombre(datos.motivo, "El motivo")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    ausencia = AusenciaProfesional(
        profesional_id=profesional_id,
        usuario_id=actor.id,
        fecha_inicio=datos.fecha_inicio,
        fecha_fin=datos.fecha_fin,
        hora_inicio=datos.hora_inicio,
        hora_fin=datos.hora_fin,
        motivo=motivo,
        reprogramacion_aplicada=False,
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(ausencia)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD_AUSENCIA,
        entidad_id=ausencia.id,
        direccion_ip=client_ip(request),
        cambios=[
            ("fecha_inicio", None, str(ausencia.fecha_inicio)),
            ("fecha_fin", None, str(ausencia.fecha_fin)),
            ("motivo", None, motivo),
        ],
    )
    db.commit()
    return AusenciaProfesionalRead.model_validate(ausencia)


@router.patch(
    "/profesionales/{profesional_id}/ausencias/{ausencia_id}",
    response_model=AusenciaProfesionalRead,
)
def actualizar_ausencia(
    request: Request,
    profesional_id: uuid.UUID,
    ausencia_id: uuid.UUID,
    datos: AusenciaProfesionalUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> AusenciaProfesionalRead | JSONResponse:
    """Modify an absence (UCE-REC-30 paso 8)."""
    ausencia = _obtener_ausencia(db, profesional_id, ausencia_id)
    enviados = datos.model_dump(exclude_unset=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    fecha_inicio = enviados.get("fecha_inicio", ausencia.fecha_inicio)
    fecha_fin = enviados.get("fecha_fin", ausencia.fecha_fin)
    hora_inicio = enviados.get("hora_inicio", ausencia.hora_inicio)
    hora_fin = enviados.get("hora_fin", ausencia.hora_fin)

    try:
        validar_rango(fecha_inicio, fecha_fin, hora_inicio, hora_fin)
        motivo = (
            normalizar_nombre(enviados["motivo"], "El motivo")
            if enviados.get("motivo") is not None
            else ausencia.motivo
        )
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    cambios: list[tuple[str, str | None, str | None]] = []
    for campo, anterior, nuevo in (
        ("fecha_inicio", ausencia.fecha_inicio, fecha_inicio),
        ("fecha_fin", ausencia.fecha_fin, fecha_fin),
        ("hora_inicio", ausencia.hora_inicio, hora_inicio),
        ("hora_fin", ausencia.hora_fin, hora_fin),
        ("motivo", ausencia.motivo, motivo),
    ):
        if anterior != nuevo:
            cambios.append((campo, str(anterior), str(nuevo)))

    ausencia.fecha_inicio = fecha_inicio
    ausencia.fecha_fin = fecha_fin
    ausencia.hora_inicio = hora_inicio
    ausencia.hora_fin = hora_fin
    ausencia.motivo = motivo

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD_AUSENCIA,
            entidad_id=ausencia.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()
    return AusenciaProfesionalRead.model_validate(ausencia)


@router.post(
    "/profesionales/{profesional_id}/ausencias/{ausencia_id}/baja",
    response_model=AusenciaProfesionalRead,
)
def dar_de_baja_ausencia(
    request: Request,
    profesional_id: uuid.UUID,
    ausencia_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ADMIN)),
) -> AusenciaProfesionalRead:
    """Deactivate an absence logically, audited."""
    ausencia = _obtener_ausencia(db, profesional_id, ausencia_id)
    if ausencia.estado == EstadoActivo.INACTIVO.value:
        return AusenciaProfesionalRead.model_validate(ausencia)

    anterior = ausencia.estado
    ausencia.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD_AUSENCIA,
        entidad_id=ausencia.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, ausencia.estado)],
    )
    db.commit()
    return AusenciaProfesionalRead.model_validate(ausencia)


def _obtener_ausencia(
    db: Session, profesional_id: uuid.UUID, ausencia_id: uuid.UUID
) -> AusenciaProfesional:
    ausencia = db.get(AusenciaProfesional, ausencia_id)
    if ausencia is None or ausencia.profesional_id != profesional_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la ausencia del profesional",
        )
    return ausencia
