"""Tests for the inventory movements (S1, S2, S5, S7 — UCE-LAB-01/02/07/09).

Rules pinned here:

- the ingreso is ``administrador``-only; the retiro and devolución accept the
  three roles; the trazabilidad table is readable by everyone with a session;
- **A2/D2c**: a repeated lot with the same expiry sums both quantities (the
  lote audits ``modificar``); a different expiry answers ``400`` +
  ``campo = "numero_lote"``;
- **D2b**: an expired lot is not selectable for retiro (``400`` + campo);
- **A3**: the sufficiency check runs against the selected lot only;
- **A4**: the lote estado is recomputed on every write (agotado at zero,
  vencido when already expired), and a devolución can bring an agotado lot
  back to activo;
- **A1**: a devolución onto an expired lot is still registered and answered
  with the level-1 warning «Vencido — no utilizable»;
- the retiro response carries the paso-6 alerts (threshold / pre-expiry) and
  never blocks; the trazabilidad export is CSV with ``;`` and UTF-8 BOM and
  persists nothing (A9).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.access import Profesional
from app.models.audit import Auditoria
from app.models.catalogs import TipoAnalisis, TipoMuestra
from app.models.clinical import (
    AnalisisMicologico,
    FichaClinica,
    Muestra,
    Paciente,
)
from app.models.inventory import (
    CategoriaInsumo,
    Insumo,
    Lote,
    MovimientoInventario,
    UbicacionAlmacenamiento,
)

LOGIN_URL = f"{settings.api_v1_prefix}/auth/login"
MOVIMIENTOS_URL = f"{settings.api_v1_prefix}/movimientos-inventario"

HOY = date.today()

_CONTADOR = {"n": 0}


def _montar_rutas_lab() -> None:
    """Sew the LAB routers for tests until the integrator wires ``router.py``."""
    from app.api.v1 import categorias_insumos, insumos, movimientos, ubicaciones
    from app.main import app

    montadas = {getattr(ruta, "path", "") for ruta in app.routes}
    if f"{settings.api_v1_prefix}/insumos/alertas" not in montadas:
        app.include_router(insumos.router, prefix=settings.api_v1_prefix)
    if f"{settings.api_v1_prefix}/categorias-insumos" not in montadas:
        app.include_router(categorias_insumos.router, prefix=settings.api_v1_prefix)
    if f"{settings.api_v1_prefix}/ubicaciones-almacenamiento" not in montadas:
        app.include_router(ubicaciones.router, prefix=settings.api_v1_prefix)
    if f"{MOVIMIENTOS_URL}" not in montadas:
        app.include_router(movimientos.router, prefix=settings.api_v1_prefix)


_montar_rutas_lab()


def _token(client: TestClient, correo: str) -> str:
    response = client.post(
        LOGIN_URL, data={"username": correo, "password": "Secreta123"}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _base(db: Session, *, umbral: Decimal = Decimal("5"), dias: int = 30):
    _CONTADOR["n"] += 1
    sufijo = _CONTADOR["n"]
    categoria = CategoriaInsumo(nombre=f"Reactivos {sufijo}")
    ubicacion = UbicacionAlmacenamiento(nombre=f"Estante {sufijo}")
    db.add_all([categoria, ubicacion])
    db.flush()
    insumo = Insumo(
        nombre=f"Alcohol 96% {sufijo}",
        unidad_medida="ml",
        categoria_id=categoria.id,
        ubicacion_id=ubicacion.id,
        umbral_minimo=umbral,
        dias_alerta_vencimiento=dias,
    )
    db.add(insumo)
    db.flush()
    return categoria, ubicacion, insumo


def _lote(
    db: Session,
    insumo: Insumo,
    numero: str = "L-01",
    vencimiento: date | None = None,
    cantidad: Decimal = Decimal("20"),
) -> Lote:
    fila = Lote(
        insumo_id=insumo.id,
        numero_lote=numero,
        fecha_ingreso=HOY,
        fecha_vencimiento=vencimiento or HOY + timedelta(days=90),
        cantidad_inicial=cantidad,
        cantidad_actual=cantidad,
    )
    db.add(fila)
    db.flush()
    return fila


def _ingreso_payload(insumo: Insumo, ubicacion: UbicacionAlmacenamiento) -> dict:
    return {
        "insumo_id": str(insumo.id),
        "numero_lote": "L-99",
        "fecha_vencimiento": str(HOY + timedelta(days=120)),
        "cantidad": "10",
        "ubicacion_id": str(ubicacion.id),
    }


def _retiro_payload(
    insumo: Insumo, lote: Lote, ubicacion: UbicacionAlmacenamiento
) -> dict:
    return {
        "insumo_id": str(insumo.id),
        "lote_id": str(lote.id),
        "cantidad": "2",
        "ubicacion_id": str(ubicacion.id),
        "practica_educativa": True,
    }


def _auditorias(db: Session, entidad: str, entidad_id: uuid.UUID) -> list[Auditoria]:
    return list(
        db.scalars(
            select(Auditoria).where(
                Auditoria.entidad_afectada == entidad,
                Auditoria.entidad_id == entidad_id,
            )
        )
    )


def _analisis(db: Session, usuario_id: uuid.UUID) -> AnalisisMicologico:
    """A full valid analysis chain, for the retiro's ``analisis_id`` destino."""
    paciente = Paciente(
        numero_registro=f"R-{uuid.uuid4().hex[:6]}",
        dni=f"2{abs(hash(str(usuario_id))) % 10**7:07d}",
        nombre="Paciente",
        apellido="De Prueba",
        fecha_nacimiento=HOY - timedelta(days=9000),
        telefono="1550000000",
    )
    profesional = Profesional(usuario_id=usuario_id, matricula="MN-100")
    tipo_analisis = TipoAnalisis(nombre="Directo micológico")
    tipo_muestra = TipoMuestra(nombre="Raspado")
    db.add_all([paciente, profesional, tipo_analisis, tipo_muestra])
    db.flush()

    ficha = FichaClinica(paciente_id=paciente.id, profesional_id=profesional.id)
    muestra = Muestra(
        paciente_id=paciente.id,
        tipo_muestra_id=tipo_muestra.id,
        usuario_id=usuario_id,
    )
    db.add_all([ficha, muestra])
    db.flush()

    analisis = AnalisisMicologico(
        ficha_clinica_id=ficha.id,
        tipo_analisis_id=tipo_analisis.id,
        muestra_id=muestra.id,
        profesional_responsable_id=profesional.id,
    )
    db.add(analisis)
    db.flush()
    return analisis


