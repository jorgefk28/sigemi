"""WhatsApp delivery retry task (RF-07; feature 08 S5).

``enviar_notificacion`` re-attempts a failed delivery with exponential
backoff (60 s doubling, at most 5 retries). The plaintext code travels
only in the task arguments — never in a log line and never in the
database, which stores its SHA-256 (A2).
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.clinical import AnalisisMicologico
from app.services.notificaciones import enviar_whatsapp
from app.worker import celery_app

logger = logging.getLogger(__name__)

#: Seconds before the first retry; doubles on every attempt (60, 120, 240...).
ESPERA_INICIAL = 60


@celery_app.task(
    bind=True, name="app.tasks.notificaciones.enviar_notificacion", max_retries=5
)
def enviar_notificacion(self, analisis_id: str, codigo: str) -> None:
    """Retry the WhatsApp delivery of one analysis' code (S5)."""
    session: Session = SessionLocal()
    try:
        analisis = session.get(AnalisisMicologico, uuid.UUID(analisis_id))
        if analisis is None:
            logger.warning(
                "La notificación del análisis %s no se envió: no existe",
                analisis_id,
            )
            return
        try:
            enviar_whatsapp(session, analisis, codigo)
        except Exception as exc:
            if self.request.retries >= self.max_retries:
                logger.error(
                    "Se agotaron los reintentos de notificación del análisis %s",
                    analisis_id,
                )
                return
            espera = ESPERA_INICIAL * (2**self.request.retries)
            raise self.retry(exc=exc, countdown=espera) from exc
    finally:
        session.close()
