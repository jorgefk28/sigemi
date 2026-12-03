"""Agenda configuration endpoints (UCE-REC-07, UCE-REC-30 paso 3).

``configuracion_agenda`` is a level-3 singleton: the screen loads the
vigente row and updates it. ``GET`` answers ``404`` while none exists (the
first ``PUT`` creates it); ``usuario_modificacion_id`` and
``fecha_modificacion`` are written by the backend. Both saving paths audit
(UCE-REC-07 paso 8, UCE-REC-30 paso 9).

Lane contract notes (registered in the feature log): ``GET`` is proposed by
T4b because REC-U10 paso 2 needs to load the vigente values, and the answer
of the first save is ``200`` because the URL always addresses the same
singleton resource.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.models.agenda import ConfiguracionAgenda
from app.models.enums import AccionAuditoria
from app.schemas.agenda import ConfiguracionAgendaCreate, ConfiguracionAgendaRead
from app.services.agenda import (
    ReglaDeAgenda,
    serializar_configuracion,
    validar_configuracion,
)
from app.services.audit import registrar_auditoria

router = APIRouter(prefix="/configuracion-agenda", tags=["agenda"])

MODULO = "agenda"
ENTIDAD = "configuracion_agenda"


def _rechazo(regla: ReglaDeAgenda) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _vigente(db: Session) -> ConfiguracionAgenda | None:
    """The singleton row, when it exists."""
    return db.scalar(select(ConfiguracionAgenda).limit(1))


def _campos(datos: ConfiguracionAgendaCreate, dias: list[str]) -> dict:
    return {
        "dias_habiles": dias,
        "horario_inicio_manana": datos.horario_inicio_manana,
        "horario_fin_manana": datos.horario_fin_manana,
        "horario_inicio_tarde": datos.horario_inicio_tarde,
        "horario_fin_tarde": datos.horario_fin_tarde,
        "duracion_turno": datos.duracion_turno,
        "intervalo_entre_turnos": datos.intervalo_entre_turnos,
        "max_turnos_por_franja": datos.max_turnos_por_franja,
    }


@router.get("", response_model=ConfiguracionAgendaRead)
def obtener_configuracion(
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles("administrador")),
) -> ConfiguracionAgendaRead:
    """Return the vigente configuration (UCE-REC-30 paso 2)."""
    vigente = _vigente(db)
    if vigente is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Todavía no hay una configuración de agenda",
        )
    return serializar_configuracion(vigente)


@router.put("", response_model=ConfiguracionAgendaRead)
def guardar_configuracion(
    request: Request,
    datos: ConfiguracionAgendaCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles("administrador")),
) -> ConfiguracionAgendaRead | JSONResponse:
    """Validate and persist the configuration (UCE-REC-07 pasos 6-8).

    The singleton is created on the first save and updated afterwards; both
    paths audit the change with the values that moved.
    """
    try:
        dias = validar_configuracion(datos)
    except ReglaDeAgenda as regla:
        return _rechazo(regla)

    campos = _campos(datos, dias)
    vigente = _vigente(db)

    if vigente is None:
        configuracion = ConfiguracionAgenda(
            **campos,
            usuario_modificacion_id=actor.id,
        )
        db.add(configuracion)
        db.flush()
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.CREAR,
            entidad_afectada=ENTIDAD,
            entidad_id=configuracion.id,
            direccion_ip=client_ip(request),
            cambios=[(campo, None, str(valor)) for campo, valor in campos.items()],
        )
        db.commit()
        return serializar_configuracion(configuracion)

    cambios = [
        (campo, str(getattr(vigente, campo)), str(valor))
        for campo, valor in campos.items()
        if getattr(vigente, campo) != valor
    ]
    for campo, valor in campos.items():
        setattr(vigente, campo, valor)
    vigente.usuario_modificacion_id = actor.id

    if cambios:
        registrar_auditoria(
            db,
            usuario_id=actor.id,
            modulo=MODULO,
            accion=AccionAuditoria.MODIFICAR,
            entidad_afectada=ENTIDAD,
            entidad_id=vigente.id,
            direccion_ip=client_ip(request),
            cambios=cambios,
        )
        db.commit()

    return serializar_configuracion(vigente)
