"""Tests for the inventory report (S9 — UCE-LAB-13).

The endpoint lives in ``reportes.py`` (feature 06's surface, integrator's file);
this lane owns the service, so the contract is pinned here:

- the content carries the four sections the UCE describes: current stock,
  movements of the period, insumos under threshold and lots close to expiry;
- an unknown format and an inverted range answer the field-scoped rejection
  (excepción paso 5);
- a period with nothing to report raises ``SinDatosDeReporte`` instead of
  writing an empty file (excepción paso 4);
- every successful export persists one ``reporte_inventario`` row with its
  range and relative path, and audits ``crear`` (paso 6 — unlike the clinical
  report, which UCE-REP-01 leaves silent);
- CSV uses ``;`` and UTF-8 BOM (repo convention) and PDF is a real PDF.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit import Auditoria
from app.models.inventory import (
    CategoriaInsumo,
    Insumo,
    Lote,
    MovimientoInventario,
    UbicacionAlmacenamiento,
)
from app.models.waste import ReporteInventario
from app.services.insumos_reporte import (
    COLUMNAS_STOCK,
    SinDatosDeReporte,
    a_csv,
    a_pdf,
    generar_reporte,
    resumen,
    validar_formato,
    validar_rango,
)
from app.services.usuarios import ReglaDeUsuario

HOY = date.today()


@pytest.fixture
def dir_reportes_temporal(tmp_path, monkeypatch):
    """Point the report storage at a temp dir so tests never write the tree."""
    monkeypatch.setattr("app.services.insumos_reporte._dir_reportes", lambda: tmp_path)
    return tmp_path


def _base(db: Session, *, umbral: Decimal = Decimal("5"), dias: int = 30):
    categoria = CategoriaInsumo(nombre="Reactivos")
    ubicacion = UbicacionAlmacenamiento(nombre="Estante 1")
    db.add_all([categoria, ubicacion])
    db.flush()
    insumo = Insumo(
        nombre="Alcohol 96%",
        unidad_medida="ml",
        categoria_id=categoria.id,
        ubicacion_id=ubicacion.id,
        umbral_minimo=umbral,
        dias_alerta_vencimiento=dias,
    )
    db.add(insumo)
    db.flush()
    return categoria, ubicacion, insumo


def _lote(db: Session, insumo: Insumo, numero: str, dias: int, cantidad: str) -> Lote:
    fila = Lote(
        insumo_id=insumo.id,
        numero_lote=numero,
        fecha_ingreso=HOY,
        fecha_vencimiento=HOY + timedelta(days=dias),
        cantidad_inicial=Decimal(cantidad),
        cantidad_actual=Decimal(cantidad),
    )
    db.add(fila)
    db.flush()
    return fila


def _movimiento(
    db: Session,
    lote: Lote,
    usuario_id: uuid.UUID,
    ubicacion_id: uuid.UUID,
    tipo: str = "ingreso",
    cantidad: str = "10",
) -> None:
    db.add(
        MovimientoInventario(
            lote_id=lote.id,
            usuario_id=usuario_id,
            ubicacion_id=ubicacion_id,
            tipo_movimiento=tipo,
            cantidad=Decimal(cantidad),
            practica_educativa=False,
        )
    )
    db.flush()


def test_resumen_contiene_las_cuatro_secciones(db: Session, usuario_factory) -> None:
    actor = usuario_factory(roles=("administrador",))
    _, ubicacion, insumo = _base(db, umbral=Decimal("50"))
    lote = _lote(db, insumo, "L-1", dias=90, cantidad="10")
    _lote(db, insumo, "L-2", dias=3, cantidad="4")  # dentro de la ventana
    _movimiento(db, lote, actor.id, ubicacion.id)

    datos = resumen(db, HOY - timedelta(days=1), HOY)

    assert datos["stock"][0]["insumo"] == "Alcohol 96%"
    assert Decimal(datos["stock"][0]["stock_actual"]) == Decimal("14")
    assert set(datos["stock"][0]) == set(COLUMNAS_STOCK)
    assert datos["movimientos"]["ingreso"] == 1
    assert datos["total_movimientos"] == 1
    assert [item.insumo_nombre for item in datos["bajo_umbral"]] == ["Alcohol 96%"]
    assert [item.numero_lote for item in datos["por_vencer"]] == ["L-2"]
    assert datos["sin_datos"] is False


def test_resumen_sin_datos_para_el_periodo(db: Session) -> None:
    datos = resumen(db, HOY - timedelta(days=3), HOY - timedelta(days=2))
    assert datos["sin_datos"] is True
    assert datos["stock"] == []


def test_formato_y_rango_invalidos(db: Session, usuario_factory) -> None:
    actor = usuario_factory(roles=("administrador",))

    with pytest.raises(ReglaDeUsuario) as formato:
        validar_formato("xlsx")
    assert formato.value.campo == "formato"

    with pytest.raises(ReglaDeUsuario) as rango:
        validar_rango(HOY, HOY - timedelta(days=1))
    assert rango.value.campo == "fecha_desde"

    with pytest.raises(ReglaDeUsuario):
        generar_reporte(
            db,
            usuario_id=actor.id,
            fecha_desde=HOY,
            fecha_hasta=HOY,
            formato="docx",
        )


def test_export_sin_datos_no_escribe_archivo(
    db: Session, usuario_factory, dir_reportes_temporal
) -> None:
    actor = usuario_factory(roles=("administrador",))

    with pytest.raises(SinDatosDeReporte) as excinfo:
        generar_reporte(
            db,
            usuario_id=actor.id,
            fecha_desde=HOY - timedelta(days=5),
            fecha_hasta=HOY - timedelta(days=4),
            formato="csv",
        )

    assert "No hay datos" in excinfo.value.detail
    assert list(dir_reportes_temporal.iterdir()) == []
    assert db.scalar(select(ReporteInventario)) is None


def test_export_csv_persiste_registra_y_audita(
    db: Session, usuario_factory, dir_reportes_temporal
) -> None:
    """UCE-LAB-13 pasos 5-6: archivo + fila de reporte + auditoría."""
    actor = usuario_factory(roles=("administrador",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, "L-1", dias=90, cantidad="10")
    _movimiento(db, lote, actor.id, ubicacion.id)

    fila, contenido, nombre = generar_reporte(
        db,
        usuario_id=actor.id,
        fecha_desde=HOY - timedelta(days=1),
        fecha_hasta=HOY,
        formato="csv",
        direccion_ip="127.0.0.1",
    )

    assert contenido.startswith(b"\xef\xbb\xbf")  # BOM UTF-8
    texto = contenido.decode("utf-8-sig")
    assert "Stock actual" in texto
    assert "Movimientos del período" in texto
    assert "Insumos bajo umbral" in texto
    assert "Insumos próximos a vencer" in texto
    assert texto.splitlines()[1].split(";") == list(COLUMNAS_STOCK)

    assert nombre.endswith(".csv")
    assert (dir_reportes_temporal / nombre).read_bytes() == contenido

    persistida = db.get(ReporteInventario, fila.id)
    assert persistida is not None
    assert persistida.usuario_id == actor.id
    assert persistida.rango_fecha_inicio == HOY - timedelta(days=1)
    assert persistida.rango_fecha_fin == HOY
    assert persistida.ruta_archivo == nombre  # ruta relativa (A10)
    assert persistida.fecha_generacion is not None

    eventos = list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == "reporte_inventario",
                Auditoria.entidad_id == fila.id,
            )
        )
    )
    assert [evento.accion for evento in eventos] == ["crear"]
    assert eventos[0].usuario_id == actor.id
    assert eventos[0].direccion_ip == "127.0.0.1"


def test_export_pdf_es_un_pdf_real(
    db: Session, usuario_factory, dir_reportes_temporal
) -> None:
    actor = usuario_factory(roles=("administrador",))
    _, _, insumo = _base(db, umbral=Decimal("50"))
    _lote(db, insumo, "L-1", dias=5, cantidad="2")

    fila, contenido, nombre = generar_reporte(
        db,
        usuario_id=actor.id,
        fecha_desde=HOY,
        fecha_hasta=HOY,
        formato="pdf",
    )

    assert contenido.startswith(b"%PDF")
    assert nombre.endswith(".pdf")
    assert db.get(ReporteInventario, fila.id) is not None


def test_renderizado_directo_no_toca_disco(db: Session, usuario_factory) -> None:
    actor = usuario_factory(roles=("administrador",))
    _, ubicacion, insumo = _base(db, umbral=Decimal("50"))
    lote = _lote(db, insumo, "L-1", dias=2, cantidad="1")
    _movimiento(db, lote, actor.id, ubicacion.id)

    datos = resumen(db, HOY, HOY)
    datos |= {"fecha_desde": HOY, "fecha_hasta": HOY}

    assert a_csv(datos).startswith(b"\xef\xbb\xbf")
    assert a_pdf(datos).startswith(b"%PDF")
