"""Automatic OTP rotation task (RF-07; feature 08 S2, A7).

The Beat schedule committed in ``app/worker.py`` runs
``app.tasks.otp.expire_stale_tokens`` every 6 hours. For each validated
analysis with a stored report, no download yet and an expired latest OTP,
the task emits a new token — truncating the old one — and enqueues the
notification. A downloaded report stops the cycle (RF-07: «hasta la
descarga del informe»).

No audit row is written here: ``auditoria.usuario_id`` is NOT NULL in
level 3 and a scheduled task has no user, the same gap A12 records for
the anonymous download.
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.session import SessionLocal
from app.services.otp import analisis_para_rotar, emitir_otp
from app.tasks.notificaciones import enviar_notificacion
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.otp.expire_stale_tokens")
def expire_stale_tokens(db: Session | None = None) -> int:
    """Rotate the expired, undownloaded OTPs and notify each new code."""
    propia = db is None
    session = db if db is not None else SessionLocal()
    try:
        ahora = utcnow()
        rotados = 0
        for analisis_id in analisis_para_rotar(session, ahora):
            fila, _ = emitir_otp(session, analisis_id, ahora)
            # The retry carries the OTP row, never the plaintext code.
            enviar_notificacion.delay(str(analisis_id), str(fila.id))
            rotados += 1
        if propia:
            session.commit()
        if rotados:
            logger.info("Rotación de OTP: %d análisis renovados", rotados)
        return rotados
    finally:
        if propia:
            session.close()