# --------------------------------------------------------------------------
# S1 — Ingreso (UCE-LAB-01)
# --------------------------------------------------------------------------


def test_ingreso_crea_lote_y_movimiento_y_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    _, ubicacion, insumo = _base(db)

    response = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=_ingreso_payload(insumo, ubicacion),
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["tipo_movimiento"] == "ingreso"
    assert Decimal(cuerpo["cantidad"]) == Decimal("10")

    lote = db.get(Lote, uuid.UUID(cuerpo["lote_id"]))
    assert lote is not None
    assert lote.numero_lote == "L-99"
    assert lote.fecha_ingreso == HOY  # fecha de ingreso = hoy, del servidor
    assert Decimal(lote.cantidad_actual) == Decimal("10")

    movimientos = list(
        db.scalars(
            select(MovimientoInventario).where(MovimientoInventario.lote_id == lote.id)
        )
    )
    assert len(movimientos) == 1

    eventos_lote = _auditorias(db, "lote", lote.id)
    assert [evento.accion for evento in eventos_lote] == ["crear"]  # paso 7
    eventos_movimiento = _auditorias(db, "movimiento_inventario", movimientos[0].id)
    assert [evento.accion for evento in eventos_movimiento] == ["crear"]


def test_solo_administrador_registra_ingresos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    _, ubicacion, insumo = _base(db)

    for roles in (("profesor",), ("bioquimico",)):
        usuario = usuario_factory(roles=roles)
        response = client.post(
            f"{MOVIMIENTOS_URL}/ingresos",
            json=_ingreso_payload(insumo, ubicacion),
            headers=_headers(_token(client, usuario.correo_electronico)),
        )
        assert response.status_code == 403, (roles, response.text)


def test_ingreso_rechaza_insumo_inexistente_o_inactivo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, ubicacion, insumo = _base(db)

    inexistente = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=dict(_ingreso_payload(insumo, ubicacion), insumo_id=str(uuid.uuid4())),
        headers=headers,
    )
    assert inexistente.status_code == 400
    assert inexistente.json()["campo"] == "insumo_id"
    assert "puede crearlo" in inexistente.json()["detail"]  # ofrece UC-LAB-06

    insumo.estado = "inactivo"
    db.flush()
    inactivo = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=_ingreso_payload(insumo, ubicacion),
        headers=headers,
    )
    assert inactivo.status_code == 400
    assert inactivo.json()["campo"] == "insumo_id"


