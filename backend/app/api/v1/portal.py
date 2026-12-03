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

Level 1 §2.9.3 (cierre) closes the A12 gap: every portal outcome that
needs an immutable trace now writes one ``auditoria`` row through
``registrar_auditoria`` — the failed attempt (right DNI, wrong code), the
successful session opening (``acceder``, the label level 3 gives a
successful session start) and the report delivery (``consultar``,
level 3's label for reads and exports). The closed action catalog has no
failed-attempt value; ``consultar`` is the least misleading label for a
rejected attempt because it never claims an entry (``acceder``) nor a
block that did not happen (``bloquear``). ``auditoria.usuario_id`` is
NOT NULL while the patient is anonymous (ACT-04), so the rows reference
the validating biochemist — the user the emission chain belongs to —
and ``direccion_ip`` carries the true origin of the event.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip
from app.core.security import (
    InvalidTokenError,
    create_portal_token,
    decode_portal_token,
)
from app.db.base import utcnow
from app.db.session import get_db
from app.models.access import Profesional
from app.models.clinical import (
    AnalisisMicologico,
    FichaClinica,
    InformeResultados,
    Otp,
    Paciente,
)
from app.models.enums import AccionAuditoria
from app.schemas.portal import PortalAccesoRequest, PortalInformeResumen, PortalSesion
from app.services import portal_bloqueo
from app.services.analisis import informe_descargado, serializar_uno
from app.services.audit import registrar_auditoria
from app.services.informes import ErrorDeInforme, leer_informe
from app.services.otp import LARGO_CODIGO, hash_codigo, marcar_usado
from app.services.pacientes import ReglaDePaciente, normalizar_dni

router = APIRouter(prefix="/portal", tags=["portal"])

ARCHIVO_PDF = "informe-resultados.pdf"
MODULO = "portal"
ENTIDAD = "analisis_micologico"
ENTIDAD_INFORME = "InformeResultados"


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


def _auditar_evento_portal(
    db: Session,
    *,
    analisis: AnalisisMicologico,
    accion: AccionAuditoria,
    entidad_afectada: str,
    entidad_id: uuid.UUID,
    direccion_ip: str | None,
) -> None:
    """Append the immutable row of one anonymous portal event (§2.9.3).

    Level 3 keeps ``auditoria.usuario_id`` NOT NULL ("quién ejecutó la
    acción auditada") while the portal actor is anonymous (ACT-04): the
    row references the validating biochemist, the user the emission chain
    belongs to, and ``direccion_ip`` carries the true origin. Every
    portal candidate has a validator (an OTP only exists after
    validation). The caller owns the transaction, exactly as
    ``registrar_auditoria`` does.
    """
    profesional = db.get(Profesional, analisis.profesional_validador_id)
    registrar_auditoria(
        db,
        usuario_id=profesional.usuario_id,
        modulo=MODULO,
        accion=accion,
        entidad_afectada=entidad_afectada,
        entidad_id=entidad_id,
        direccion_ip=direccion_ip,
    )


@router.post("/validar", response_model=PortalSesion)
def validar_acceso(
    request: Request,
    datos: PortalAccesoRequest,
    db: Session = Depends(get_db),
) -> PortalSesion | JSONResponse:
    """Double validation DNI + OTP and the temporary download session (S4).

    Both outcomes that §2.9.3 needs an immutable trace for write one
    ``auditoria`` row: the failed attempt and the successful opening.
    """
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
        _auditar_evento_portal(
            db,
            analisis=referencia,
            accion=AccionAuditoria.CONSULTAR,
            entidad_afectada=ENTIDAD,
            entidad_id=referencia.id,
            direccion_ip=client_ip(request),
        )
        db.commit()
        return _no_coincide()

    if fila.usado:
        return _ya_utilizado()
    if utcnow() >= fila.fecha_expiracion:
        return _expirado()

    portal_bloqueo.limpiar_intentos(objetivo.id)

    # §2.9.3: the successful double validation opens the session and
    # leaves its immutable trace (date, time and IP).
    _auditar_evento_portal(
        db,
        analisis=objetivo,
        accion=AccionAuditoria.ACCEDER,
        entidad_afectada=ENTIDAD,
        entidad_id=objetivo.id,
        direccion_ip=client_ip(request),
    )
    db.commit()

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
    request: Request,
    token: str,
    db: Session = Depends(get_db),
) -> Response | JSONResponse:
    """Stream the stored PDF of the session's analysis (UCE-DIAG-05 pasos 7-9).

    The file hash is re-verified before delivery: a mismatch answers
    ``500`` and the code is left untouched. A successful delivery
    consumes the OTP (``usado`` + ``fecha_uso``), which stops the
    automatic rotation and the manual resend, and writes the immutable
    ``auditoria`` row of §2.9.3 — date, time and IP of the delivery —
    committed atomically with that consumption.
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
    # §2.9.3 critical legal event: the delivered report with date, time
    # and IP, in the same transaction as the OTP consumption.
    _auditar_evento_portal(
        db,
        analisis=analisis,
        accion=AccionAuditoria.CONSULTAR,
        entidad_afectada=ENTIDAD_INFORME,
        entidad_id=informe.id,
        direccion_ip=client_ip(request),
    )
    db.commit()

    return Response(
        content=contenido,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{ARCHIVO_PDF}"'},
    )
