"""Appointment endpoints: agenda grid, manual booking, series, cancellation,
rescheduling and attendance (UCE-REC-06, REC-15, REC-20, REC-21, REC-22,
REC-24).

The grid has two reads: ``GET /agenda/calendario`` returns everything REC-U01
draws for a range (appointments plus blocks and unavailable periods), and
``GET /agenda/turnos`` keeps the standard ``{items,total,limit,offset}``
envelope with the REC-06 paso 4 filters.

Every write audits. The WhatsApp confirmation and the reminder of REC-20
pasos 9-10 are **not** implemented here: ``services/notificaciones`` delivers
an OTP for an analysis, and a booking message is a different template that
would need a provider decision (T6 is blocked). The slot is booked and
audited; the notification seam is reported in the feature log.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.base import utcnow
from app.db.session import get_db
from app.models.access import Usuario
from app.models.agenda import Turno
from app.models.clinical import Paciente
from app.models.enums import AccionAuditoria, TurnoEstado
from app.schemas.agenda import (
    AsistenciaTurno,
    CalendarioRead,
    CancelarTurno,
    ReprogramarTurno,
    SerieCreate,
    SerieRead,
    TurnoCreate,
    TurnoList,
    TurnoRead,
)
from app.services.access import roles_de_usuario
from app.services.agenda import ReglaDeAgenda, serializar_bloqueo, serializar_periodo
from app.services.agenda_turnos import (
    ReglaDeTurno,
    bloqueos_del_rango,
    crear_turno,
    exige_administrador,
    exige_confirmacion_extra,
    obtener_turno,
    periodos_del_rango,
    resolver_paciente,
    resolver_tipo_analisis,
    serializar_turno,
    serializar_turnos,
    turnos_en_rango,
    validar_asistencia,
    validar_cancelable,
    validar_franja,
    validar_futuro,
    validar_reprogramable,
)
from app.services.audit import registrar_auditoria
from app.services.pacientes import limpiar_dni

router = APIRouter(tags=["agenda"])

MODULO = "turnos"
ENTIDAD = "turno"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

#: A calendar read never spans more than a quarter, so one request cannot ask
#: for years of rows.
DIAS_MAXIMOS_CALENDARIO = 92

ROLES = ("bioquimico", "administrador")


def _rechazo(regla: ReglaDeAgenda) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


# ---------------------------------------------------------------------------
# Lecturas
# ---------------------------------------------------------------------------


@router.get("/agenda/turnos", response_model=TurnoList)
def listar_turnos(
    desde: date | None = None,
    hasta: date | None = None,
    dni: str | None = None,
    estado: str | None = None,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> TurnoList | JSONResponse:
    """List appointments with the REC-06 paso 4 filters."""
    limite = min(limit, LIMITE_MAXIMO)

    condiciones = []
    if desde is not None:
        condiciones.append(
            Turno.fecha_hora
            >= datetime.combine(desde, datetime.min.time(), tzinfo=None)
        )
    if hasta is not None:
        condiciones.append(
            Turno.fecha_hora
            < datetime.combine(
                hasta + timedelta(days=1), datetime.min.time(), tzinfo=None
            )
        )
    if dni and dni.strip():
        condiciones.append(
            Turno.paciente_id.in_(
                select(Paciente.id).where(Paciente.dni == limpiar_dni(dni))
            )
        )
    if estado:
        permitidos = {miembro.value for miembro in TurnoEstado}
        if estado not in permitidos:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El estado del turno no es válido",
            )
        condiciones.append(Turno.estado == estado)

    total = db.scalar(select(func.count()).select_from(Turno).where(*condiciones)) or 0
    filas = list(
        db.scalars(
            select(Turno)
            .where(*condiciones)
            .order_by(Turno.fecha_hora)
            .limit(limite)
            .offset(offset)
        ).all()
    )
    return TurnoList(
        items=serializar_turnos(db, filas),
        total=total,
        limit=limite,
        offset=offset,
    )


@router.get("/agenda", response_model=CalendarioRead)
def calendario(
    desde: date,
    hasta: date,
    dni: str | None = None,
    estado: str | None = None,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> CalendarioRead | JSONResponse:
    """Everything the REC-U01 grid renders for a bounded range.

    Not a paged list: the grid draws the appointments together with the blocks
    and unavailable periods of the window (REC-06 paso 2), so the shape is the
    window itself and ``GET /agenda/turnos`` keeps the standard envelope.
    """
    if hasta < desde:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La fecha de fin no puede ser anterior a la de inicio",
        )
    if (hasta - desde).days > DIAS_MAXIMOS_CALENDARIO:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "El rango del calendario no puede superar los "
                f"{DIAS_MAXIMOS_CALENDARIO} días"
            ),
        )

    try:
        turnos = turnos_en_rango(db, desde=desde, hasta=hasta, dni=dni, estado=estado)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    return CalendarioRead(
        turnos=serializar_turnos(db, turnos),
        bloqueos=[
            serializar_bloqueo(db, fila)
            for fila in bloqueos_del_rango(db, desde=desde, hasta=hasta)
        ],
        periodos=[
            serializar_periodo(db, fila)
            for fila in periodos_del_rango(db, desde=desde, hasta=hasta)
        ],
    )


@router.get("/turnos/{turno_id}", response_model=TurnoRead)
def obtener_un_turno(
    turno_id: uuid.UUID,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> TurnoRead:
    """Return one appointment, used by REC-U04's header on a cold load."""
    return serializar_turno(db, obtener_turno(db, turno_id))


