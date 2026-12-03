"""Availability endpoint: the single formula of UCE-REC-30 paso 9 (A15).

REC-U02, REC-U03 and REC-U04 consume ``GET /agenda/disponibilidad``; the
formula itself lives in ``app.services.agenda_disponibilidad``. Read is open
to the two roles that book appointments (precondition of UCE-REC-20/22/24).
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
from app.schemas.agenda import DisponibilidadDiaRead
from app.services.agenda import ReglaDeAgenda
from app.services.agenda_disponibilidad import (
    SinConfiguracionAgenda,
    calcular_disponibilidad,
)

router = APIRouter(prefix="/agenda", tags=["agenda"])

ROLES = ("bioquimico", "administrador")


@router.get("/disponibilidad", response_model=DisponibilidadDiaRead)
def obtener_disponibilidad(
    fecha: date,
    profesional_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*ROLES)),
) -> DisponibilidadDiaRead | JSONResponse:
    """Return the availability of one day (A15: computed only here)."""
    try:
        return calcular_disponibilidad(db, fecha=fecha, profesional_id=profesional_id)
    except SinConfiguracionAgenda:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": "Todavía no hay una configuración de agenda"},
        )
    except ReglaDeAgenda as regla:
        contenido: dict[str, str] = {"detail": regla.detail}
        if regla.campo is not None:
            contenido["campo"] = regla.campo
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)
    except HTTPException:
        raise