def test_ingreso_rechaza_cantidad_ubicacion_y_lote_invalidos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, ubicacion, insumo = _base(db)

    sin_cantidad = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=dict(_ingreso_payload(insumo, ubicacion), cantidad="0"),
        headers=headers,
    )
    assert sin_cantidad.status_code == 400
    assert sin_cantidad.json()["campo"] == "cantidad"

    sin_ubicacion = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=dict(_ingreso_payload(insumo, ubicacion), ubicacion_id=str(uuid.uuid4())),
        headers=headers,
    )
    assert sin_ubicacion.status_code == 400
    assert sin_ubicacion.json()["campo"] == "ubicacion_id"

    sin_lote = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=dict(_ingreso_payload(insumo, ubicacion), numero_lote="   "),
        headers=headers,
    )
    assert sin_lote.status_code == 400
    assert sin_lote.json()["campo"] == "numero_lote"


def test_ingreso_de_lote_repetido_con_mismo_vencimiento_suma(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """D2c/A2: mismo vencimiento suma; el lote audita ``modificar``."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, ubicacion, insumo = _base(db)
    payload = _ingreso_payload(insumo, ubicacion)

    primera = client.post(f"{MOVIMIENTOS_URL}/ingresos", json=payload, headers=headers)
    segunda = client.post(f"{MOVIMIENTOS_URL}/ingresos", json=payload, headers=headers)

    assert primera.status_code == 201, primera.text
    assert segunda.status_code == 201, segunda.text

    lote = db.scalar(select(Lote).where(Lote.numero_lote == "L-99"))
    assert Decimal(lote.cantidad_actual) == Decimal("20")
    assert Decimal(lote.cantidad_inicial) == Decimal("20")

    movimientos = list(
        db.scalars(
            select(MovimientoInventario).where(MovimientoInventario.lote_id == lote.id)
        )
    )
    assert len(movimientos) == 2  # un movimiento por cada ingreso

    acciones = [evento.accion for evento in _auditorias(db, "lote", lote.id)]
    assert acciones == ["crear", "modificar"]


def test_ingreso_de_lote_repetido_con_otro_vencimiento_rechaza(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """D2c: sumar sobre otro vencimiento mentiría en el cálculo FEFO."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, ubicacion, insumo = _base(db)
    payload = _ingreso_payload(insumo, ubicacion)

    primera = client.post(f"{MOVIMIENTOS_URL}/ingresos", json=payload, headers=headers)
    assert primera.status_code == 201, primera.text

    otra_fecha = dict(payload, fecha_vencimiento=str(HOY + timedelta(days=200)))
    repetido = client.post(
        f"{MOVIMIENTOS_URL}/ingresos", json=otra_fecha, headers=headers
    )
    assert repetido.status_code == 400
    assert repetido.json()["campo"] == "numero_lote"
    assert "otra fecha de vencimiento" in repetido.json()["detail"]

    lote = db.scalar(select(Lote).where(Lote.numero_lote == "L-99"))
    assert Decimal(lote.cantidad_actual) == Decimal("10")  # no cambió


def test_ingreso_de_lote_ya_vencido_marca_estado_vencido(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A4: el nivel 1 no prohíbe registrar un lote vencido; el estado lo refleja."""
    administrador = usuario_factory(roles=("administrador",))
    _, ubicacion, insumo = _base(db)

    response = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=dict(
            _ingreso_payload(insumo, ubicacion),
            fecha_vencimiento=str(HOY - timedelta(days=1)),
        ),
        headers=_headers(_token(client, administrador.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    lote = db.get(Lote, uuid.UUID(response.json()["lote_id"]))
    assert lote.estado == "vencido"


# --------------------------------------------------------------------------
# S2 — Retiro (UCE-LAB-02, RF-18)
# --------------------------------------------------------------------------


def test_retiro_descuenta_stock_y_registra_movimiento(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, cantidad=Decimal("20"))

    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=_retiro_payload(insumo, lote, ubicacion),
        headers=_headers(_token(client, profesor.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["tipo_movimiento"] == "retiro"
    assert cuerpo["practica_educativa"] is True
    assert "alertas" in cuerpo

    db.refresh(lote)
    assert Decimal(lote.cantidad_actual) == Decimal("18")

    movimientos = list(
        db.scalars(
            select(MovimientoInventario).where(MovimientoInventario.lote_id == lote.id)
        )
    )
    assert len(movimientos) == 1
    eventos = _auditorias(db, "movimiento_inventario", movimientos[0].id)
    assert [evento.accion for evento in eventos] == ["crear"]


def test_los_tres_roles_retiran(
    client: TestClient, db: Session, usuario_factory
) -> None:
    for roles in (("profesor",), ("bioquimico",), ("administrador",)):
        _, ubicacion, insumo = _base(db)
        lote = _lote(db, insumo)
        usuario = usuario_factory(roles=roles)
        response = client.post(
            f"{MOVIMIENTOS_URL}/retiros",
            json=_retiro_payload(insumo, lote, ubicacion),
            headers=_headers(_token(client, usuario.correo_electronico)),
        )
        assert response.status_code == 201, (roles, response.text)


def test_retiro_rechaza_lote_vencido(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """D2b: un lote con fecha de vencimiento pasada no es seleccionable."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, vencimiento=HOY - timedelta(days=1))

    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=_retiro_payload(insumo, lote, ubicacion),
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )

    assert response.status_code == 400, response.text
    assert response.json()["campo"] == "lote_id"
    assert "vencido" in response.json()["detail"]


def test_retiro_rechaza_stock_insuficiente_o_cantidad_invalida(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, cantidad=Decimal("3"))

    insuficiente = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=dict(_retiro_payload(insumo, lote, ubicacion), cantidad="4"),
        headers=headers,
    )
    assert insuficiente.status_code == 400
    assert insuficiente.json()["campo"] == "cantidad"

    cero = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=dict(_retiro_payload(insumo, lote, ubicacion), cantidad="0"),
        headers=headers,
    )
    assert cero.status_code == 400
    assert cero.json()["campo"] == "cantidad"


