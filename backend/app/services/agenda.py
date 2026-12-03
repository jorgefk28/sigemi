"""Agenda administration rules (UCE-REC-07, UCE-REC-30).

Pure validation and normalization live outside the HTTP layer so the agenda
endpoints stay thin, mirroring ``app.services.pacientes``. The rejection
carrier is ``ReglaDeAgenda``: a Spanish, user-facing ``detail`` plus the
``campo`` the message belongs to (AGENTS.md, response contract).

Interpretation recorded in the feature log (L10):

- ``franja`` in ``max_turnos_por_franja`` is the bookable time slot of the
  grid (a horario block), not the whole morning/afternoon band: REC-U02
  selects "fecha y franja", so the cap is the parallel capacity of each slot.
- ``dias_habiles`` letters are normalized (uppercased, deduplicated, sorted
  in the ``DiaSemana`` canonical order); letters outside that catalog reject.
"""

from __future__ import annotations

from datetime import time

from app.models.agenda import ConfiguracionAgenda
from app.models.enums import DiaSemana
from app.schemas.agenda import ConfiguracionAgendaCreate, ConfiguracionAgendaRead

#: Canonical order used to normalize ``dias_habiles``.
ORDEN_DIAS = tuple(dia.value for dia in DiaSemana)


class ReglaDeAgenda(Exception):
    """A rejected agenda operation with a Spanish, user-facing message."""

    def __init__(self, detail: str, campo: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.campo = campo


def normalizar_dias_habiles(valor: list[str]) -> list[str]:
    """Normalize weekday letters; reject anything outside ``DiaSemana``.

    A blank result (empty list) rejects too: a lab with no habilitated day
    would make the whole agenda unusable.
    """
    letras = [letra.strip().upper() for letra in valor]
    invalidas = [letra for letra in letras if letra not in ORDEN_DIAS]
    if invalidas:
        raise ReglaDeAgenda(
            "Los días hábiles deben ser letras de L a D", "dias_habiles"
        )
    unicos = sorted(set(letras), key=ORDEN_DIAS.index)
    if not unicos:
        raise ReglaDeAgenda("Debe seleccionar al menos un día hábil", "dias_habiles")
    return unicos


def _validar_franja(
    inicio: time | None,
    fin: time | None,
    *,
    etiqueta: str,
    campo_inicio: str,
    campo_fin: str,
) -> None:
    """A band must come complete and with ``fin`` strictly after ``inicio``."""
    if inicio is None and fin is None:
        return
    if inicio is None:
        raise ReglaDeAgenda(
            f"El horario de inicio de la {etiqueta} falta", campo_inicio
        )
    if fin is None:
        raise ReglaDeAgenda(f"El horario de fin de la {etiqueta} falta", campo_fin)
    if fin <= inicio:
        raise ReglaDeAgenda(
            f"El horario de fin de la {etiqueta} debe ser posterior al de inicio",
            campo_fin,
        )


def validar_configuracion(datos: ConfiguracionAgendaCreate) -> list[str]:
    """Validate the general configuration (UCE-REC-07 excepción paso 7,
    UCE-REC-30 excepción paso 3) and return the normalized ``dias_habiles``.
    """
    dias = normalizar_dias_habiles(datos.dias_habiles)

    _validar_franja(
        datos.horario_inicio_manana,
        datos.horario_fin_manana,
        etiqueta="franja de la mañana",
        campo_inicio="horario_inicio_manana",
        campo_fin="horario_fin_manana",
    )
    _validar_franja(
        datos.horario_inicio_tarde,
        datos.horario_fin_tarde,
        etiqueta="franja de la tarde",
        campo_inicio="horario_inicio_tarde",
        campo_fin="horario_fin_tarde",
    )

    if (
        datos.horario_inicio_tarde is not None
        and datos.horario_inicio_tarde < datos.horario_fin_manana
    ):
        raise ReglaDeAgenda(
            "El horario de tarde no puede solaparse con el de la mañana",
            "horario_inicio_tarde",
        )

    if datos.duracion_turno <= 0:
        raise ReglaDeAgenda(
            "La duración del turno debe ser mayor a cero", "duracion_turno"
        )
    if datos.intervalo_entre_turnos < 0:
        raise ReglaDeAgenda(
            "El intervalo entre turnos no puede ser negativo",
            "intervalo_entre_turnos",
        )
    if datos.max_turnos_por_franja < 1:
        raise ReglaDeAgenda(
            "El máximo de turnos por franja debe ser al menos uno",
            "max_turnos_por_franja",
        )

    return dias


def serializar_configuracion(fila: ConfiguracionAgenda) -> ConfiguracionAgendaRead:
    """Build the API representation of the singleton configuration."""
    return ConfiguracionAgendaRead.model_validate(fila)
