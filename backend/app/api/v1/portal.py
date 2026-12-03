"""Public results portal (UCE-DIAG-05, RF-08, RNF-03; feature 08 S4).

Anonymous endpoints, mounted without any authentication dependency: the
patient has no account and no credentials (ACT-04), and the flow is the
double validation DNI + OTP fixed by the owner instruction of 2026-11-30.
No route here ever answers ``401`` or emits ``WWW-Authenticate``: the
errors are the Spanish ``{"detail": ...}`` bodies of the S4 table, built
with ``JSONResponse`` directly.

The temporary download session is a JWT signed with ``SECRET_KEY`` with
claims ``{"sub": analisis_id, "typ": "portal", "exp": now +
settings.portal_sesion_minutos}``; it authorizes only the download of
that one analysis (A5). The failed-attempt lockout is the Redis counter
of ``app.services.portal_bloqueo`` (A6), counted only when the DNI
matches an analysis with an emitted OTP.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.security import (
    InvalidTokenError,
    create_portal_token,
    decode_portal_token,
)
from app.db.base import utcnow
from app.db.session import get_db
from app.models.clinical import (
    AnalisisMicologico,
    FichaClinica,
    InformeResultados,
    Otp,
    Paciente,
)
from app.schemas.portal import PortalAccesoRequest, PortalInformeResumen, PortalSesion
from app.services import portal_bloqueo
from app.services.analisis import informe_descargado, serializar_uno
from app.services.informes import ErrorDeInforme, leer_informe
from app.services.otp import LARGO_CODIGO, hash_codigo, marcar_usado
from app.services.pacientes import ReglaDePaciente, normalizar_dni

router = APIRouter(prefix="/portal", tags=["portal"])

ARCHIVO_PDF = "informe-resultados.pdf"


def _rechazo(detail: str, campo: str) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"detail": detail, "campo": campo},
    )


def _no_coincide() -> JSONResponse:
    """The generic error: it never reveals which field failed (S4)."""
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "Los datos ingresados no son correctos."},
    )


def _ya_utilizado() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={"detail": "El código ya fue utilizado."},
    )


def _expirado() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_410_GONE,
        content={
            "detail": "El código ha expirado. El laboratorio le enviará uno nuevo."
        },
    )


def _bloqueado() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_423_LOCKED,
        content={
            "detail": "Demasiados intentos fallidos. Intente nuevamente en unos minutos."
        },
    )


def _sesion_invalida() -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={
            "detail": "La sesión de descarga no es válida o expiró. Ingrese nuevamente."
        },
    )


def _analisis_con_otp(db: Session, dni: str) -> list[AnalisisMicologico]:
    """The analyses of the patient with that DNI that have an emitted OTP."""
    tiene_otp = exists(Otp.id).where(Otp.analisis_id == AnalisisMicologico.id)
    return list(
        db.scalars(
            select(AnalisisMicologico)
            .join(FichaClinica, FichaClinica.id == AnalisisMicologico.ficha_clinica_id)
            .join(Paciente, Paciente.id == FichaClinica.paciente_id)
            .where(Paciente.dni == dni, tiene_otp)
            .order_by(AnalisisMicologico.fecha_creacion.desc())
        )
    )


def _buscar_codigo(
    db: Session, candidatos: list[AnalisisMicologico], codigo: str
) -> tuple[AnalisisMicologico | None, Otp | None]:
    """The candidate whose OTP matches the entered code, with its row."""
    huella = hash_codigo(codigo)
    for analisis in candidatos:
        fila = db.scalar(
            select(Otp)
            .where(Otp.analisis_id == analisis.id, Otp.codigo == huella)
            .order_by(Otp.fecha_generacion.desc())
            .limit(1)
        )
        if fila is not None:
            return analisis, fila
    return None, None


@router.post("/validar", response_model=PortalSesion)
def validar_acceso(
    datos: PortalAccesoRequest, db: Session = Depends(get_db)
) -> PortalSesion | JSONResponse:
    """Double validation DNI + OTP and the temporary download session (S4)."""
    try:
        dni = normalizar_dni(datos.dni)
    except ReglaDePaciente as regla:
        return _rechazo(regla.detail, regla.campo)

    codigo = (datos.codigo or "").strip().upper()
    if len(codigo) != LARGO_CODIGO:
        return _rechazo("El código debe tener 8 caracteres", "codigo")

    candidatos = _analisis_con_otp(db, dni)
    if not candidatos:
        # The DNI matches no analysis with an emitted OTP: the generic
        # error reveals nothing, and nothing is counted (S4).
        return _no_coincide()

    objetivo, fila = _buscar_codigo(db, candidatos, codigo)
    referencia = objetivo if objetivo is not None else candidatos[0]

    if portal_bloqueo.esta_bloqueado(referencia.id):
        return _bloqueado()

    if objetivo is None:
        # A right DNI with a wrong code counts as a failed attempt.
        portal_bloqueo.registrar_intento_fallido(referencia.id)
        return _no_coincide()

    if fila.usado:
        return _ya_utilizado()
    if utcnow() >= fila.fecha_expiracion:
        return _expirado()

    portal_bloqueo.limpiar_intentos(objetivo.id)

    resumen = serializar_uno(db, objetivo)
    return PortalSesion(
        token=create_portal_token(objetivo.id),
        informe=PortalInformeResumen(
            paciente=f"{resumen['paciente_nombre']} {resumen['paciente_apellido']}",
            tipo_analisis=str(resumen["tipo_analisis_nombre"]),
            fecha_validacion=resumen["fecha_validacion"],
            descargado=informe_descargado(db, objetivo.id),
        ),
    )


@router.get("/informe/{token}", response_model=None)
def descargar_informe(
    token: str, db: Session = Depends(get_db)
) -> Response | JSONResponse:
    """Stream the stored PDF of the session's analysis (UCE-DIAG-05 pasos 7-9).

    The file hash is re-verified before delivery: a mismatch answers
    ``500`` and the code is left untouched. A successful delivery
    consumes the OTP (``usado`` + ``fecha_uso``), which stops the
    automatic rotation and the manual resend.
    """
    try:
        analisis_id = decode_portal_token(token)
    except InvalidTokenError:
        return _sesion_invalida()

    analisis = db.get(AnalisisMicologico, analisis_id)
    if analisis is None:
        return _sesion_invalida()
    informe = db.scalar(
        select(InformeResultados)
        .where(InformeResultados.analisis_id == analisis.id)
        .order_by(InformeResultados.fecha_generacion.desc())
        .limit(1)
    )
    if informe is None:
        return _sesion_invalida()

    try:
        contenido = leer_informe(informe)
    except ErrorDeInforme as exc:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": str(exc)},
        )

    marcar_usado(db, analisis.id)
    db.commit()

    return Response(
        content=contenido,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{ARCHIVO_PDF}"'},
    )