def test_retiro_rechaza_lote_de_otro_insumo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    _, ubicacion, insumo = _base(db)
    _, _, otro_insumo = _base(db)
    lote = _lote(db, otro_insumo)

    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=_retiro_payload(insumo, lote, ubicacion),
        headers=_headers(_token(client, profesor.correo_electronico)),
    )

    assert response.status_code == 400
    assert response.json()["campo"] == "lote_id"
    assert "no pertenece" in response.json()["detail"]


def test_retiro_rechaza_insumo_inactivo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """UCE-LAB-02 excepción paso 5; postcondición de LAB-06."""
    profesor = usuario_factory(roles=("profesor",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo)
    insumo.estado = "inactivo"
    db.flush()

    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=_retiro_payload(insumo, lote, ubicacion),
        headers=_headers(_token(client, profesor.correo_electronico)),
    )

    assert response.status_code == 400
    assert response.json()["campo"] == "insumo_id"


def test_destino_del_retiro_analisis_o_practica(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Paso 2: «el análisis o práctica de destino» — exactamente uno."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo)
    payload = _retiro_payload(insumo, lote, ubicacion)

    sin_destino = dict(payload, practica_educativa=False)
    respuesta = client.post(
        f"{MOVIMIENTOS_URL}/retiros", json=sin_destino, headers=headers
    )
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == (
        "Debe indicar el análisis o la práctica educativa de destino"
    )

    ambos = dict(payload, analisis_id=str(uuid.uuid4()))
    respuesta = client.post(f"{MOVIMIENTOS_URL}/retiros", json=ambos, headers=headers)
    assert respuesta.status_code == 400
    assert "no ambos" in respuesta.json()["detail"]

    analisis_malo = dict(
        payload, practica_educativa=False, analisis_id=str(uuid.uuid4())
    )
    respuesta = client.post(
        f"{MOVIMIENTOS_URL}/retiros", json=analisis_malo, headers=headers
    )
    assert respuesta.status_code == 400
    assert respuesta.json()["campo"] == "analisis_id"

    analisis = _analisis(db, bioquimico.id)
    con_analisis = dict(payload, practica_educativa=False, analisis_id=str(analisis.id))
    respuesta = client.post(
        f"{MOVIMIENTOS_URL}/retiros", json=con_analisis, headers=headers
    )
    assert respuesta.status_code == 201, respuesta.text
    assert respuesta.json()["analisis_id"] == str(analisis.id)
    assert respuesta.json()["practica_educativa"] is False


def test_retiro_agota_el_lote_y_actualiza_estado(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A4: al llegar a cero el lote pasa a ``agotado``."""
    profesor = usuario_factory(roles=("profesor",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, cantidad=Decimal("2"))

    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=dict(_retiro_payload(insumo, lote, ubicacion), cantidad="2"),
        headers=_headers(_token(client, profesor.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    db.refresh(lote)
    assert Decimal(lote.cantidad_actual) == Decimal("0")
    assert lote.estado == "agotado"


def test_retiro_responde_las_alertas_del_paso_6_sin_bloquear(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))

    # Escenario A: el retiro deja el stock en el umbral exacto.
    _, ubicacion, bajo_umbral = _base(db, umbral=Decimal("10"))
    lote_lejano = _lote(
        db, bajo_umbral, cantidad=Decimal("12"), vencimiento=HOY + timedelta(days=90)
    )
    respuesta = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=dict(_retiro_payload(bajo_umbral, lote_lejano, ubicacion), cantidad="2"),
        headers=headers,
    )
    assert respuesta.status_code == 201, respuesta.text
    assert any("umbral" in mensaje for mensaje in respuesta.json()["alertas"])

    # Escenario B: el lote entra en el período de pre-vencimiento (30 días).
    _, ubicacion, por_vencer = _base(db, umbral=Decimal("1"))
    lote_cercano = _lote(
        db, por_vencer, cantidad=Decimal("50"), vencimiento=HOY + timedelta(days=5)
    )
    respuesta = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=dict(_retiro_payload(por_vencer, lote_cercano, ubicacion), cantidad="1"),
        headers=headers,
    )
    assert respuesta.status_code == 201, respuesta.text
    assert any("vencimiento" in mensaje for mensaje in respuesta.json()["alertas"])


# --------------------------------------------------------------------------
# S7 — Devolución (UCE-LAB-09)
# --------------------------------------------------------------------------


def _retiro(
    client: TestClient,
    db: Session,
    usuario_factory,
    *,
    cantidad: Decimal = Decimal("4"),
    vencimiento: date | None = None,
) -> tuple[dict, MovimientoInventario]:
    """Register a retiro through the API and return (payload, movimiento)."""
    profesor = usuario_factory(roles=("profesor",))
    _, ubicacion, insumo = _base(db)
    lote = _lote(db, insumo, cantidad=Decimal("20"), vencimiento=vencimiento)
    payload = _retiro_payload(insumo, lote, ubicacion)
    payload["cantidad"] = str(cantidad)
    response = client.post(
        f"{MOVIMIENTOS_URL}/retiros",
        json=payload,
        headers=_headers(_token(client, profesor.correo_electronico)),
    )
    assert response.status_code == 201, response.text
    movimiento = db.get(MovimientoInventario, uuid.UUID(response.json()["id"]))
    assert movimiento is not None
    return payload, movimiento


def test_selector_de_retiros_muestra_saldo_devolvible(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    _, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))

    client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "1"},
        headers=headers,
    )

    cuerpo = client.get(f"{MOVIMIENTOS_URL}/retiros", headers=headers).json()
    fila = next(item for item in cuerpo["items"] if item["id"] == str(retiro.id))
    assert Decimal(fila["saldo_devolvible"]) == Decimal("3")
    assert fila["lote_vencido"] is False
    assert set(fila) >= {
        "id",
        "fecha",
        "cantidad",
        "usuario_nombre",
        "insumo_nombre",
        "numero_lote",
        "saldo_devolvible",
    }

    solo_con_saldo = client.get(
        f"{MOVIMIENTOS_URL}/retiros", params={"con_saldo": True}, headers=headers
    ).json()
    ids = {item["id"] for item in solo_con_saldo["items"]}
    assert str(retiro.id) in ids  # aún le queda saldo


def test_devolucion_incrementa_el_lote_y_referencia_al_retiro(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    _, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))
    lote = db.get(Lote, retiro.lote_id)

    response = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "3"},
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )

    assert response.status_code == 201, response.text
    cuerpo = response.json()
    assert cuerpo["tipo_movimiento"] == "devolucion"
    assert cuerpo["devolucion_referencia_id"] == str(retiro.id)
    assert cuerpo["practica_educativa"] == retiro.practica_educativa
    assert cuerpo["aviso"] is None

    db.refresh(lote)
    assert Decimal(lote.cantidad_actual) == Decimal("19")  # 20 − 4 + 3

    eventos = _auditorias(db, "movimiento_inventario", uuid.UUID(cuerpo["id"]))
    assert [evento.accion for evento in eventos] == ["crear"]


def test_devolucion_rechaza_lo_que_supera_el_saldo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Precondición UCE-LAB-09 + excepción paso 4."""
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))

    excesiva = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "5"},
        headers=headers,
    )
    assert excesiva.status_code == 400, excesiva.text
    assert excesiva.json()["campo"] == "cantidad"
    assert "supera" in excesiva.json()["detail"]

    # Dos devoluciones parciales que agotan el saldo; la tercera ya no entra.
    for _ in range(2):
        parcial = client.post(
            f"{MOVIMIENTOS_URL}/devoluciones",
            json={"devolucion_referencia_id": str(retiro.id), "cantidad": "2"},
            headers=headers,
        )
        assert parcial.status_code == 201, parcial.text

    tercera = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "1"},
        headers=headers,
    )
    assert tercera.status_code == 400
    assert tercera.json()["campo"] == "cantidad"


