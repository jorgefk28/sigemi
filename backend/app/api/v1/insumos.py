"""Insumo endpoints: inventory list/detail (S3), catalog CRUD (S4),
threshold configuration (S6) and the RF-09 alert feed (S10).

Reading is open to the three roles (UCE-LAB-05 precondición); every write is
``administrador``-only (UCE-LAB-06/08 precondiciones). Deactivating an insumo is
a logical ``estado = inactivo`` that keeps its historical movements (UCE-LAB-06
excepción paso 6), and the write flows of S1/S2 enforce the postcondición by
rejecting inactive insumos.

Stock is never a column: the list and the detail derive it as
SUM(lote.cantidad_actual), and ``lote_sugerido`` is the RF-18 FEFO suggestion
computed at read time (D2b: expired lots are not selectable).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, require_roles
from app.db.session import get_db
from app.models.access import Usuario
from app.models.enums import AccionAuditoria, EstadoActivo
from app.models.inventory import Insumo
from app.schemas.insumos import (
    AlertaList,
    InsumoCreate,
    InsumoDetalle,
    InsumoList,
    InsumoRead,
    InsumoUmbralesRead,
    InsumoUmbralesUpdate,
    InsumoUpdate,
)
from app.services.alertas import listar_alertas
from app.services.audit import registrar_auditoria
from app.services.insumos import (
    MODULO_AUDITORIA,
    cambios_de_insumo,
    categoria_existente,
    condiciones_insumos,
    detalle_de_insumo,
    limpiar_descripcion,
    nombre_en_uso,
    normalizar_nombre,
    rechazo_nombre_duplicado,
    ubicacion_existente,
    validar_dias_alerta,
    validar_umbral_minimo,
)
from app.services.usuarios import ReglaDeUsuario, normalizar_texto

router = APIRouter(prefix="/insumos", tags=["inventario"])

ENTIDAD = "insumo"

#: Repository convention recorded in AGENTS.md ("Response contract").
LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100

#: UCE-LAB-05 precondición: the three roles read the inventory.
LECTURA = ("bioquimico", "profesor", "administrador")
#: UCE-LAB-06/08 precondición: only the administrator writes.
ESCRITURA = ("administrador",)


def _rechazo(regla: ReglaDeUsuario) -> JSONResponse:
    """Answer ``400`` with the field-scoped body the SPA expects."""
    contenido: dict[str, str] = {"detail": regla.detail}
    if regla.campo is not None:
        contenido["campo"] = regla.campo
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=contenido)


def _insumo_existente(db: Session, insumo_id: uuid.UUID) -> Insumo:
    insumo = db.get(Insumo, insumo_id)
    if insumo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El insumo no existe",
        )
    return insumo


# --------------------------------------------------------------------------
# S3 — Inventario (UCE-LAB-05)
# --------------------------------------------------------------------------


@router.get("", response_model=InsumoList)
def listar_insumos(
    q: str | None = None,
    categoria_id: uuid.UUID | None = None,
    estado: str | None = None,
    solo_alertas: bool = False,
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> InsumoList | JSONResponse:
    """List the insumos with the paso-3 filters (UCE-LAB-05)."""
    limite = min(limit, LIMITE_MAXIMO)
    try:
        condiciones = condiciones_insumos(
            q=q,
            categoria_id=categoria_id,
            estado=estado,
            solo_alertas=solo_alertas,
        )
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    total = db.scalar(select(func.count()).select_from(Insumo).where(*condiciones)) or 0
    filas = list(
        db.scalars(
            select(Insumo)
            .where(*condiciones)
            .order_by(Insumo.nombre)
            .limit(limite)
            .offset(offset)
        ).all()
    )

    return InsumoList(
        items=[InsumoRead.model_validate(fila) for fila in filas],
        total=total,
        limit=limite,
        offset=offset,
    )


@router.get("/alertas", response_model=AlertaList)
def listar_alertas_de_insumos(
    limit: int = Query(LIMITE_POR_DEFECTO, ge=1),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> AlertaList:
    """The RF-09 feed: insumos at or below their threshold and lots in their
    pre-expiry window (UCE-LAB-17 pasos 3-5).

    Read-only on purpose: the postcondición says «Operación de solo lectura»,
    so no audit row is written. Declared before ``/{insumo_id}`` so the literal
    path wins the match.
    """
    limite = min(limit, LIMITE_MAXIMO)
    items, total = listar_alertas(db, limite, offset)

    return AlertaList(items=items, total=total, limit=limite, offset=offset)


@router.get("/{insumo_id}", response_model=InsumoDetalle)
def detalle_insumo(
    insumo_id: uuid.UUID,
    db: Session = Depends(get_db),
    _actor: Usuario = Depends(require_roles(*LECTURA)),
) -> InsumoDetalle:
    """Stock, lotes, ubicación and the FEFO suggestion (UCE-LAB-05 paso 6)."""
    return detalle_de_insumo(db, _insumo_existente(db, insumo_id))


# --------------------------------------------------------------------------
# S4 — Catálogo de insumos (UCE-LAB-06)
# --------------------------------------------------------------------------


@router.post("", response_model=InsumoRead, status_code=status.HTTP_201_CREATED)
def crear_insumo(
    request: Request,
    datos: InsumoCreate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> InsumoRead | JSONResponse:
    """Create an insumo (UCE-LAB-06, subflujo Crear).

    The thresholds default to the UCE-LAB-08 values (stock mínimo = 1 unidad,
    alerta de vencimiento = 30 días) when the payload omits them.
    """
    try:
        nombre = normalizar_nombre(datos.nombre)
        unidad = normalizar_texto(
            "unidad_medida", "La unidad de medida", datos.unidad_medida
        )
        validar_umbral_minimo(datos.umbral_minimo)
        validar_dias_alerta(datos.dias_alerta_vencimiento)
        categoria_existente(db, datos.categoria_id)
        ubicacion_existente(db, datos.ubicacion_id)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    if nombre_en_uso(db, Insumo, nombre):
        # A5: level 3 declares no unique constraint on insumo.nombre, so the
        # level-1 rule (excepción paso 5) is enforced here, in the service.
        return _rechazo(rechazo_nombre_duplicado("un insumo", nombre))

    insumo = Insumo(
        nombre=nombre,
        descripcion=limpiar_descripcion(datos.descripcion),
        unidad_medida=unidad,
        categoria_id=datos.categoria_id,
        ubicacion_id=datos.ubicacion_id,
        umbral_minimo=datos.umbral_minimo,
        dias_alerta_vencimiento=datos.dias_alerta_vencimiento,
        estado=EstadoActivo.ACTIVO.value,
    )
    db.add(insumo)
    db.flush()

    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.CREAR,
        entidad_afectada=ENTIDAD,
        entidad_id=insumo.id,
        direccion_ip=client_ip(request),
        cambios=[("nombre", None, nombre)],
    )
    db.commit()

    return InsumoRead.model_validate(insumo)


@router.patch("/{insumo_id}", response_model=InsumoRead)
def actualizar_insumo(
    request: Request,
    insumo_id: uuid.UUID,
    datos: InsumoUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> InsumoRead | JSONResponse:
    """Modify an insumo (UCE-LAB-06, subflujo Modificar)."""
    insumo = _insumo_existente(db, insumo_id)

    enviados = datos.model_dump(exclude_unset=True, exclude_none=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    try:
        cambios = cambios_de_insumo(db, insumo, enviados)
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    if not cambios:
        return InsumoRead.model_validate(insumo)

    db.flush()
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=insumo.id,
        direccion_ip=client_ip(request),
        cambios=cambios,
    )
    db.commit()

    return InsumoRead.model_validate(insumo)


@router.post("/{insumo_id}/baja", response_model=InsumoRead)
def dar_de_baja_insumo(
    request: Request,
    insumo_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> InsumoRead | JSONResponse:
    """Deactivate an insumo, keeping its historical movements (exc. paso 6)."""
    insumo = _insumo_existente(db, insumo_id)

    if insumo.estado == EstadoActivo.INACTIVO.value:
        # Idempotent: a second click is not an error and adds no audit row.
        return InsumoRead.model_validate(insumo)

    anterior = insumo.estado
    insumo.estado = EstadoActivo.INACTIVO.value
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=insumo.id,
        direccion_ip=client_ip(request),
        cambios=[("estado", anterior, insumo.estado)],
    )
    db.commit()

    return InsumoRead.model_validate(insumo)


# --------------------------------------------------------------------------
# S6 — Umbrales de alerta (UCE-LAB-08)
# --------------------------------------------------------------------------


@router.patch("/{insumo_id}/umbrales", response_model=InsumoUmbralesRead)
def actualizar_umbrales(
    request: Request,
    insumo_id: uuid.UUID,
    datos: InsumoUmbralesUpdate,
    db: Session = Depends(get_db),
    actor: Usuario = Depends(require_roles(*ESCRITURA)),
) -> InsumoUmbralesRead | JSONResponse:
    """Overwrite the per-insumo thresholds (UCE-LAB-08 pasos 3-6).

    Both values must be greater than zero (paso 4); the insumo must exist
    (excepción paso 2 answers 404). The change audits ``modificar`` and S10
    recomputes the alerts with the values that survive here (paso 7).
    """
    insumo = _insumo_existente(db, insumo_id)

    enviados = datos.model_dump(exclude_unset=True, exclude_none=True)
    if not enviados:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se enviaron campos para modificar",
        )

    cambios: list[tuple[str, str | None, str | None]] = []

    try:
        if "umbral_minimo" in enviados:
            umbral = enviados["umbral_minimo"]
            validar_umbral_minimo(umbral)
            if insumo.umbral_minimo != umbral:
                cambios.append(
                    ("umbral_minimo", str(insumo.umbral_minimo), str(umbral))
                )
                insumo.umbral_minimo = umbral

        if "dias_alerta_vencimiento" in enviados:
            dias = enviados["dias_alerta_vencimiento"]
            validar_dias_alerta(dias)
            if insumo.dias_alerta_vencimiento != dias:
                cambios.append(
                    (
                        "dias_alerta_vencimiento",
                        str(insumo.dias_alerta_vencimiento),
                        str(dias),
                    )
                )
                insumo.dias_alerta_vencimiento = dias
    except ReglaDeUsuario as regla:
        return _rechazo(regla)

    if not cambios:
        return InsumoUmbralesRead.model_validate(insumo)

    db.flush()
    registrar_auditoria(
        db,
        usuario_id=actor.id,
        modulo=MODULO_AUDITORIA,
        accion=AccionAuditoria.MODIFICAR,
        entidad_afectada=ENTIDAD,
        entidad_id=insumo.id,
        direccion_ip=client_ip(request),
        cambios=cambios,
    )
    db.commit()

    return InsumoUmbralesRead.model_validate(insumo)
