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
from datetime import datetime, time

from pydantic import BaseModel, ConfigDict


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