def test_devolucion_rechaza_referencias_invalidas(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, ubicacion, insumo = _base(db)
    _lote(db, insumo)

    administrador = usuario_factory(roles=("administrador",))
    ingreso = client.post(
        f"{MOVIMIENTOS_URL}/ingresos",
        json=_ingreso_payload(insumo, ubicacion),
        headers=_headers(_token(client, administrador.correo_electronico)),
    )
    assert ingreso.status_code == 201, ingreso.text

    inexistente = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(uuid.uuid4()), "cantidad": "1"},
        headers=headers,
    )
    assert inexistente.status_code == 400
    assert inexistente.json()["campo"] == "devolucion_referencia_id"

    no_retiro = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": ingreso.json()["id"], "cantidad": "1"},
        headers=headers,
    )
    assert no_retiro.status_code == 400
    assert no_retiro.json()["campo"] == "devolucion_referencia_id"
    assert "no es un retiro" in no_retiro.json()["detail"]


def test_devolucion_sobre_lote_vencido_avisa_y_no_utilizable(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A1/D2b: el retiro venció; la devolución se registra con el aviso literal."""
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, retiro = _retiro(
        client, db, usuario_factory, vencimiento=HOY + timedelta(days=1)
    )
    lote = db.get(Lote, retiro.lote_id)
    lote.fecha_vencimiento = HOY - timedelta(days=1)  # venció después de retirar
    db.flush()

    response = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "1"},
        headers=headers,
    )

    assert response.status_code == 201, response.text
    assert response.json()["aviso"] == "Vencido — no utilizable"

    db.refresh(lote)
    assert Decimal(lote.cantidad_actual) == Decimal("17")  # 20 − 4 + 1
    assert lote.estado == "vencido"  # A4 al escribir


def test_devolucion_reactiva_un_lote_agotado(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A4: una devolución saca al lote de ``agotado``."""
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))
    lote = db.get(Lote, retiro.lote_id)
    lote.cantidad_actual = Decimal("0")
    lote.estado = "agotado"
    db.flush()

    response = client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "2"},
        headers=headers,
    )

    assert response.status_code == 201, response.text
    db.refresh(lote)
    assert lote.estado == "activo"


