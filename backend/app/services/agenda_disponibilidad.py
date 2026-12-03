"""The single availability formula (UCE-REC-30 paso 9, decision A15).

REC-U02, REC-U03 and REC-U04 consume this module; the UI never recomputes it.
The order is the one the approved spec fixes:

1. slots derived from ``configuracion_agenda`` (``dias_habiles``, morning and
   afternoon bands, ``duracion_turno``, ``intervalo_entre_turnos``);
2. minus the ``periodo_inhabilitado`` in force (REC-30 paso 6);
3. minus the ``bloqueo_agenda`` in force — global, by space or by group
   (REC-30 paso 7 and REC-08);
4. minus the turnos already booked in each slot;
5. clipped by the professional's weekly availability and absences
   (REC-30 paso 8).

Layer 5 only applies when the caller passes a ``profesional_id``: no manual
booking UCE chooses a professional (level-2 decision 5), so the alta composes
layers 1-4. That is the tension recorded with A15 and ratified by the owner.

**Time-zone assumption (A-T4b-3, recorded in the feature log)**: the repo
stores every ``timestamptz`` in UTC and derives "today" from the UTC day
boundary (``services/pacientes.tiene_turnos_vigentes``, ``lista_espera``).
This module follows the same convention: the configuration times are
interpreted on the same clock the slots are stored with, so a slot at 08:00
is stored and read back as 08:00Z. A per-lab time zone is not in level 3 and
inventing one would silently shift every existing turno.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agenda import (
    AusenciaProfesional,
    BloqueoAgenda,
    ConfiguracionAgenda,
    DisponibilidadProfesional,
    PeriodoInhabilitado,
    Turno,
)
from app.models.enums import (
    DiaSemana,
    EstadoActivo,
    Recurrencia,
    TurnoEstado,
)
from app.schemas.agenda import (
    DisponibilidadRead,
    FranjaDisponibilidadRead,
)

#: ``date.weekday()`` (Monday=0) to the level-3 single-letter code.
LETRA_POR_DIA = (
    DiaSemana.LUNES.value,
    DiaSemana.MARTES.value,
    DiaSemana.MIERCOLES.value,
    DiaSemana.JUEVES.value,
    DiaSemana.VIERNES.value,
    DiaSemana.SABADO.value,
    DiaSemana.DOMINGO.value,
)

#: States that occupy a slot. ``cancelado``/``no_asistio``/``atendido`` do not
#: block a future slot: a cancelled appointment frees it (REC-21 paso 7).
ESTADOS_QUE_OCUPAN = (TurnoEstado.CONFIRMADO.value, TurnoEstado.PENDIENTE.value)

MOTIVO_DIA_NO_HABIL = "día_no_hábil"
MOTIVO_PERIODO = "periodo_inhabilitado"
MOTIVO_BLOQUEO = "bloqueo"
MOTIVO_AUSENCIA = "ausencia"
MOTIVO_COMPLETO = "completo"
MOTIVO_SIN_DISPONIBILIDAD = "sin_disponibilidad_profesional"
MOTIVO_FUERA_DE_DISPONIBILIDAD = "fuera_de_disponibilidad_profesional"


@dataclass
class _Franja:
    """Internal slot before the availability decision."""

    fecha_hora: datetime
    hora_inicio: time
    hora_fin: time
    banda: str
    capacidad: int
    reservados: int = 0
    disponible: bool = True
    motivo: str | None = None


@dataclass
class _DisponibilidadDia:
    fecha: date
    dia_semana: str
    habilitado: bool
    franjas: list[_Franja] = field(default_factory=list)
    motivo: str | None = None


def letra_de(fecha: date) -> str:
    """The single-letter weekday code of *fecha* (level 3: 'L'..'D')."""
    return LETRA_POR_DIA[fecha.weekday()]


def _franjas_del_dia(configuracion: ConfiguracionAgenda, fecha: date) -> list[_Franja]:
    """Slots of both bands for *fecha* (layer 1)."""
    franjas: list[_Franja] = []
    paso = timedelta(
        minutes=configuracion.duracion_turno + configuracion.intervalo_entre_turnos
    )
    duracion = timedelta(minutes=configuracion.duracion_turno)

    bandas = (
        (
            "manana",
            configuracion.horario_inicio_manana,
            configuracion.horario_fin_manana,
        ),
        (
            "tarde",
            configuracion.horario_inicio_tarde,
            configuracion.horario_fin_tarde,
        ),
    )
    for banda, inicio, fin in bandas:
        if inicio is None or fin is None:
            continue
        cursor = datetime.combine(fecha, inicio, tzinfo=UTC)
        limite = datetime.combine(fecha, fin, tzinfo=UTC)
        while cursor + duracion <= limite:
            franjas.append(
                _Franja(
                    fecha_hora=cursor,
                    hora_inicio=cursor.timetz().replace(tzinfo=None),
                    hora_fin=(cursor + duracion).timetz().replace(tzinfo=None),
                    banda=banda,
                    capacidad=configuracion.max_turnos_por_franja,
                )
            )
            cursor += paso
    return franjas


def _periodo_aplica(periodo: PeriodoInhabilitado, fecha: date) -> bool:
    """Whether *fecha* falls inside the period, honouring its recurrence."""
    if periodo.recurrencia == Recurrencia.NINGUNA.value:
        return periodo.fecha_inicio <= fecha <= periodo.fecha_fin

    if periodo.recurrencia == Recurrencia.SEMANAL.value:
        return (
            periodo.fecha_inicio <= fecha <= periodo.fecha_fin
            and fecha.weekday() == periodo.fecha_inicio.weekday()
        )

    # ``anual``: the month/day window repeats every year. The window is built
    # on the year of *fecha*, and a window that crosses New Year is split.
    inicio = date(fecha.year, periodo.fecha_inicio.month, periodo.fecha_inicio.day)
    fin = date(fecha.year, periodo.fecha_fin.month, periodo.fecha_fin.day)
    if fin >= inicio:
        return inicio <= fecha <= fin
    return fecha >= inicio or fecha <= fin


def _horas_solapan(
    hora_inicio: time | None,
    hora_fin: time | None,
    franja_inicio: time,
    franja_fin: time,
) -> bool:
    """A full-day range covers every slot; a timed range must intersect it."""
    if hora_inicio is None or hora_fin is None:
        return True
    return hora_inicio < franja_fin and franja_inicio < hora_fin


def _aplicar_periodos(db: Session, franjas: list[_Franja], fecha: date) -> None:
    """Layer 2: unavailable periods (REC-30 paso 6)."""
    periodos = list(
        db.scalars(
            select(PeriodoInhabilitado).where(
                PeriodoInhabilitado.estado == EstadoActivo.ACTIVO.value
            )
        ).all()
    )
    for periodo in periodos:
        if not _periodo_aplica(periodo, fecha):
            continue
        for franja in franjas:
            if franja.motivo is not None:
                continue
            if _horas_solapan(
                periodo.hora_inicio,
                periodo.hora_fin,
                franja.hora_inicio,
                franja.hora_fin,
            ):
                franja.disponible = False
                franja.motivo = MOTIVO_PERIODO


def _aplicar_bloqueos(db: Session, franjas: list[_Franja], fecha: date) -> None:
    """Layer 3: agenda blocks, global or scoped (REC-30 paso 7, REC-08).

    A block on one space or one group removes the whole slot: a turno carries
    no ``espacio_id`` at booking time (level-2 decision 5), so the agenda
    cannot attribute the slot to an unblocked space. Erring towards the block
    protects the reason it was declared (assumption A-T4b-4).
    """
    bloqueos = list(
        db.scalars(
            select(BloqueoAgenda).where(
                BloqueoAgenda.estado == EstadoActivo.ACTIVO.value,
                BloqueoAgenda.fecha_inicio <= fecha,
                BloqueoAgenda.fecha_fin >= fecha,
            )
        ).all()
    )
    for bloqueo in bloqueos:
        for franja in franjas:
            if franja.motivo is not None:
                continue
            if _horas_solapan(
                bloqueo.hora_inicio,
                bloqueo.hora_fin,
                franja.hora_inicio,
                franja.hora_fin,
            ):
                franja.disponible = False
                franja.motivo = MOTIVO_BLOQUEO


def _aplicar_turnos(db: Session, franjas: list[_Franja], fecha: date) -> None:
    """Layer 4: slots already booked (REC-30 paso 9)."""
    desde = datetime.combine(fecha, time.min, tzinfo=UTC)
    hasta = desde + timedelta(days=1)
    reservados: dict[datetime, int] = {}
    for turno in db.scalars(
        select(Turno).where(
            Turno.estado.in_(ESTADOS_QUE_OCUPAN),
            Turno.fecha_hora >= desde,
            Turno.fecha_hora < hasta,
        )
    ).all():
        reservados[turno.fecha_hora] = reservados.get(turno.fecha_hora, 0) + 1

    for franja in franjas:
        franja.reservados = reservados.get(franja.fecha_hora, 0)
        if franja.motivo is None and franja.reservados >= franja.capacidad:
            franja.disponible = False
            franja.motivo = MOTIVO_COMPLETO


def _aplicar_profesional(
    db: Session, franjas: list[_Franja], fecha: date, profesional_id: uuid.UUID
) -> None:
    """Layer 5: the professional's weekly availability and absences."""
    letra = letra_de(fecha)
    disponibilidades = list(
        db.scalars(
            select(DisponibilidadProfesional).where(
                DisponibilidadProfesional.profesional_id == profesional_id,
                DisponibilidadProfesional.dia_semana == letra,
                DisponibilidadProfesional.estado == EstadoActivo.ACTIVO.value,
            )
        ).all()
    )

    if not disponibilidades:
        for franja in franjas:
            if franja.motivo is None:
                franja.disponible = False
                franja.motivo = MOTIVO_SIN_DISPONIBILIDAD
    else:
        for franja in franjas:
            if franja.motivo is not None:
                continue
            dentro = any(
                _horas_solapan(
                    inicio,
                    fin,
                    franja.hora_inicio,
                    franja.hora_fin,
                )
                and franja.hora_inicio >= inicio
                and franja.hora_fin <= fin
                for inicio, fin in _bandas_de(disponibilidades)
            )
            if not dentro:
                franja.disponible = False
                franja.motivo = MOTIVO_FUERA_DE_DISPONIBILIDAD
            else:
                franja.capacidad = min(
                    franja.capacidad,
                    min(fila.max_turnos_por_franja for fila in disponibilidades),
                )
                if franja.reservados >= franja.capacidad:
                    franja.disponible = False
                    franja.motivo = MOTIVO_COMPLETO

    ausencias = list(
        db.scalars(
            select(AusenciaProfesional).where(
                AusenciaProfesional.profesional_id == profesional_id,
                AusenciaProfesional.estado == EstadoActivo.ACTIVO.value,
                AusenciaProfesional.fecha_inicio <= fecha,
                AusenciaProfesional.fecha_fin >= fecha,
            )
        ).all()
    )
    for ausencia in ausencias:
        for franja in franjas:
            if _horas_solapan(
                ausencia.hora_inicio,
                ausencia.hora_fin,
                franja.hora_inicio,
                franja.hora_fin,
            ):
                franja.disponible = False
                franja.motivo = MOTIVO_AUSENCIA


