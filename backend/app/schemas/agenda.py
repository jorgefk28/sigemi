"""Agenda schemas (configuracion, espacios, grupos, tipos de bloqueo,
periodos inhabilitados, bloqueos, disponibilidad y ausencias de profesionales).

Level-3 source: ``Diagramas/modelo_esquema_bd_sigemi.md``, section
"Agenda / Atención". Field-level rules (horarios inconsistentes, duración no
positiva, rangos invertidos) are business validation and answer ``400`` +
``campo`` from ``app.services.agenda``; no schema bound pre-empts them with
the automatic ``422`` (AGENTS.md, response contract).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict

from app.schemas.access import Paginacion


class ConfiguracionAgendaRead(BaseModel):
    """The singleton agenda configuration as exposed by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    dias_habiles: list[str]
    horario_inicio_manana: time
    horario_fin_manana: time
    horario_inicio_tarde: time | None
    horario_fin_tarde: time | None
    duracion_turno: int
    intervalo_entre_turnos: int
    max_turnos_por_franja: int
    usuario_modificacion_id: uuid.UUID
    fecha_modificacion: datetime


class ConfiguracionAgendaCreate(BaseModel):
    """Payload of ``PUT /configuracion-agenda`` (UCE-REC-07 pasos 3-4).

    ``usuario_modificacion_id`` and ``fecha_modificacion`` are written by the
    backend and never accepted from the client.
    """

    dias_habiles: list[str]
    horario_inicio_manana: time
    horario_fin_manana: time
    horario_inicio_tarde: time | None = None
    horario_fin_tarde: time | None = None
    duracion_turno: int
    intervalo_entre_turnos: int
    max_turnos_por_franja: int


class GrupoEspacioRead(BaseModel):
    """A logical group of care spaces (level 3 ``grupo_espacio``)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nombre: str
    descripcion: str | None


class GrupoEspacioCreate(BaseModel):
    """Payload for a new group (UCE-REC-30 paso 4)."""

    nombre: str
    descripcion: str | None = None


class GrupoEspacioUpdate(BaseModel):
    """Partial modification of a group."""

    nombre: str | None = None
    descripcion: str | None = None


class GrupoEspacioList(Paginacion):
    items: list[GrupoEspacioRead]


class EspacioAtencionRead(BaseModel):
    """A care space as exposed by the API, with its group resolved."""

    id: uuid.UUID
    nombre: str
    tipo_espacio: str
    capacidad_paralela: int
    grupo_espacio_id: uuid.UUID | None
    grupo_espacio_nombre: str | None
    descripcion: str | None
    estado: str


class EspacioAtencionCreate(BaseModel):
    """Payload for a new care space (UCE-REC-30 paso 4)."""

    nombre: str
    tipo_espacio: str
    capacidad_paralela: int = 1
    grupo_espacio_id: uuid.UUID | None = None
    descripcion: str | None = None


class EspacioAtencionUpdate(BaseModel):
    """Partial modification of a care space."""

    nombre: str | None = None
    tipo_espacio: str | None = None
    capacidad_paralela: int | None = None
    grupo_espacio_id: uuid.UUID | None = None
    descripcion: str | None = None


class EspacioAtencionList(Paginacion):
    items: list[EspacioAtencionRead]


class TipoBloqueoRead(BaseModel):
    """A block-type catalog entry (level 3 ``tipo_bloqueo``).

    The table declares no ``estado`` column, so there is no logical baja to
    expose: see the schema gap recorded in ``agenda_espacios``.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nombre: str
    descripcion: str | None


class TipoBloqueoCreate(BaseModel):
    """Payload for a new block type (UCE-REC-30 paso 5)."""

    nombre: str
    descripcion: str | None = None


class TipoBloqueoUpdate(BaseModel):
    """Partial modification of a block type."""

    nombre: str | None = None
    descripcion: str | None = None


class TipoBloqueoList(Paginacion):
    items: list[TipoBloqueoRead]


class Solapamiento(BaseModel):
    """One existing row that overlaps the range being saved.

    UCE-REC-30 excepciones de los pasos 6 y 7 say the overlap is *informed*
    and the Administrator decides whether to keep both, so it travels inside
    the ``201`` representation instead of rejecting the request.
    """

    id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None
    hora_fin: time | None
    motivo: str


class PeriodoInhabilitadoRead(BaseModel):
    """A declared unavailable period (level 3 ``periodo_inhabilitado``)."""

    id: uuid.UUID
    tipo_bloqueo_id: uuid.UUID
    tipo_bloqueo_nombre: str
    usuario_id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None
    hora_fin: time | None
    motivo: str
    recurrencia: str
    estado: str
    solapamientos: list[Solapamiento] = []


class PeriodoInhabilitadoCreate(BaseModel):
    """Payload for a new unavailable period (UCE-REC-30 paso 6)."""

    tipo_bloqueo_id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str
    recurrencia: str = "ninguna"


