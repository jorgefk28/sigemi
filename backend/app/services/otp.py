"""OTP emission, validity and invalidation (RF-07, RNF-02; feature 08 S2).

The one-time code is generated with ``secrets.choice`` over an
unambiguous 32-symbol alphabet and stored **only** as its SHA-256 hex
digest (A2): it is a credential and follows the ``contrasena_hash``
philosophy. Invalidating a vigente token truncates its
``fecha_expiracion`` to ``now``; ``usado`` and ``fecha_uso`` are reserved
for the real download (A3), so «descargado» stays detectable (A4).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import utcnow
from app.models.clinical import AnalisisMicologico, InformeResultados, Otp
from app.models.enums import AnalisisEstado

#: RF-07: cryptographic alphabet without ambiguous glyphs (0/O, 1/I/L removed).
ALFABETO_OTP = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LARGO_CODIGO = 8


def generar_codigo() -> str:
    """A new one-time code, drawn with the CSPRNG (RF-07)."""
    return "".join(secrets.choice(ALFABETO_OTP) for _ in range(LARGO_CODIGO))


def hash_codigo(codigo: str) -> str:
    """The stored form of a code: its SHA-256 hex digest (A2)."""
    return hashlib.sha256(codigo.encode("utf-8")).hexdigest()


def emitir_otp(
    db: Session, analisis_id: uuid.UUID, ahora: datetime | None = None
) -> tuple[Otp, str]:
    """Emit a new OTP, truncating any vigente one of the same analysis.

    Returns the flushed row and the plaintext code. The plaintext never
    reaches the database: the row stores ``hash_codigo(codigo)`` (A2) and
    the caller forwards the code only to the notification.
    """
    momento = ahora if ahora is not None else utcnow()
    for vigente in db.scalars(
        select(Otp).where(
            Otp.analisis_id == analisis_id,
            Otp.usado.is_(False),
            Otp.fecha_expiracion > momento,
        )
    ):
        # A3: invalidating truncates the vigente token to now.
        vigente.fecha_expiracion = momento

    codigo = generar_codigo()
    fila = Otp(
        analisis_id=analisis_id,
        codigo=hash_codigo(codigo),
        fecha_generacion=momento,
        fecha_expiracion=momento + timedelta(days=settings.otp_ttl_days),
        usado=False,
    )
    db.add(fila)
    db.flush()
    return fila, codigo


def otp_vigente(
    db: Session, analisis_id: uuid.UUID, ahora: datetime | None = None
) -> Otp | None:
    """The current valid token: not used and not expired (UCE-DIAG-05 paso 4)."""
    momento = ahora if ahora is not None else utcnow()
    return db.scalar(
        select(Otp)
        .where(
            Otp.analisis_id == analisis_id,
            Otp.usado.is_(False),
            Otp.fecha_expiracion > momento,
        )
        .order_by(Otp.fecha_generacion.desc())
        .limit(1)
    )


def ultimo_otp(db: Session, analisis_id: uuid.UUID) -> Otp | None:
    """The most recently emitted token of an analysis, whatever its state."""
    return db.scalar(
        select(Otp)
        .where(Otp.analisis_id == analisis_id)
        .order_by(Otp.fecha_generacion.desc())
        .limit(1)
    )


def marcar_usado(
    db: Session, analisis_id: uuid.UUID, ahora: datetime | None = None
) -> Otp | None:
    """Consume the pending OTP of a download (UCE-DIAG-05 paso 9)."""
    momento = ahora if ahora is not None else utcnow()
    fila = db.scalar(
        select(Otp)
        .where(Otp.analisis_id == analisis_id, Otp.fecha_uso.is_(None))
        .order_by(Otp.fecha_generacion.desc())
        .limit(1)
    )
    if fila is None:
        return None
    fila.usado = True
    fila.fecha_uso = momento
    return fila


def analisis_para_rotar(db: Session, ahora: datetime | None = None) -> list[uuid.UUID]:
    """Validated analyses whose undownloaded report has an expired OTP (RF-07).

    A downloaded report stops the cycle and a still-vigente token is not
    rotated: only «validado con informe, sin descarga y con el último OTP
    vencido» renews the code.
    """
    momento = ahora if ahora is not None else utcnow()
    existe_informe = exists(InformeResultados.id).where(
        InformeResultados.analisis_id == AnalisisMicologico.id
    )
    tiene_otp = exists(Otp.id).where(Otp.analisis_id == AnalisisMicologico.id)
    descargado = exists(Otp.id).where(
        Otp.analisis_id == AnalisisMicologico.id, Otp.fecha_uso.is_not(None)
    )

    candidatos: list[uuid.UUID] = []
    for analisis_id in db.scalars(
        select(AnalisisMicologico.id).where(
            AnalisisMicologico.estado == AnalisisEstado.VALIDADO.value,
            existe_informe,
            tiene_otp,
            ~descargado,
        )
    ):
        ultimo = ultimo_otp(db, analisis_id)
        if ultimo is not None and ultimo.fecha_expiracion <= momento:
            candidatos.append(analisis_id)
    return candidatos