def _bandas_de(
    disponibilidades: list[DisponibilidadProfesional],
) -> list[tuple[time, time]]:
    """The (inicio, fin) bands a professional declared for that weekday."""
    bandas: list[tuple[time, time]] = []
    for fila in disponibilidades:
        if fila.horario_inicio_manana and fila.horario_fin_manana:
            bandas.append((fila.horario_inicio_manana, fila.horario_fin_manana))
        if fila.horario_inicio_tarde and fila.horario_fin_tarde:
            bandas.append((fila.horario_inicio_tarde, fila.horario_fin_tarde))
    return bandas


def franjas_del_dia(
    db: Session,
    *,
    fecha: date,
    profesional_id: uuid.UUID | None = None,
) -> list[_Franja]:
    """The formula applied to one day (layers 1-5), before serialization."""
    configuracion = db.scalar(select(ConfiguracionAgenda).limit(1))
    if configuracion is None:
        raise SinConfiguracionAgenda

    letra = letra_de(fecha)
    if letra not in configuracion.dias_habiles:
        return []

    franjas = _franjas_del_dia(configuracion, fecha)
    _aplicar_periodos(db, franjas, fecha)
    _aplicar_bloqueos(db, franjas, fecha)
    _aplicar_turnos(db, franjas, fecha)
    if profesional_id is not None:
        _aplicar_profesional(db, franjas, fecha, profesional_id)
    return franjas


