"""WhatsApp delivery of the one-time code (RF-07; feature 08 S5).

With Cloud API credentials the message is posted to
``{whatsapp_api_url}/{whatsapp_phone_number_id}/messages`` through
``urllib.request`` (10 s timeout). Without credentials the provider runs
in **dev mode**: the full message is appended to the pinned outbox
``backend/storage/outbox/whatsapp.jsonl`` and logged, so the whole flow
stays verifiable without credentials. The plaintext code exists only
inside the process that emits it — it reaches the message text and
never the retry arguments, which carry the OTP row; the database
stores its SHA-256 (A2).
"""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR, settings
from app.db.base import utcnow
from app.models.clinical import AnalisisMicologico, FichaClinica, Paciente
from app.services.analisis import serializar_uno
from app.services.otp import ultimo_otp

logger = logging.getLogger(__name__)


def construir_mensaje(
    nombre: str,
    tipo_analisis: str,
    portal_url: str,
    codigo: str,
    fecha_expiracion: datetime,
) -> str:
    """The fixed template of RF-07 (A8): link, instructions and code."""
    return (
        f"Hola {nombre}. Sus resultados del análisis {tipo_analisis} ya están "
        f"disponibles. Ingrese a {portal_url} con su DNI y este código de "
        f"acceso: {codigo}. El código vence el {fecha_expiracion:%d/%m/%Y}."
    )


def ruta_outbox() -> Path:
    """The pinned dev-mode outbox file (S5)."""
    return BACKEND_DIR / "storage" / "outbox" / "whatsapp.jsonl"


def enviar_whatsapp(
    db: Session,
    analisis: AnalisisMicologico,
    codigo: str,
    fecha_expiracion: datetime | None = None,
) -> None:
    """Deliver the code of an analysis to its patient (sync attempt).

    Raises on any delivery failure: the caller records the failure and
    enqueues the Celery retry (UCE-DIAG-04 excepción paso 9). The
    plaintext code never reaches a log line here as an argument of the
    failure; only the dev-mode message itself carries it, by design.
    """
    if fecha_expiracion is None:
        ultimo = ultimo_otp(db, analisis.id)
        fecha_expiracion = (
            ultimo.fecha_expiracion
            if ultimo is not None
            else utcnow() + timedelta(days=settings.otp_ttl_days)
        )

    datos = serializar_uno(db, analisis)
    destino = _telefono_del_paciente(db, analisis)
    mensaje = construir_mensaje(
        str(datos["paciente_nombre"]),
        str(datos["tipo_analisis_nombre"]),
        settings.portal_url,
        codigo,
        fecha_expiracion,
    )

    if settings.whatsapp_phone_number_id and settings.whatsapp_access_token:
        _enviar_cloud_api(destino, mensaje)
    else:
        _persistir_outbox(destino, mensaje)


def _telefono_del_paciente(db: Session, analisis: AnalisisMicologico) -> str:
    ficha = db.get(FichaClinica, analisis.ficha_clinica_id)
    paciente = db.get(Paciente, ficha.paciente_id)
    return paciente.telefono


def _enviar_cloud_api(destino: str, mensaje: str) -> None:
    """POST the message to the WhatsApp Cloud API (10 s timeout)."""
    url = f"{settings.whatsapp_api_url}/{settings.whatsapp_phone_number_id}/messages"
    cuerpo = json.dumps(
        {
            "messaging_product": "whatsapp",
            "to": destino,
            "type": "text",
            "text": {"body": mensaje},
        }
    ).encode("utf-8")
    peticion = urllib.request.Request(
        url,
        data=cuerpo,
        headers={
            "Authorization": f"Bearer {settings.whatsapp_access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(peticion, timeout=10) as respuesta:
        if respuesta.status not in (200, 201):
            raise OSError(f"WhatsApp respondió {respuesta.status}")


def _persistir_outbox(destino: str, mensaje: str) -> None:
    """Dev mode: append the full message to the outbox and log it (S5)."""
    ruta = ruta_outbox()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    registro = json.dumps(
        {"fecha": utcnow().isoformat(), "destino": destino, "mensaje": mensaje},
        ensure_ascii=False,
    )
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write(registro + "\n")
    logger.info("WhatsApp (modo dev) → %s: %s", destino, mensaje)
