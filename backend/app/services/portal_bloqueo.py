"""Temporary portal lockout (UCE-DIAG-05 exception; feature 08 S4/A6).

Redis counters per analysis: ``portal:intentos:{analisis_id}`` counts the
failed attempts and, after ``settings.portal_max_intentos``, the analysis
is blocked for ``settings.portal_bloqueo_minutos`` through
``portal:bloqueo:{analisis_id}``. When Redis does not answer the failure
is logged as a warning and the portal keeps working (degradation, not a
fall): nothing here may raise.
"""

from __future__ import annotations

import logging
import uuid

import redis

from app.core.config import settings

logger = logging.getLogger(__name__)


def _cliente() -> redis.Redis:
    """The Redis client the lockout reads and writes through."""
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


def _clave_contador(analisis_id: uuid.UUID) -> str:
    return f"portal:intentos:{analisis_id}"


def _clave_bloqueo(analisis_id: uuid.UUID) -> str:
    return f"portal:bloqueo:{analisis_id}"


def esta_bloqueado(analisis_id: uuid.UUID) -> bool:
    """Whether the analysis is inside its temporary lockout window."""
    try:
        cliente = _cliente()
        return bool(cliente.exists(_clave_bloqueo(analisis_id)))
    except redis.RedisError as exc:
        logger.warning("Redis no responde; el portal continúa sin bloqueo: %s", exc)
        return False


def registrar_intento_fallido(analisis_id: uuid.UUID) -> None:
    """Count a failed attempt and arm the block at the configured threshold."""
    try:
        cliente = _cliente()
        clave = _clave_contador(analisis_id)
        total = int(cliente.incr(clave))
        cliente.expire(clave, settings.portal_bloqueo_minutos * 60)
        if total >= settings.portal_max_intentos:
            cliente.set(
                _clave_bloqueo(analisis_id),
                "1",
                ex=settings.portal_bloqueo_minutos * 60,
            )
            cliente.delete(clave)
    except redis.RedisError as exc:
        logger.warning("Redis no responde; el intento fallido no se cuenta: %s", exc)


def limpiar_intentos(analisis_id: uuid.UUID) -> None:
    """Reset the counter of an analysis after a successful validation."""
    try:
        cliente = _cliente()
        cliente.delete(_clave_contador(analisis_id), _clave_bloqueo(analisis_id))
    except redis.RedisError as exc:
        logger.warning("Redis no responde; el contador no se limpia: %s", exc)
