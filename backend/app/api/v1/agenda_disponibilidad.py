"""Availability endpoint: the single formula of UCE-REC-30 paso 9 (A15).

REC-U02, REC-U03 and REC-U04 consume ``GET /agenda/disponibilidad``; the
formula itself lives in ``app.services.agenda_disponibilidad``. Read is open
to the two roles that book appointments (precondition of UCE-REC-20/22/24).

The range is bounded by ``DIAS_MAXIMOS`` so one request cannot ask for years
of blocks; the three screens ask for the visible window of their grid.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.schemas.agenda import DisponibilidadRead
from app.services.agenda import ReglaDeAgenda
from app.services.agenda_disponibilidad import (
    RangoInvertido,
    SinConfiguracionAgenda,
    calcular_disponibilidad,
)

router = APIRouter(prefix="/agenda", tags=["agenda"])

ROLES = ("bioquimico", "administrador")

#: A grid window never spans more than a quarter.
DIAS_MAXIMOS = 92


def _error(detalle: str, campo: str | None = None) -> JSONResponse:
    contenido: dict[str, str] = {"detail": detalle}
    if campo is not None:
        contenido["campo"] = campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


@router.get("/disponibilidad", response_model=DisponibilidadRead)
def obtener_disponibilidad(
    desde: date,
    hasta: date | None = None,
    profesional_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> DisponibilidadRead | JSONResponse:
    """Return the availability of a date range (A15: computed only here)."""
    fin = hasta or desde
    if (fin - desde).days > DIAS_MAXIMOS:
        return _error(
            f"El rango de disponibilidad no puede superar los {DIAS_MAXIMOS} días"
        )

    try:
        return calcular_disponibilidad(
            db, desde=desde, hasta=fin, profesional_id=profesional_id
        )
    except SinConfiguracionAgenda:
        return _error("Todavía no hay una configuración de agenda")
    except RangoInvertido:
        return _error("La fecha de fin no puede ser anterior a la de inicio", "hasta")
    except ReglaDeAgenda as regla:
        return _error(regla.detail, regla.campo)
    except HTTPException:
        raise