# --------------------------------------------------------------------------
# S5 — Trazabilidad (UCE-LAB-07)
# --------------------------------------------------------------------------


def test_trazabilidad_listado_con_columnas_de_la_postcondicion(
    client: TestClient, db: Session, usuario_factory
) -> None:
    profesor = usuario_factory(roles=("profesor",))
    headers = _headers(_token(client, profesor.correo_electronico))
    _, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))

    client.post(
        f"{MOVIMIENTOS_URL}/devoluciones",
        json={"devolucion_referencia_id": str(retiro.id), "cantidad": "1"},
        headers=headers,
    )

    response = client.get(f"{MOVIMIENTOS_URL}", headers=headers)

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert set(cuerpo) == {"items", "total", "limit", "offset"}
    assert cuerpo["total"] == 2

    {fila["id"]: fila for fila in cuerpo["items"]}
    devolucion = next(
        fila for fila in cuerpo["items"] if fila["tipo_movimiento"] == "devolucion"
    )
    assert devolucion["devolucion_referencia_id"] == str(retiro.id)
    assert devolucion["usuario_nombre"]  # nombre y apellido del actor
    assert devolucion["numero_lote"]
    assert devolucion["insumo_nombre"].startswith("Alcohol 96%")

    # Cronológico con lo más reciente primero.
    fechas = [fila["fecha"] for fila in cuerpo["items"]]
    assert fechas == sorted(fechas, reverse=True)


def test_trazabilidad_filtra_y_rechaza_rangos_invalidos(
    client: TestClient, db: Session, usuario_factory
) -> None:
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    payload, retiro = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))
    insumo_id = payload["insumo_id"]

    por_insumo = client.get(
        f"{MOVIMIENTOS_URL}", params={"insumo_id": insumo_id}, headers=headers
    ).json()
    assert por_insumo["total"] == 1

    por_tipo = client.get(
        f"{MOVIMIENTOS_URL}", params={"tipo_movimiento": "retiro"}, headers=headers
    ).json()
    assert {fila["tipo_movimiento"] for fila in por_tipo["items"]} == {"retiro"}

    por_usuario = client.get(
        f"{MOVIMIENTOS_URL}",
        params={"usuario_id": str(retiro.usuario_id)},
        headers=headers,
    ).json()
    assert por_usuario["total"] == 1

    hoy = date.today()
    por_rango = client.get(
        f"{MOVIMIENTOS_URL}",
        params={"fecha_desde": str(hoy), "fecha_hasta": str(hoy)},
        headers=headers,
    ).json()
    assert por_rango["total"] == 1

    invertido = client.get(
        f"{MOVIMIENTOS_URL}",
        params={"fecha_desde": str(hoy + timedelta(days=1)), "fecha_hasta": str(hoy)},
        headers=headers,
    )
    assert invertido.status_code == 400
    assert "rango" in invertido.json()["detail"]

    tipo_malo = client.get(
        f"{MOVIMIENTOS_URL}", params={"tipo_movimiento": "perdida"}, headers=headers
    )
    assert tipo_malo.status_code == 400
    assert tipo_malo.json()["campo"] == "tipo_movimiento"


