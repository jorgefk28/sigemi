"""Appointment rules (UCE-REC-06, REC-15, REC-20, REC-21, REC-22, REC-24).

The slot decision is never re-implemented here: every write that places an
appointment in the grid asks ``agenda_disponibilidad.calcular_disponibilidad``
whether that exact ``fecha_hora`` is a bookable slot of the shared formula
(A15). That single call answers both "is it inside the configured grid" and
"is it still free", which is what REC-20 excepción del paso 6 and REC-22
excepción del paso 7 demand.

Two level-1 rules have no column behind them and are recorded, not simulated:

- **REC-24 precondición** «El tipo de análisis debe requerir múltiples tomas»:
  level 3 has no field declaring that a type needs several samples, so the
  series only enforces N >= 2 (a one-appointment series is a plain turno).
- **REC-04 / oferta de reagendación**: the automatic reassignment is a system
  process with no screen (out of scope of T4b), so cancelling, no-show and
  rescheduling free the slot but do not create an ``oferta_reagendacion``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agenda import (
    BloqueoAgenda,
    PeriodoInhabilitado,
    Turno,
)
from app.models.catalogs import TipoAnalisis
from app.models.clinical import Paciente
from app.models.enums import EstadoActivo, TurnoEstado
from app.schemas.agenda import TurnoRead
from app.services.agenda import ReglaDeAgenda
from app.services.agenda_disponibilidad import (
    SinConfiguracionAgenda,
    franjas_del_dia,
)
from app.services.pacientes import limpiar_dni

#: The textual message of REC-20 excepción del paso 6 and REC-22 excepción
#: del paso 7. One message, one place.
HORARIO_NO_DISPONIBLE = "El horario seleccionado ya no está disponible"

#: A cancellation inside this window needs the extra confirmation of REC-21.
VENTANA_CANCELACION = timedelta(hours=24)


class ReglaDeTurno(ReglaDeAgenda):
    """A rejected appointment operation (same shape as ``ReglaDeAgenda``)."""


def resolver_paciente(
    db: Session,
    *,
    paciente_id: uuid.UUID | None,
    dni: str | None,
) -> Paciente:
    """Resolve the patient by id or by normalized DNI (REC-20 pasos 2-4).

    An inactive patient cannot receive a new appointment (REC-19
    postcondición), so the baja answers the same field error.
    """
    if (paciente_id is None) == (dni is None):
        raise ReglaDeTurno(
            "Debe indicar el paciente por identificador o por DNI, no ambos",
            "paciente_id",
        )

    paciente: Paciente | None
    if paciente_id is not None:
        paciente = db.get(Paciente, paciente_id)
        campo = "paciente_id"
    else:
        normalizado = limpiar_dni(dni or "")
        paciente = db.scalar(select(Paciente).where(Paciente.dni == normalizado))
        campo = "dni"

    if paciente is None:
        raise ReglaDeTurno("Paciente no encontrado", campo)
    if paciente.estado != EstadoActivo.ACTIVO.value:
        raise ReglaDeTurno("El paciente está inactivo y no puede recibir turnos", campo)
    return paciente


def resolver_tipo_analisis(db: Session, tipo_id: uuid.UUID) -> TipoAnalisis:
    """Load the analysis type, rejecting an unknown or inactive one."""
    tipo = db.get(TipoAnalisis, tipo_id)
    if tipo is None:
        raise ReglaDeTurno("No se encontró el tipo de análisis", "tipo_analisis_id")
    if tipo.estado != EstadoActivo.ACTIVO.value:
        raise ReglaDeTurno("El tipo de análisis está inactivo", "tipo_analisis_id")
    return tipo


def validar_franja(
    db: Session,
    *,
    fecha_hora: datetime,
    profesional_id: uuid.UUID | None = None,
    campo: str = "fecha_hora",
) -> None:
    """Require *fecha_hora* to be a free slot of the shared formula (A15)."""
    if fecha_hora.tzinfo is None:
        raise ReglaDeTurno("La fecha y hora deben incluir la zona horaria", campo)

    try:
        franjas = franjas_del_dia(
            db,
            fecha=fecha_hora.astimezone(UTC).date(),
            profesional_id=profesional_id,
        )
    except SinConfiguracionAgenda:
        raise ReglaDeTurno(
            "Todavía no hay una configuración de agenda", campo
        ) from None

    for franja in franjas:
        if franja.fecha_hora == fecha_hora.astimezone(UTC):
            if not franja.disponible:
                raise ReglaDeTurno(HORARIO_NO_DISPONIBLE, campo)
            return

    raise ReglaDeTurno(HORARIO_NO_DISPONIBLE, campo)


def validar_futuro(fecha_hora: datetime, campo: str = "fecha_hora") -> None:
    """A new appointment cannot be placed in the past."""
    if fecha_hora <= datetime.now(UTC):
        raise ReglaDeTurno("La fecha y hora del turno debe ser futura", campo)


def crear_turno(
    db: Session,
    *,
    paciente: Paciente,
    tipo_analisis_id: uuid.UUID,
    fecha_hora: datetime,
    serie_id: uuid.UUID | None = None,
    estado: str = TurnoEstado.CONFIRMADO.value,
) -> Turno:
    """Insert one appointment; the caller owns the transaction and the audit.

    ``telefono_contacto`` comes from the patient: REC-20 never asks for a
    phone, and the column is mandatory.
    """
    turno = Turno(
        paciente_id=paciente.id,
        tipo_analisis_id=tipo_analisis_id,
        serie_id=serie_id,
        fecha_hora=fecha_hora,
        telefono_contacto=paciente.telefono,
        estado=estado,
        reprogramaciones=0,
    )
    db.add(turno)
    db.flush()
    return turno


def serializar_turno(db: Session, turno: Turno) -> TurnoRead:
    """Build the API representation of one appointment."""
    paciente = db.get(Paciente, turno.paciente_id)
    tipo = (
        db.get(TipoAnalisis, turno.tipo_analisis_id)
        if turno.tipo_analisis_id is not None
        else None
    )
    return TurnoRead(
        id=turno.id,
        paciente_id=turno.paciente_id,
        paciente_dni=paciente.dni if paciente is not None else "",
        paciente_nombre=paciente.nombre if paciente is not None else "",
        paciente_apellido=paciente.apellido if paciente is not None else "",
        paciente_nivel_registro=(
            paciente.nivel_registro if paciente is not None else "temprano"
        ),
        datos_incompletos=datos_incompletos(paciente),
        indicacion_medica_id=turno.indicacion_medica_id,
        tipo_analisis_id=turno.tipo_analisis_id,
        tipo_analisis_nombre=tipo.nombre if tipo is not None else None,
        serie_id=turno.serie_id,
        profesional_id=turno.profesional_id,
        espacio_id=turno.espacio_id,
        fecha_hora=turno.fecha_hora,
        telefono_contacto=turno.telefono_contacto,
        estado=turno.estado,
        reprogramaciones=turno.reprogramaciones,
        motivo_cancelacion=turno.motivo_cancelacion,
        motivo_reprogramacion=turno.motivo_reprogramacion,
        motivo_inasistencia=turno.motivo_inasistencia,
        fecha_creacion=turno.fecha_creacion,
        fecha_atencion=turno.fecha_atencion,
    )


def serializar_turnos(db: Session, turnos: list[Turno]) -> list[TurnoRead]:
    """Build the API representation of several appointments."""
    return [serializar_turno(db, turno) for turno in turnos]


def datos_incompletos(paciente: Paciente | None) -> bool:
    """REC-15 paso 6: the demographics REC-16 lists as optional are missing."""
    if paciente is None:
        return True
    return not (paciente.domicilio and paciente.obra_social)


def obtener_turno(db: Session, turno_id: uuid.UUID) -> Turno:
    """Load an appointment or answer the Spanish 404."""
    from fastapi import HTTPException, status

    turno = db.get(Turno, turno_id)
    if turno is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el turno",
        )
    return turno


def validar_cancelable(turno: Turno) -> None:
    """Only ``confirmado``/``pendiente`` are cancellable (REC-21 precondición)."""
    if turno.estado not in (
        TurnoEstado.CONFIRMADO.value,
        TurnoEstado.PENDIENTE.value,
    ):
        raise ReglaDeTurno(
            f"El turno está {turno.estado.replace('_', ' ')} y no se puede cancelar"
        )


def exige_confirmacion_extra(turno: Turno, ahora: datetime | None = None) -> bool:
    """REC-21 excepción del paso 2: inside 24 h the confirmation is explicit."""
    ahora = ahora or datetime.now(UTC)
    return turno.fecha_hora - ahora < VENTANA_CANCELACION


def validar_reprogramable(turno: Turno) -> None:
    """Only ``confirmado``/``pendiente`` are reschedulable (REC-22 precondición)."""
    if turno.estado not in (
        TurnoEstado.CONFIRMADO.value,
        TurnoEstado.PENDIENTE.value,
    ):
        raise ReglaDeTurno(
            f"El turno está {turno.estado.replace('_', ' ')} y no se puede reprogramar"
        )


#: A18: the third rescheduling needs an Administrator.
LIMITE_REPROGRAMACIONES = 2


def exige_administrador(turno: Turno) -> bool:
    """A18: with ``reprogramaciones == 2`` the third one is Administrator-only."""
    return turno.reprogramaciones >= LIMITE_REPROGRAMACIONES


def es_hoy(fecha_hora: datetime, ahora: datetime | None = None) -> bool:
    """REC-15 precondición: attendance is taken on the day of the appointment."""
    ahora = ahora or datetime.now(UTC)
    return fecha_hora.astimezone(UTC).date() == ahora.astimezone(UTC).date()


def validar_asistencia(turno: Turno, ahora: datetime | None = None) -> None:
    """REC-15 precondición y excepción del paso 2."""
    if turno.estado != TurnoEstado.CONFIRMADO.value:
        raise ReglaDeTurno("El turno ya fue marcado y no se puede volver a marcar")
    if not es_hoy(turno.fecha_hora, ahora):
        raise ReglaDeTurno("Sólo se puede registrar la asistencia de un turno de hoy")


def condiciones_turnos(
    *,
    desde: date | None = None,
    hasta: date | None = None,
    dni: str | None = None,
    estado: str | None = None,
) -> list:
    """The REC-06 paso 4 filters, shared by the listing and its count.

    ``fecha_hora`` is stored in UTC, so the day boundaries are UTC days and
    the upper bound is exclusive of the next midnight, like the audit listing.
    """
    condiciones = []
    if desde is not None:
        condiciones.append(
            Turno.fecha_hora >= datetime.combine(desde, time.min, tzinfo=UTC)
        )
    if hasta is not None:
        condiciones.append(
            Turno.fecha_hora
            < datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=UTC)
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
            raise ReglaDeTurno("El estado del turno no es válido", "estado")
        condiciones.append(Turno.estado == estado)
    return condiciones


def turnos_en_rango(
    db: Session,
    *,
    desde: date,
    hasta: date,
    dni: str | None = None,
    estado: str | None = None,
) -> list[Turno]:
    """Appointments of a date range, with the REC-06 paso 4 filters."""
    condiciones = condiciones_turnos(desde=desde, hasta=hasta, dni=dni, estado=estado)
    return list(
        db.scalars(select(Turno).where(*condiciones).order_by(Turno.fecha_hora)).all()
    )


def bloqueos_del_rango(db: Session, *, desde: date, hasta: date) -> list[BloqueoAgenda]:
    """Active blocks touching the range, for the grid."""
    return list(
        db.scalars(
            select(BloqueoAgenda)
            .where(
                BloqueoAgenda.estado == EstadoActivo.ACTIVO.value,
                BloqueoAgenda.fecha_fin >= desde,
                BloqueoAgenda.fecha_inicio <= hasta,
            )
            .order_by(BloqueoAgenda.fecha_inicio)
        ).all()
    )


def periodos_del_rango(
    db: Session, *, desde: date, hasta: date
) -> list[PeriodoInhabilitado]:
    """Active unavailable periods touching the range, for the grid."""
    return list(
        db.scalars(
            select(PeriodoInhabilitado)
            .where(
                PeriodoInhabilitado.estado == EstadoActivo.ACTIVO.value,
                PeriodoInhabilitado.fecha_fin >= desde,
                PeriodoInhabilitado.fecha_inicio <= hasta,
            )
            .order_by(PeriodoInhabilitado.fecha_inicio)
        ).all()
    )


__all__ = [
    "HORARIO_NO_DISPONIBLE",
    "LIMITE_REPROGRAMACIONES",
    "ReglaDeTurno",
    "bloqueos_del_rango",
    "condiciones_turnos",
    "crear_turno",
    "datos_incompletos",
    "es_hoy",
    "exige_administrador",
    "exige_confirmacion_extra",
    "obtener_turno",
    "periodos_del_rango",
    "resolver_paciente",
    "resolver_tipo_analisis",
    "serializar_turno",
    "serializar_turnos",
    "turnos_en_rango",
    "validar_asistencia",
    "validar_cancelable",
    "validar_franja",
    "validar_futuro",
    "validar_reprogramable",
]
