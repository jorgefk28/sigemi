"""Public portal schemas (UCE-DIAG-05, RF-08; feature 08 S4).

The patient has no account and no credentials (ACT-04): these shapes
carry only what the anonymous flow needs. No bounds live on ``dni`` or
``codigo`` — a schema bound would pre-empt the ``400`` + ``campo``
contract with the automatic ``422`` (AGENTS.md, "Response contract").
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class PortalAccesoRequest(BaseModel):
    """DNI + OTP double identity validation (owner instruction, S4)."""

    dni: str
    codigo: str


class PortalInformeResumen(BaseModel):
    """What the download view shows before the patient presses «Descargar»."""

    paciente: str
    tipo_analisis: str
    fecha_validacion: datetime | None
    descargado: bool


class PortalSesion(BaseModel):
    """Temporary download session issued by ``POST /portal/validar``."""

    token: str
    informe: PortalInformeResumen