def test_export_csv_con_bom_separador_y_filtrado(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """A9: el export no persiste reporte; convención CSV es-AR del repo."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    payload, _ = _retiro(client, db, usuario_factory, cantidad=Decimal("4"))

    response = client.get(
        f"{MOVIMIENTOS_URL}/exportar",
        params={"insumo_id": payload["insumo_id"]},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert response.content.startswith(b"\xef\xbb\xbf")  # BOM UTF-8
    assert "attachment" in response.headers["content-disposition"]

    lineas = response.content.decode("utf-8-sig").splitlines()
    assert lineas[0].split(";") == [
        "fecha",
        "tipo_movimiento",
        "usuario",
        "cantidad",
        "numero_lote",
        "insumo",
        "analisis",
        "practica_educativa",
        "devolucion_referencia",
    ]
    assert lineas[1].split(";")[1] == "retiro"
    assert lineas[1].split(";")[7] == "sí"  # práctica educativa

    # A9: el export no persiste ninguna fila nueva — sólo existe el retiro.
    movimientos = list(db.scalars(select(MovimientoInventario)))
    assert len(movimientos) == 1


# --------------------------------------------------------------------------
# Contrato unificado de escritura (el que consume la lane de pantallas)
# --------------------------------------------------------------------------


def test_post_unificado_registra_ingreso_retiro_y_devolucion(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Un solo POST, cuerpo discriminado por tipo_movimiento, una fila de respuesta."""
    administrador = usuario_factory(roles=("administrador",))
    profesor = usuario_factory(roles=("profesor",))
    admin_headers = _headers(_token(client, administrador.correo_electronico))
    profe_headers = _headers(_token(client, profesor.correo_electronico))
    _, ubicacion, insumo = _base(db)

    ingreso = client.post(
        MOVIMIENTOS_URL,
        json={
            "tipo_movimiento": "ingreso",
            "insumo_id": str(insumo.id),
            "numero_lote": "L-uni",
            "fecha_vencimiento": str(HOY + timedelta(days=120)),
            "cantidad": 10,
            "ubicacion_id": str(ubicacion.id),
        },
        headers=admin_headers,
    )
    assert ingreso.status_code == 201, ingreso.text
    cuerpo = ingreso.json()
    # La fila trae todo lo que la tabla y el toast necesitan.
    assert set(cuerpo) >= {
        "id",
        "fecha",
        "tipo_movimiento",
        "cantidad",
        "lote_id",
        "numero_lote",
        "insumo_id",
        "insumo_nombre",
        "unidad_medida",
        "usuario_id",
        "usuario_nombre",
        "ubicacion_id",
        "ubicacion_nombre",
        "analisis_id",
        "analisis_destino",
        "practica_educativa",
        "devolucion_referencia_id",
    }
    assert cuerpo["tipo_movimiento"] == "ingreso"
    assert cuerpo["usuario_id"] == str(administrador.id)
    assert cuerpo["ubicacion_nombre"] == ubicacion.nombre

    # El retiro llega sin insumo_id: se resuelve por el lote.
    retiro = client.post(
        MOVIMIENTOS_URL,
        json={
            "tipo_movimiento": "retiro",
            "lote_id": cuerpo["lote_id"],
            "cantidad": 4,
            "practica_educativa": True,
            "ubicacion_id": str(ubicacion.id),
        },
        headers=profe_headers,
    )
    assert retiro.status_code == 201, retiro.text
    assert retiro.json()["analisis_destino"] == "Práctica educativa"

    devolucion = client.post(
        MOVIMIENTOS_URL,
        json={
            "tipo_movimiento": "devolucion",
            "devolucion_referencia_id": retiro.json()["id"],
            "cantidad": 2,
            "ubicacion_id": str(ubicacion.id),
        },
        headers=profe_headers,
    )
    assert devolucion.status_code == 201, devolucion.text
    assert devolucion.json()["devolucion_referencia_id"] == retiro.json()["id"]


def test_post_unificado_niega_ingreso_a_roles_menores(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """UCE-LAB-01 exige administrador aunque el cuerpo unificado sea común."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    _, ubicacion, insumo = _base(db)

    response = client.post(
        MOVIMIENTOS_URL,
        json={
            "tipo_movimiento": "ingreso",
            "insumo_id": str(insumo.id),
            "numero_lote": "L-x",
            "fecha_vencimiento": str(HOY + timedelta(days=30)),
            "cantidad": 1,
            "ubicacion_id": str(ubicacion.id),
        },
        headers=_headers(_token(client, bioquimico.correo_electronico)),
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Permisos insuficientes"


def test_post_unificado_campos_faltantes_nombran_su_campo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Los faltantes por tipo responden 400 + campo, nunca el 422 automático."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))

    tipo_malo = client.post(
        MOVIMIENTOS_URL,
        json={"tipo_movimiento": "perdida", "cantidad": 1},
        headers=headers,
    )
    assert tipo_malo.status_code == 400
    assert tipo_malo.json()["campo"] == "tipo_movimiento"

    sin_lote = client.post(
        MOVIMIENTOS_URL,
        json={"tipo_movimiento": "retiro", "cantidad": 1},
        headers=headers,
    )
    assert sin_lote.status_code == 400
    assert sin_lote.json()["campo"] == "lote_id"

    sin_referencia = client.post(
        MOVIMIENTOS_URL,
        json={"tipo_movimiento": "devolucion", "cantidad": 1},
        headers=headers,
    )
    assert sin_referencia.status_code == 400
    assert sin_referencia.json()["campo"] == "devolucion_referencia_id"


def test_listados_traen_las_derivaciones_que_las_pantallas_esperan(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Listado de insumos y feed de alertas comparten forma con el detalle."""
    bioquimico = usuario_factory(roles=("bioquimico",))
    headers = _headers(_token(client, bioquimico.correo_electronico))
    _, ubicacion, insumo = _base(db, umbral=Decimal("99"), dias=30)
    _lote(db, insumo, "L-2", HOY + timedelta(days=5), Decimal("3"))

    listado = client.get(f"{settings.api_v1_prefix}/insumos", headers=headers).json()
    item = listado["items"][0]
    assert item["categoria_nombre"]  # etiqueta para el selector
    assert item["ubicacion_nombre"]
    assert Decimal(item["stock_actual"]) == Decimal("3")
    assert item["lotes"][0]["numero_lote"] == "L-2"
    assert item["lotes"][0]["seleccionable"] is True
    assert item["lote_sugerido"]["numero_lote"] == "L-2"

    alertas = client.get(
        f"{settings.api_v1_prefix}/insumos/alertas", headers=headers
    ).json()
    assert alertas["items"]
    for alerta in alertas["items"]:
        assert alerta["unidad_medida"] == "ml"
        assert alerta["umbral_minimo"] is not None
        assert alerta["dias_alerta_vencimiento"] == 30


def test_reactivacion_por_patch_estado_se_audita(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """Las pantallas reactivan por PATCH estado; la baja sigue siendo /baja."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, _, insumo = _base(db)

    baja = client.post(
        f"{settings.api_v1_prefix}/insumos/{insumo.id}/baja", headers=headers
    )
    assert baja.status_code == 200, baja.text
    assert baja.json()["estado"] == "inactivo"

    reactivacion = client.patch(
        f"{settings.api_v1_prefix}/insumos/{insumo.id}",
        json={"estado": "activo"},
        headers=headers,
    )
    assert reactivacion.status_code == 200, reactivacion.text
    assert reactivacion.json()["estado"] == "activo"

    invalido = client.patch(
        f"{settings.api_v1_prefix}/insumos/{insumo.id}",
        json={"estado": "borrado"},
        headers=headers,
    )
    assert invalido.status_code == 400
    assert invalido.json()["campo"] == "estado"

    acciones = [evento.accion for evento in _auditorias(db, "insumo", insumo.id)]
    assert acciones == ["modificar", "modificar"]


def test_umbrales_responde_el_insumo_completo(
    client: TestClient, db: Session, usuario_factory
) -> None:
    """El diálogo reemplaza la fila del insumo con la respuesta."""
    administrador = usuario_factory(roles=("administrador",))
    headers = _headers(_token(client, administrador.correo_electronico))
    _, _, insumo = _base(db)

    response = client.patch(
        f"{settings.api_v1_prefix}/insumos/{insumo.id}/umbrales",
        json={"umbral_minimo": 7, "dias_alerta_vencimiento": 12},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    cuerpo = response.json()
    assert Decimal(cuerpo["umbral_minimo"]) == Decimal("7")
    assert cuerpo["dias_alerta_vencimiento"] == 12
    assert set(cuerpo) >= {"stock_actual", "lotes", "categoria_nombre"}