# ---------------------------------------------------------------------------
# Altas
# ---------------------------------------------------------------------------


@router.post("/turnos", response_model=TurnoRead, status_code=status.HTTP_201_CREATED)
def crear_turno_manual(
    request: Request,
    datos: TurnoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
) -> TurnoRead | JSONResponse:
    """Book one appointment manually (UCE-REC-20 pasos 2-11)."""
    try:
        paciente = resolver_paciente(db, paciente_id=datos.paciente_id, dni=datos.dni)
        resolver_tipo_analisis(db, datos.tipo_analisis_id)
        validar_futuro(datos.fecha_hora)
        validar_franja(db, fecha_hora=datos.fecha_hora)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    turno = crear_turno(
        db,
        paciente=paciente,
        tipo_analisis_id=datos.tipo_analisis_id,
        fecha_hora=datos.fecha_hora,
    )

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD,
        entidad_id=turno.id,
        direccion_ip=client_ip(request),
        cambios=[
            ("paciente_id", None, str(paciente.id)),
            ("fecha_hora", None, turno.fecha_hora.isoformat()),
            ("estado", None, turno.estado),
        ],
    )
    db.commit()
    return serializar_turno(db, turno)


@router.post(
    "/turnos-seriados", response_model=SerieRead, status_code=status.HTTP_201_CREATED
)
def crear_serie(
    request: Request,
    datos: SerieCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
) -> SerieRead | JSONResponse:
    """Book a series, transactional (UCE-REC-24 pasos 2-8).

    A single unavailable toma rejects the whole series: no partial serie is
    left behind (excepción del paso 6).
    """
    if len(datos.tomas) < 2:
        return _rechazo(ReglaDeTurno("Una serie requiere al menos dos tomas", "tomas"))

    fechas_hora = [toma.fecha_hora for toma in datos.tomas]
    if len(set(fechas_hora)) != len(fechas_hora):
        return _rechazo(
            ReglaDeTurno(
                "La serie no puede tener dos tomas en el mismo horario", "tomas"
            )
        )

    try:
        paciente = resolver_paciente(db, paciente_id=datos.paciente_id, dni=datos.dni)
        resolver_tipo_analisis(db, datos.tipo_analisis_id)
        for fecha_hora in fechas_hora:
            validar_futuro(fecha_hora, campo="tomas")
            validar_franja(db, fecha_hora=fecha_hora, campo="tomas")
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    serie_id = uuid.uuid4()
    turnos = [
        crear_turno(
            db,
            paciente=paciente,
            tipo_analisis_id=datos.tipo_analisis_id,
            fecha_hora=fecha_hora,
            serie_id=serie_id,
        )
        for fecha_hora in fechas_hora
    ]

    for turno in turnos:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.CREAR,
            entidad_afectada=ENTIDAD,
            entidad_id=turno.id,
            direccion_ip=client_ip(request),
            cambios=[
                ("serie_id", None, str(serie_id)),
                ("fecha_hora", None, turno.fecha_hora.isoformat()),
            ],
        )
    db.commit()
    return SerieRead(serie_id=serie_id, turnos=serializar_turnos(db, turnos))


