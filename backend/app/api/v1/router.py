"""Version 1 API router: aggregates every v1 sub-router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    agenda_bloqueos,
    agenda_configuracion,
    agenda_disponibilidad,
    agenda_espacios,
    agenda_profesionales,
    agenda_turnos,
    analisis,
    auditoria,
    auth,
    catalogos,
    categorias_insumos,
    fichas,
    indicaciones,
    insumos,
    lista_espera,
    movimientos,
    pacientes,
    portal,
    reportes,
    roles,
    ubicaciones,
    usuarios,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(usuarios.router)
api_router.include_router(roles.router)
api_router.include_router(auditoria.router)
api_router.include_router(pacientes.router)
api_router.include_router(lista_espera.router)
api_router.include_router(catalogos.router)
api_router.include_router(indicaciones.router)
api_router.include_router(fichas.router)
api_router.include_router(analisis.router)
api_router.include_router(reportes.router)
api_router.include_router(portal.router)
api_router.include_router(insumos.router)
api_router.include_router(categorias_insumos.router)
api_router.include_router(ubicaciones.router)
api_router.include_router(movimientos.router)
api_router.include_router(agenda_configuracion.router)
api_router.include_router(agenda_espacios.router)
api_router.include_router(agenda_bloqueos.router)
api_router.include_router(agenda_profesionales.router)
api_router.include_router(agenda_disponibilidad.router)
api_router.include_router(agenda_turnos.router)
