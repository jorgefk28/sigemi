"""WhatsApp delivery retry task (RF-07; feature 08 S5).

``enviar_notificacion`` re-attempts a failed delivery with exponential
backoff (60 s doubling, at most 5 retries). The task arguments identify
the analysis and the OTP row whose delivery was requested: the plaintext
code never travels through the broker — the database stores its SHA-256
(A2) and the task renews the token at execution time.

At execution the row must still be the vigente token of the analysis.
When a rotation (manual resend or the beat cycle) replaced the code, the
newer delivery owns it: this attempt sends nothing and records the
exhaustion, so the patient never receives a dead code. When the row is
still current the task renews the code — the only way to obtain a
deliverable plaintext under A2 — and sends that one.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.access import Profesional
from app.models.clinical import AnalisisMicologico, Otp
from app.models.enums import AccionAuditoria
from app.services.audit import registrar_auditoria
from app.services.notificaciones import enviar_whatsapp
from app.services.otp import emitir_otp, otp_vigente
from app.worker import celery_app

logger = logging.getLogger(__name__)

#: Seconds before the first retry; doubles on every attempt (60, 120, 240...).
ESPERA_INICIAL = 60

MODULO = "analisis"


def _registrar_fallo_de_entrega(
    db: Session, analisis: AnalisisMicologico, fila: Otp, motivo: str
) -> None:
    """Persist one delivery failure as an immutable audit row (C2, A18).

    Level 3 keeps ``auditoria.usuario_id`` NOT NULL and a Celery task has
    no user: following A18, the row references the validating biochemist,
    the owner of the emission chain. The action catalog has no
    «fallo de entrega»; ``consultar`` never claims a delivery that did
    not happen. The caller owns the transaction.
    """
    validador = (
        db.get(Profesional, analisis.profesional_validador_id)
        if analisis.profesional_validador_id
        else None
    )
    if validador is None:
        # Nothing to reference: level 3 forbids a row without an actor.
        logger.error(
            "Fallo de entrega del análisis %s sin validador para auditar: %s",
            analisis.id,
            motivo,
        )
        return
    registrar_auditoria(
        db,
        usuario_id=validador.usuario_id,
        modulo=MODULO,
        accion=AccionAuditoria.CONSULTAR,
        entidad_afectada="Otp",
        entidad_id=fila.id,
        cambios=[("notificacion", None, motivo)],
    )


@celery_app.task(
    bind=True, name="app.tasks.notificaciones.enviar_notificacion", max_retries=5
)
def enviar_notificacion(
    self, analisis_id: str, otp_id: str, db: Session | None = None
) -> None:
    """Retry the WhatsApp delivery of one analysis' current code (S5).

    ``db`` is injected by the tests; a worker run opens its own session
    and commits it (the same seam ``app.tasks.otp`` uses).
    """
    propia = db is None
    session = db if db is not None else SessionLocal()
    try:
        analisis = session.get(AnalisisMicologico, uuid.UUID(analisis_id))
        if analisis is None:
            logger.warning(
                "La notificación del análisis %s no se envió: no existe",
                analisis_id,
            )
            return
        vigente = otp_vigente(session, analisis.id)
        if vigente is None or str(vigente.id) != otp_id:
            # The token this delivery was enqueued for was truncated,
            # rotated or used: a newer delivery owns the current code and
            # this attempt must not hand the patient a dead code.
            logger.error(
                "El reintento de notificación del análisis %s no entregó el "
                "token %s: fue reemplazado o dejó de ser el vigente",
                analisis_id,
                otp_id,
            )
            fila = session.get(Otp, uuid.UUID(otp_id))
            if fila is not None:
                _registrar_fallo_de_entrega(
                    session,
                    analisis,
                    fila,
                    "reemplazado antes de la entrega: el reintento no envió "
                    "el código, que ya no era el vigente",
                )
                if propia:
                    session.commit()
            return
        # A2 stores only the SHA-256 of the code, so the plaintext is
        # unrecoverable: the delivery renews the token (truncating the
        # never-delivered one) and sends the renewed code.
        fila, codigo = emitir_otp(session, analisis.id)
        try:
            enviar_whatsapp(session, analisis, codigo, fila.fecha_expiracion)
        except Exception as exc:  # noqa: BLE001  (any delivery failure retries)
            # The renewal is discarded: the enqueued token stays vigente
            # and the next attempt renews again.
            session.rollback()
            if self.request.retries >= self.max_retries:
                logger.error(
                    "Se agotaron los reintentos de notificación del análisis "
                    "%s; el token %s sigue vigente sin entregarse",
                    analisis_id,
                    otp_id,
                )
                _registrar_fallo_de_entrega(
                    session,
                    analisis,
                    vigente,
                    "agotados los reintentos: el token sigue vigente sin "
                    "entregarse al paciente",
                )
                if propia:
                    session.commit()
                return
            espera = ESPERA_INICIAL * (2**self.request.retries)
            raise self.retry(exc=exc, countdown=espera) from exc
        if propia:
            session.commit()
    finally:
        if propia:
            session.close()