# ---------------------------------------------------------------------------
# Transiciones
# ---------------------------------------------------------------------------


@router.post("/turnos/{turno_id}/cancelar", response_model=TurnoRead)
def cancelar_turno(
    request: Request,
    turno_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
    datos: CancelarTurno | None = None,
) -> TurnoRead | JSONResponse:
    """Cancel an appointment (UCE-REC-21 pasos 4-10).

    Inside 24 h the caller must send ``confirmar_fuera_de_plazo``: the UCE
    requires an additional explicit confirmation (excepción del paso 2).
    """
    turno = obtener_turno(db, turno_id)

    try:
        validar_cancelable(turno)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    confirmado = datos.confirmar_fuera_de_plazo if datos is not None else False
    if exige_confirmacion_extra(turno) and not confirmado:
        return _rechazo(
            ReglaDeTurno(
                "El turno está a menos de 24 horas: confirme la cancelación "
                "para continuar"
            )
        )

    anterior = turno.estado
    turno.estado = TurnoEstado.CANCELADO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=turno.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, turno.estado)],
    )
    db.commit()
    return serializar_turno(db, turno)


@router.post("/turnos/{turno_id}/reprogramar", response_model=TurnoRead)
def reprogramar_turno(
    request: Request,
    turno_id: uuid.UUID,
    datos: ReprogramarTurno,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
) -> TurnoRead | JSONResponse:
    """Reschedule an appointment (UCE-REC-22 pasos 3-13).

    The third rescheduling is Administrator-only (A18): a ``bioquimico``
    session answers ``403`` and the appointment is untouched.
    """
    turno = obtener_turno(db, turno_id)

    try:
        validar_reprogramable(turno)
        validar_futuro(datos.fecha_hora)
        validar_franja(
            db,
            fecha_hora=datos.fecha_hora,
            profesional_id=turno.profesional_id,
        )
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    if exige_administrador(turno) and not _es_administrador(db, actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "El turno alcanzó el límite de reprogramaciones: sólo un "
                "Administrador puede reprogramarlo"
            ),
        )

    anterior = turno.fecha_hora
    turno.fecha_hora = datos.fecha_hora
    turno.reprogramaciones += 1
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=turno.id,
        direccion_ip=client_ip(request),
        cambios=[
            ("fecha_hora", anterior.isoformat(), turno.fecha_hora.isoformat()),
            (
                "reprogramaciones",
                str(turno.reprogramaciones - 1),
                str(turno.reprogramaciones),
            ),
        ],
    )
    db.commit()
    return serializar_turno(db, turno)


@router.post("/turnos/{turno_id}/asistencia", response_model=TurnoRead)
def registrar_asistencia(
    request: Request,
    turno_id: uuid.UUID,
    datos: AsistenciaTurno,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ROLES)),
) -> TurnoRead | JSONResponse:
    """Register attendance (UCE-REC-15 secuencias Presente y Ausente)."""
    turno = obtener_turno(db, turno_id)

    try:
        validar_asistencia(turno)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    anterior = turno.estado
    cambios: list[tuple[str, str | None, str | None]] = [("estado", anterior, "")]
    if datos.asistencia == "presente":
        turno.estado = TurnoEstado.ATENDIDO.value
        turno.fecha_atencion = utcnow()
        cambios.append(("fecha_atencion", None, turno.fecha_atencion.isoformat()))
    else:
        turno.estado = TurnoEstado.NO_ASISTIO.value
        motivo = (datos.motivo_inasistencia or "").strip() or None
        turno.motivo_inasistencia = motivo
        if motivo is not None:
            cambios.append(("motivo_inasistencia", None, motivo))
    cambios[0] = ("estado", anterior, turno.estado)

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=turno.id,
        direccion_ip=client_ip(request),
        cambios=cambios,
    )
    db.commit()
    return serializar_turno(db, turno)


def _es_administrador(db: Session, usuario: Usuario) -> bool:
    """A18: the third rescheduling is executed only by an Administrator."""
    return "administrador" in set(roles_de_usuario(db, usuario.id))


__all__ = ["router"]