class PeriodoInhabilitadoUpdate(BaseModel):
    """Partial modification of an unavailable period."""

    tipo_bloqueo_id: uuid.UUID | None = None
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str | None = None
    recurrencia: str | None = None


class PeriodoInhabilitadoList(Paginacion):
    items: list[PeriodoInhabilitadoRead]


class BloqueoAgendaRead(BaseModel):
    """An explicit agenda block (level 3 ``bloqueo_agenda``)."""

    id: uuid.UUID
    tipo_bloqueo_id: uuid.UUID
    tipo_bloqueo_nombre: str
    espacio_id: uuid.UUID | None
    espacio_nombre: str | None
    grupo_espacio_id: uuid.UUID | None
    grupo_espacio_nombre: str | None
    usuario_id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None
    hora_fin: time | None
    motivo: str
    estado: str
    solapamientos: list[Solapamiento] = []


class BloqueoAgendaCreate(BaseModel):
    """Payload for a new block (UCE-REC-08 pasos 3-5, UCE-REC-30 paso 7).

    ``espacio_id`` and ``grupo_espacio_id`` are both optional and mutually
    exclusive: a block is global, on one space, or on one group.
    """

    tipo_bloqueo_id: uuid.UUID
    espacio_id: uuid.UUID | None = None
    grupo_espacio_id: uuid.UUID | None = None
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str


class BloqueoAgendaUpdate(BaseModel):
    """Partial modification of a block."""

    tipo_bloqueo_id: uuid.UUID | None = None
    espacio_id: uuid.UUID | None = None
    grupo_espacio_id: uuid.UUID | None = None
    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str | None = None


class BloqueoAgendaList(Paginacion):
    items: list[BloqueoAgendaRead]


class FranjaDisponible(BaseModel):
    """One bookable slot of the shared availability formula (A15)."""

    fecha_hora: datetime
    hora_inicio: time
    hora_fin: time
    banda: str
    capacidad: int
    reservados: int
    disponible: bool
    motivo: str | None


class DisponibilidadDiaRead(BaseModel):
    """The availability of one day, as the three booking screens consume it."""

    fecha: date
    dia_semana: str
    habilitado: bool
    franjas: list[FranjaDisponible]
    motivo: str | None


class ProfesionalRead(BaseModel):
    """A professional (level 3 ``profesional``), resolved for the selector."""

    id: uuid.UUID
    usuario_id: uuid.UUID
    usuario_nombre: str
    usuario_apellido: str
    matricula: str
    especialidad: str | None
    estado: str


class ProfesionalList(Paginacion):
    items: list[ProfesionalRead]


class DisponibilidadProfesionalRead(BaseModel):
    """A professional's weekly availability (level 3)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    profesional_id: uuid.UUID
    dia_semana: str
    horario_inicio_manana: time | None
    horario_fin_manana: time | None
    horario_inicio_tarde: time | None
    horario_fin_tarde: time | None
    max_turnos_por_franja: int
    estado: str


class DisponibilidadProfesionalCreate(BaseModel):
    """Payload for a new weekly availability row (UCE-REC-30 paso 8)."""

    profesional_id: uuid.UUID
    dia_semana: str
    horario_inicio_manana: time | None = None
    horario_fin_manana: time | None = None
    horario_inicio_tarde: time | None = None
    horario_fin_tarde: time | None = None
    max_turnos_por_franja: int = 1


class DisponibilidadProfesionalUpdate(BaseModel):
    """Partial modification of a weekly availability row."""

    dia_semana: str | None = None
    horario_inicio_manana: time | None = None
    horario_fin_manana: time | None = None
    horario_inicio_tarde: time | None = None
    horario_fin_tarde: time | None = None
    max_turnos_por_franja: int | None = None


class DisponibilidadProfesionalList(Paginacion):
    items: list[DisponibilidadProfesionalRead]


class AusenciaProfesionalRead(BaseModel):
    """A recorded absence (level 3 ``ausencia_profesional``).

    ``reprogramacion_aplicada`` is exposed read-only: no screen writes it
    (assumption A19, residual gap G12).
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    profesional_id: uuid.UUID
    usuario_id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None
    hora_fin: time | None
    motivo: str
    reprogramacion_aplicada: bool
    estado: str


class AusenciaProfesionalCreate(BaseModel):
    """Payload for a new absence (UCE-REC-30 paso 8)."""

    profesional_id: uuid.UUID
    fecha_inicio: date
    fecha_fin: date
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str


class AusenciaProfesionalUpdate(BaseModel):
    """Partial modification of an absence."""

    fecha_inicio: date | None = None
    fecha_fin: date | None = None
    hora_inicio: time | None = None
    hora_fin: time | None = None
    motivo: str | None = None


class AusenciaProfesionalList(Paginacion):
    items: list[AusenciaProfesionalRead]
