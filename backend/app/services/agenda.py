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

import uuid
from datetime import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agenda import (
    ConfiguracionAgenda,
    EspacioAtencion,
    GrupoEspacio,
    TipoBloqueo,
)
from app.models.enums import DiaSemana, TipoEspacio
from app.schemas.agenda import (
    ConfiguracionAgendaCreate,
    ConfiguracionAgendaRead,
    EspacioAtencionRead,
)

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


# ---------------------------------------------------------------------------
# Espacios, grupos y tipos de bloqueo (UCE-REC-30 pasos 4-5)
# ---------------------------------------------------------------------------


def normalizar_nombre(valor: str, etiqueta: str) -> str:
    """Trim *valor* and reject a blank result."""
    normalizado = valor.strip()
    if not normalizado:
        raise ReglaDeAgenda(f"{etiqueta} no puede estar vacío", "nombre")
    return normalizado


def normalizar_descripcion(valor: str | None) -> str | None:
    """Trim an optional text; a blank input is treated as absent."""
    if valor is None:
        return None
    normalizado = valor.strip()
    return normalizado or None


def validar_tipo_espacio(valor: str) -> str:
    """The space type is the closed ``TipoEspacio`` catalog (level 3)."""
    permitidos = {tipo.value for tipo in TipoEspacio}
    if valor not in permitidos:
        raise ReglaDeAgenda(
            "El tipo de espacio debe ser consultorio o box de toma de muestra",
            "tipo_espacio",
        )
    return valor


def validar_capacidad(valor: int) -> int:
    """A space admits at least one simultaneous appointment."""
    if valor < 1:
        raise ReglaDeAgenda(
            "La capacidad paralela debe ser al menos uno", "capacidad_paralela"
        )
    return valor


def resolver_grupo(db: Session, grupo_id: uuid.UUID | None) -> GrupoEspacio | None:
    """Load the group a space belongs to, rejecting an unknown id."""
    if grupo_id is None:
        return None
    grupo = db.get(GrupoEspacio, grupo_id)
    if grupo is None:
        raise ReglaDeAgenda("No se encontró el grupo de espacios", "grupo_espacio_id")
    return grupo


def grupo_en_uso(db: Session, nombre: str, excluir: uuid.UUID | None = None) -> bool:
    """Whether a group with that name already exists (case-insensitive)."""
    statement = select(GrupoEspacio.id).where(GrupoEspacio.nombre.ilike(nombre))
    if excluir is not None:
        statement = statement.where(GrupoEspacio.id != excluir)
    return db.scalar(statement) is not None


def tipo_bloqueo_en_uso(
    db: Session, nombre: str, excluir: uuid.UUID | None = None
) -> bool:
    """Whether a block type with that name already exists (case-insensitive)."""
    statement = select(TipoBloqueo.id).where(TipoBloqueo.nombre.ilike(nombre))
    if excluir is not None:
        statement = statement.where(TipoBloqueo.id != excluir)
    return db.scalar(statement) is not None


def serializar_espacio(db: Session, espacio: EspacioAtencion) -> EspacioAtencionRead:
    """Build the API representation of one space with its group resolved."""
    grupo = (
        db.get(GrupoEspacio, espacio.grupo_espacio_id)
        if espacio.grupo_espacio_id is not None
        else None
    )
    return EspacioAtencionRead(
        id=espacio.id,
        nombre=espacio.nombre,
        tipo_espacio=espacio.tipo_espacio,
        capacidad_paralela=espacio.capacidad_paralela,
        grupo_espacio_id=espacio.grupo_espacio_id,
        grupo_espacio_nombre=grupo.nombre if grupo is not None else None,
        descripcion=espacio.descripcion,
        estado=espacio.estado,
    )


def serializar_espacios(
    db: Session, espacios: list[EspacioAtencion]
) -> list[EspacioAtencionRead]:
    """Build the API representation of several spaces."""
    return [serializar_espacio(db, espacio) for espacio in espacios]