def cupos(franja: _Franja) -> int:
    """Free parallel capacity of a block; zero when the block is not bookable."""
    if not franja.disponible:
        return 0
    return max(franja.capacidad - franja.reservados, 0)


def _hhmm(valor: time) -> str:
    """``HH:MM``, the shape the grid labels use."""
    return valor.strftime("%H:%M")


def calcular_disponibilidad(
    db: Session,
    *,
    desde: date,
    hasta: date,
    profesional_id: uuid.UUID | None = None,
) -> DisponibilidadRead:
    """The one availability formula shared by REC-U02, REC-U03 and REC-U04.

    The answer is the flat list of blocks of the range: the three screens show
    a grid, not a per-day envelope, and ``cupos`` already says whether a block
    can be picked.
    """
    if hasta < desde:
        raise RangoInvertido

    items: list[FranjaDisponibilidadRead] = []
    cursor = desde
    while cursor <= hasta:
        letra = letra_de(cursor)
        for franja in franjas_del_dia(db, fecha=cursor, profesional_id=profesional_id):
            items.append(
                FranjaDisponibilidadRead(
                    fecha=cursor,
                    hora_inicio=_hhmm(franja.hora_inicio),
                    hora_fin=_hhmm(franja.hora_fin),
                    cupos=cupos(franja),
                    disponible=franja.disponible,
                    motivo=franja.motivo,
                    dia_semana=letra,
                )
            )
        cursor += timedelta(days=1)

    return DisponibilidadRead(items=items)


class SinConfiguracionAgenda(Exception):
    """Raised when the agenda has no configuration row yet."""

    detail = "Todavía no hay una configuración de agenda"


class RangoInvertido(Exception):
    """Raised when ``hasta`` precedes ``desde``."""

    detail = "La fecha de fin no puede ser anterior a la de inicio"
