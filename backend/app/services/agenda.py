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
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agenda import (
    BloqueoAgenda,
    ConfiguracionAgenda,
    EspacioAtencion,
    GrupoEspacio,
    PeriodoInhabilitado,
    TipoBloqueo,
    Turno,
)
from app.models.enums import (
    DiaSemana,
    EstadoActivo,
    Recurrencia,
    TipoEspacio,
    TurnoEstado,
)
from app.schemas.agenda import (
    BloqueoAgendaRead,
    ConfiguracionAgendaCreate,
    ConfiguracionAgendaRead,
    EspacioAtencionRead,
    PeriodoInhabilitadoRead,
    Solapamiento,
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


# ---------------------------------------------------------------------------
# Periodos inhabilitados y bloqueos (UCE-REC-08, UCE-REC-27, UCE-REC-30 6-7)
# ---------------------------------------------------------------------------


def validar_rango(
    fecha_inicio: date,
    fecha_fin: date,
    hora_inicio: time | None,
    hora_fin: time | None,
) -> None:
    """A range must not be inverted and its hours must come complete."""
    if fecha_fin < fecha_inicio:
        raise ReglaDeAgenda(
            "La fecha de fin no puede ser anterior a la de inicio", "fecha_fin"
        )
    if (hora_inicio is None) != (hora_fin is None):
        campo = "hora_fin" if hora_fin is None else "hora_inicio"
        raise ReglaDeAgenda(
            "La franja horaria debe tener hora de inicio y de fin", campo
        )
    if hora_inicio is not None and hora_fin is not None and hora_fin <= hora_inicio:
        raise ReglaDeAgenda(
            "La hora de fin debe ser posterior a la de inicio", "hora_fin"
        )


def validar_recurrencia(valor: str) -> str:
    """The recurrence is the closed ``Recurrencia`` catalog."""
    permitidos = {recurrencia.value for recurrencia in Recurrencia}
    if valor not in permitidos:
        raise ReglaDeAgenda(
            "La recurrencia debe ser ninguna, semanal o anual", "recurrencia"
        )
    return valor


def resolver_tipo_bloqueo(db: Session, tipo_id: uuid.UUID) -> TipoBloqueo:
    """Load a block type, rejecting an unknown id (FK precondition)."""
    tipo = db.get(TipoBloqueo, tipo_id)
    if tipo is None:
        raise ReglaDeAgenda("No se encontró el tipo de bloqueo", "tipo_bloqueo_id")
    return tipo


def resolver_espacio(db: Session, espacio_id: uuid.UUID) -> EspacioAtencion:
    """Load a care space, rejecting an unknown id."""
    espacio = db.get(EspacioAtencion, espacio_id)
    if espacio is None:
        raise ReglaDeAgenda("No se encontró el espacio de atención", "espacio_id")
    return espacio


def validar_alcance_bloqueo(
    espacio_id: uuid.UUID | None, grupo_espacio_id: uuid.UUID | None
) -> None:
    """A block is global, on one space, or on one group — never two at once."""
    if espacio_id is not None and grupo_espacio_id is not None:
        raise ReglaDeAgenda(
            "Un bloqueo se aplica a un espacio o a un grupo, no a ambos",
            "grupo_espacio_id",
        )


def rangos_solapan(
    inicio_a: date,
    fin_a: date,
    hora_inicio_a: time | None,
    hora_fin_a: time | None,
    inicio_b: date,
    fin_b: date,
    hora_inicio_b: time | None,
    hora_fin_b: time | None,
) -> bool:
    """Whether two declared ranges overlap in dates and, if both are timed,
    in hours. A full-day range overlaps any timed range of the same day.
    """
    if fin_a < inicio_b or fin_b < inicio_a:
        return False
    if hora_inicio_a is None or hora_inicio_b is None:
        return True
    return hora_inicio_a < hora_fin_b and hora_inicio_b < hora_fin_a


def solapamientos_periodo(
    db: Session,
    *,
    fecha_inicio: date,
    fecha_fin: date,
    hora_inicio: time | None,
    hora_fin: time | None,
    excluir: uuid.UUID | None = None,
) -> list[PeriodoInhabilitado]:
    """Active periods overlapping the range (UCE-REC-30 excepción paso 6)."""
    statement = select(PeriodoInhabilitado).where(
        PeriodoInhabilitado.estado == EstadoActivo.ACTIVO.value
    )
    if excluir is not None:
        statement = statement.where(PeriodoInhabilitado.id != excluir)
    return [
        fila
        for fila in db.scalars(statement).all()
        if rangos_solapan(
            fecha_inicio,
            fecha_fin,
            hora_inicio,
            hora_fin,
            fila.fecha_inicio,
            fila.fecha_fin,
            fila.hora_inicio,
            fila.hora_fin,
        )
    ]


def solapamientos_bloqueo(
    db: Session,
    *,
    espacio_id: uuid.UUID | None,
    grupo_espacio_id: uuid.UUID | None,
    fecha_inicio: date,
    fecha_fin: date,
    hora_inicio: time | None,
    hora_fin: time | None,
    excluir: uuid.UUID | None = None,
) -> list[BloqueoAgenda]:
    """Active blocks on the same space or group overlapping the range."""
    statement = select(BloqueoAgenda).where(
        BloqueoAgenda.estado == EstadoActivo.ACTIVO.value,
        BloqueoAgenda.espacio_id.is_(None)
        if espacio_id is None
        else BloqueoAgenda.espacio_id == espacio_id,
        BloqueoAgenda.grupo_espacio_id.is_(None)
        if grupo_espacio_id is None
        else BloqueoAgenda.grupo_espacio_id == grupo_espacio_id,
    )
    if excluir is not None:
        statement = statement.where(BloqueoAgenda.id != excluir)
    return [
        fila
        for fila in db.scalars(statement).all()
        if rangos_solapan(
            fecha_inicio,
            fecha_fin,
            hora_inicio,
            hora_fin,
            fila.fecha_inicio,
            fila.fecha_fin,
            fila.hora_inicio,
            fila.hora_fin,
        )
    ]


def turnos_activos_en_rango(
    db: Session,
    *,
    fecha_inicio: date,
    fecha_fin: date,
    hora_inicio: time | None,
    hora_fin: time | None,
) -> list[Turno]:
    """``confirmado``/``pendiente`` turnos inside the range (REC-08 paso 6)."""
    desde = datetime.combine(fecha_inicio, time.min, tzinfo=UTC)
    hasta = datetime.combine(fecha_fin + timedelta(days=1), time.min, tzinfo=UTC)
    turnos = list(
        db.scalars(
            select(Turno).where(
                Turno.estado.in_(
                    (TurnoEstado.CONFIRMADO.value, TurnoEstado.PENDIENTE.value)
                ),
                Turno.fecha_hora >= desde,
                Turno.fecha_hora < hasta,
            )
        ).all()
    )
    if hora_inicio is None or hora_fin is None:
        return turnos
    return [
        turno
        for turno in turnos
        if hora_inicio <= turno.fecha_hora.timetz().replace(tzinfo=None) < hora_fin
    ]


def serializar_solapamiento(fila) -> Solapamiento:
    """Project a period or block onto the shared overlap representation."""
    return Solapamiento(
        id=fila.id,
        fecha_inicio=fila.fecha_inicio,
        fecha_fin=fila.fecha_fin,
        hora_inicio=fila.hora_inicio,
        hora_fin=fila.hora_fin,
        motivo=fila.motivo,
    )


def serializar_periodo(
    db: Session, periodo: PeriodoInhabilitado, solapamientos: list | None = None
) -> PeriodoInhabilitadoRead:
    """Build the API representation of one unavailable period."""
    tipo = db.get(TipoBloqueo, periodo.tipo_bloqueo_id)
    return PeriodoInhabilitadoRead(
        id=periodo.id,
        tipo_bloqueo_id=periodo.tipo_bloqueo_id,
        tipo_bloqueo_nombre=tipo.nombre if tipo is not None else "",
        usuario_id=periodo.usuario_id,
        fecha_inicio=periodo.fecha_inicio,
        fecha_fin=periodo.fecha_fin,
        hora_inicio=periodo.hora_inicio,
        hora_fin=periodo.hora_fin,
        motivo=periodo.motivo,
        recurrencia=periodo.recurrencia,
        estado=periodo.estado,
        solapamientos=[serializar_solapamiento(fila) for fila in (solapamientos or [])],
    )


def serializar_bloqueo(
    db: Session, bloqueo: BloqueoAgenda, solapamientos: list | None = None
) -> BloqueoAgendaRead:
    """Build the API representation of one block with its scope resolved."""
    tipo = db.get(TipoBloqueo, bloqueo.tipo_bloqueo_id)
    espacio = (
        db.get(EspacioAtencion, bloqueo.espacio_id)
        if bloqueo.espacio_id is not None
        else None
    )
    grupo = (
        db.get(GrupoEspacio, bloqueo.grupo_espacio_id)
        if bloqueo.grupo_espacio_id is not None
        else None
    )
    return BloqueoAgendaRead(
        id=bloqueo.id,
        tipo_bloqueo_id=bloqueo.tipo_bloqueo_id,
        tipo_bloqueo_nombre=tipo.nombre if tipo is not None else "",
        espacio_id=bloqueo.espacio_id,
        espacio_nombre=espacio.nombre if espacio is not None else None,
        grupo_espacio_id=bloqueo.grupo_espacio_id,
        grupo_espacio_nombre=grupo.nombre if grupo is not None else None,
        usuario_id=bloqueo.usuario_id,
        fecha_inicio=bloqueo.fecha_inicio,
        fecha_fin=bloqueo.fecha_fin,
        hora_inicio=bloqueo.hora_inicio,
        hora_fin=bloqueo.hora_fin,
        motivo=bloqueo.motivo,
        estado=bloqueo.estado,
        solapamientos=[serializar_solapamiento(fila) for fila in (solapamientos or [])],
    )
