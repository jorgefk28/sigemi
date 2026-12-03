import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Ingreso, InsumoForm, Retiro, Devolucion, Umbrales } from './inventarioForms';
import { ToastHost } from './core';
import { hidratarInventario, invStore, restaurarDemo, type Mov } from '../../data/insumos';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';

/**
 * Feature 10, fase 1 — formularios P3 (LAB-U04/U05/U06/U07/U08).
 *
 * Reglas cubiertas:
 * - UCE-LAB-01 (S1): campos del paso 2, duplicado de lote por A2/D2c.
 * - UCE-LAB-02 (S2/A3): un único lote sugerido FEFO; los lotes vencidos no
 *   son seleccionables (D2b); la suficiencia se valida contra el lote.
 * - UCE-LAB-09 (S7): saldo devolvible y «Vencido — no utilizable» derivado.
 * - UCE-LAB-06 (S4) y UCE-LAB-08 (S6): unicidad de nombre y umbrales > 0.
 */

const TOKEN = 'token-insumos';

const INSUMO_REAL = {
  id: '11111111-1111-4111-8111-111111111111',
  nombre: 'Agar Sabouraud',
  descripcion: 'Medio de cultivo real',
  unidad_medida: 'g',
  categoria_id: '22222222-2222-4222-8222-222222222222',
  categoria_nombre: 'Medios de cultivo',
  ubicacion_id: '33333333-3333-4333-8333-333333333333',
  ubicacion_nombre: 'Estante A-3',
  umbral_minimo: 200,
  dias_alerta_vencimiento: 30,
  estado: 'activo',
  fecha_creacion: '2026-10-01T10:00:00',
  stock_actual: 350,
  lotes: [
    {
      id: '44444444-4444-4444-8444-444444444444',
      numero_lote: 'AS-9501',
      fecha_ingreso: '2026-11-20',
      fecha_vencimiento: '2027-06-30',
      cantidad_inicial: 350,
      cantidad_actual: 350,
      estado: 'activo',
    },
  ],
};

const VACIO = { items: [], total: 0, limit: 100, offset: 0 };

/** GETs del contrato A8 respondiendo: el puente entra en modo real. */
function stubGetsLab(extra: Record<string, ReturnType<typeof jsonResponse> | ReturnType<typeof jsonRoute>> = {}) {
  return stubFetchRouter({
    '/api/v1/insumos?limit=100&offset=0': jsonRoute({ items: [INSUMO_REAL], total: 1, limit: 100, offset: 0 }),
    '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(VACIO),
    '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(VACIO),
    '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(VACIO),
    '/api/v1/analisis?limit=100&offset=0': jsonRoute({
      items: [
        {
          id: '99999999-9999-4999-8999-999999999999',
          tipo_analisis_nombre: 'Micosis ungueal',
          paciente_apellido: 'Ramírez',
          paciente_nombre: 'Claudia B.',
          paciente_dni: '30.111.111',
        },
      ],
      total: 1, limit: 100, offset: 0,
    }),
    ...extra,
  });
}

const MOVIMIENTO_INGRESO = {
  id: '55555555-5555-4555-8555-555555555555',
  fecha: '2026-12-03T09:15:00',
  tipo_movimiento: 'ingreso',
  cantidad: 100,
  lote_id: '44444444-4444-4444-8444-444444444444',
  numero_lote: 'AS-9902',
  insumo_id: '11111111-1111-4111-8111-111111111111',
  insumo_nombre: 'Agar Sabouraud',
  unidad_medida: 'g',
  usuario_id: '66666666-6666-4666-8666-666666666666',
  usuario_nombre: 'Benítez, Laura',
  ubicacion_id: '33333333-3333-4333-8333-333333333333',
  ubicacion_nombre: 'Estante A-3',
  analisis_id: null,
  analisis_destino: null,
  practica_educativa: false,
  devolucion_referencia_id: null,
};

function loteDe(insumoId: string, codigo: string) {
  const i = invStore.get().insumos.find((x) => x.id === insumoId)!;
  return i.lotes.find((l) => l.codigo === codigo)!;
}

beforeEach(() => {
  restaurarDemo();
  sessionStorage.setItem('sigemi.access_token', TOKEN);
});

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

/* ─── LAB-U06 · Registrar ingreso (UCE-LAB-01, S1) ───────── */

describe('LAB-U06 · Registrar ingreso', () => {
  it('pide los campos del paso 2 y rechaza el alta incompleta', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Ingreso onClose={() => undefined} onDone={() => undefined} onCrearInsumo={() => undefined} />);

    await user.click(screen.getByRole('button', { name: 'Registrar ingreso →' }));

    expect(screen.getByText('Seleccione un insumo.')).toBeInTheDocument();
    expect(screen.getByText('Ingrese el número de lote.')).toBeInTheDocument();
    expect(screen.getByText('Ingrese la fecha de vencimiento.')).toBeInTheDocument();
    expect(screen.getByText('La cantidad debe ser mayor a 0.')).toBeInTheDocument();
  });

  it('rechaza el lote duplicado con otro vencimiento y avisa la suma cuando coincide (A2/D2c)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Ingreso preId="KOH" onClose={() => undefined} onDone={() => undefined} onCrearInsumo={() => undefined} />);

    const lote = screen.getByPlaceholderText('Ej.: AS-2410');
    await user.type(lote, 'KO-2603');
    // KO-2603 vence 31/03/2027: otro vencimiento se rechaza.
    await user.type(screen.getByLabelText(/Fecha de vencimiento/, { selector: 'input[type="date"]' }), '2028-01-01');
    await user.click(screen.getByRole('button', { name: 'Registrar ingreso →' }));
    expect(
      screen.getByText('Ya existe un lote con ese número para este insumo con otro vencimiento.'),
    ).toBeInTheDocument();

    // Con el mismo vencimiento, la cantidad se suma al lote existente.
    await user.clear(screen.getByLabelText(/Fecha de vencimiento/, { selector: 'input[type="date"]' }));
    await user.type(screen.getByLabelText(/Fecha de vencimiento/, { selector: 'input[type="date"]' }), '2027-03-31');
    expect(screen.getByText(/la cantidad se sumará al lote existente/)).toBeInTheDocument();
  });

  it('sin backend registra el ingreso en el dataset demo y suma al lote existente (A2)', async () => {
    stubFetchRouter({});
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <Ingreso preId="KOH" onClose={() => undefined} onDone={onDone} onCrearInsumo={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.type(screen.getByPlaceholderText('Ej.: AS-2410'), 'KO-2603');
    await user.type(screen.getByLabelText(/Fecha de vencimiento/, { selector: 'input[type="date"]' }), '2027-03-31');
    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '100');
    await user.click(screen.getByRole('button', { name: 'Registrar ingreso →' }));

    expect(await screen.findByText(/Ingreso registrado: \+100 ml de KOH 20%/)).toBeInTheDocument();
    expect(onDone).toHaveBeenCalledWith('KOH');
    // A2: mismo vencimiento ⇒ suma sobre el lote existente, sin fila nueva.
    const lote = loteDe('KOH', 'KO-2603');
    expect(lote.actual).toBe(220);
    expect(invStore.get().insumos.find((i) => i.id === 'KOH')!.lotes).toHaveLength(1);
  });

  it('con backend envía el contrato del movimiento y rehidrata', async () => {
    const mock = stubGetsLab({ '/api/v1/movimientos-inventario': jsonRoute(MOVIMIENTO_INGRESO) });
    await hidratarInventario();
    const insumo = invStore.get().insumos.find((i) => i.nombre === 'Agar Sabouraud')!;
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <Ingreso preId={insumo.id} onClose={() => undefined} onDone={onDone} onCrearInsumo={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.type(screen.getByPlaceholderText('Ej.: AS-2410'), 'AS-9902');
    await user.type(screen.getByLabelText(/Fecha de vencimiento/, { selector: 'input[type="date"]' }), '2027-09-30');
    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '100');
    await user.click(screen.getByRole('button', { name: 'Registrar ingreso →' }));

    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const llamada = mock.mock.calls.find(([url]) => url === '/api/v1/movimientos-inventario');
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({
      tipo_movimiento: 'ingreso',
      insumo_id: insumo.id,
      numero_lote: 'AS-9902',
      fecha_vencimiento: '2027-09-30',
      cantidad: 100,
      ubicacion_id: '33333333-3333-4333-8333-333333333333',
    });
    expect((init?.headers as Record<string, string>).Authorization).toBe(`Bearer ${TOKEN}`);
  });
});

/* ─── LAB-U07 · Registrar retiro (UCE-LAB-02, S2/A3) ────── */

describe('LAB-U07 · Registrar retiro', () => {
  it('sugiere el lote FEFO y no ofrece lotes vencidos ni insumos sin stock (D2b)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Retiro onClose={() => undefined} onDone={() => undefined} />);

    // MSL: su único lote está vencido ⇒ el insumo no llega al selector.
    const insumos = screen.getAllByRole('combobox')[0];
    const nombres = [...insumos.querySelectorAll('option')].map((o) => o.textContent);
    expect(nombres.some((n) => n?.includes('Medio Sabouraud líquido'))).toBe(false);
    expect(nombres.some((n) => n?.includes('Agar Sabouraud'))).toBe(true);

    await user.selectOptions(insumos, 'AGS');
    const loteSelect = screen.getAllByRole('combobox')[1];
    const lotes = [...loteSelect.querySelectorAll('option')].map((o) => o.textContent);
    // FEFO primero: AS-2401 vence 15/01/2027, antes que AS-2402 (12/12/2027).
    expect(lotes[1]).toContain('✓ sugerido · AS-2401');
    expect(lotes.find((l) => l?.includes('AS-2402'))).not.toContain('✓ sugerido');
  });

  it('valida la suficiencia contra el lote seleccionado, no contra el stock total (A3)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Retiro preId="AGS" onClose={() => undefined} onDone={() => undefined} />);

    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '999');
    expect(
      screen.getByText('La cantidad supera el stock del lote seleccionado (350 g).'),
    ).toBeInTheDocument();
  });

  it('sin backend registra el retiro trazable y descuenta el lote sugerido', async () => {
    stubFetchRouter({});
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <Retiro preId="AGS" onClose={() => undefined} onDone={onDone} />
        <ToastHost />
      </>,
    );

    await user.selectOptions(screen.getByLabelText(/Análisis asociado/), 'MIC-2026-0042');
    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '100');
    await user.click(screen.getByRole('button', { name: 'Registrar retiro →' }));

    expect(await screen.findByText(/Retiro registrado: −100 g de Agar Sabouraud/)).toBeInTheDocument();
    expect(onDone).toHaveBeenCalledWith('AGS');
    expect(loteDe('AGS', 'AS-2401').actual).toBe(250);
    const mov = invStore.get().movs[0];
    expect(mov.tipo).toBe('Retiro');
    expect(mov.alloc).toEqual([{ codigo: 'AS-2401', cant: 100 }]);
  });

  it('con backend envía un único lote y el análisis asociado (A3, S2.6)', async () => {
    const mock = stubGetsLab();
    await hidratarInventario();
    const insumo = invStore.get().insumos.find((i) => i.nombre === 'Agar Sabouraud')!;
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <Retiro preId={insumo.id} onClose={() => undefined} onDone={onDone} />
        <ToastHost />
      </>,
    );

    // El selector se alimenta de `GET /analisis` (S2.6): esperar a que llegue.
    await screen.findByRole('option', { name: /Ramírez, Claudia B\./ });
    await user.selectOptions(
      screen.getByLabelText(/Análisis asociado/),
      '99999999-9999-4999-8999-999999999999',
    );
    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '100');
    await user.click(screen.getByRole('button', { name: 'Registrar retiro →' }));

    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const llamada = mock.mock.calls.find(([url]) => url === '/api/v1/movimientos-inventario');
    expect(llamada).toBeDefined();
    const body = JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body));
    expect(body).toEqual({
      tipo_movimiento: 'retiro',
      lote_id: '44444444-4444-4444-8444-444444444444',
      cantidad: 100,
      analisis_id: '99999999-9999-4999-8999-999999999999',
      ubicacion_id: '33333333-3333-4333-8333-333333333333',
    });
  });

  it('el destino práctica educativa viaja como booleano, sin selector (nivel 3, decisión L466)', async () => {
    stubFetchRouter({});
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <Retiro preId="AGS" onClose={() => undefined} onDone={onDone} />
        <ToastHost />
      </>,
    );

    await user.click(screen.getByText('Práctica educativa'));
    await user.type(screen.getByLabelText(/Cantidad/, { selector: 'input' }), '50');
    await user.click(screen.getByRole('button', { name: 'Registrar retiro →' }));

    expect(await screen.findByText(/Retiro registrado: −50 g de Agar Sabouraud/)).toBeInTheDocument();
    const mov = invStore.get().movs[0];
    expect(mov.destino).toBe('Práctica educativa');
  });
});

/* ─── LAB-U08 · Registrar devolución (UCE-LAB-09, S7) ────── */

describe('LAB-U08 · Registrar devolución', () => {
  it('lista retiros con saldo y rechaza devolver más de lo retirado pendiente', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Devolucion preId="AGS" onClose={() => undefined} />);

    // M-0182 retiró 60 y ya devolvió 20 ⇒ pendiente 40 (la fila se selecciona por su radio).
    await user.click(screen.getAllByRole('radio')[1]);
    expect(screen.getByText(/Máx\. 40 g/)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Cantidad a devolver/, { selector: 'input' }), '50');
    expect(screen.getByText(/No puede superar lo retirado pendiente \(40 g\)/)).toBeInTheDocument();
  });

  it('registra la devolución vinculada al retiro original (S7.4)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(
      <>
        <Devolucion preId="AGS" onClose={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.click(screen.getAllByRole('radio')[1]);
    await user.type(screen.getByLabelText(/Cantidad a devolver/, { selector: 'input' }), '40');
    await user.click(screen.getByRole('button', { name: 'Registrar devolución →' }));

    expect(await screen.findByText(/Devolución registrada: 40 g de Agar Sabouraud/)).toBeInTheDocument();
    const movs = invStore.get().movs;
    expect(movs[0].tipo).toBe('Devolución');
    expect(movs[0].destino).toContain('Ret. M-0182 · Utilizable');
    const original = movs.find((m) => m.id === 'M-0182')!;
    expect(original.devuelto).toBe(60);
    expect(loteDe('AGS', 'AS-2401').actual).toBe(390);
  });

  it('lote vencido: la devolución se registra como «Vencido — no utilizable» (A1/D2b)', async () => {
    stubFetchRouter({});
    // Retiro sobre el lote vencido de MSL (ML-2603 venció el 30/09/2026).
    const retiroVencido: Mov = {
      id: 'M-9001', insumoId: 'MSL', fecha: '18/10/2026', hora: '09:00', tipo: 'Retiro',
      cantidad: 100, alloc: [{ codigo: 'ML-2603', cant: 100 }], destino: 'Práctica 4',
      usuario: 'Sosa, Martín', devuelto: 0,
    };
    invStore.set((s) => ({ ...s, movs: [retiroVencido, ...s.movs] }));
    const user = userEvent.setup();
    render(
      <>
        <Devolucion preId="MSL" onClose={() => undefined} />
        <ToastHost />
      </>,
    );

    expect(screen.getByText(/El lote ML-2603 está vencido/)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Cantidad a devolver/, { selector: 'input' }), '100');
    await user.click(screen.getByRole('button', { name: 'Registrar devolución →' }));

    expect(await screen.findByText(/Devolución registrada: 100 ml de Medio Sabouraud líquido/)).toBeInTheDocument();
    expect(invStore.get().movs[0].destino).toContain('Vencido — no utilizable');
  });
});

/* ─── LAB-U04 · Formulario de insumo (UCE-LAB-06, S4) ───── */

describe('LAB-U04 · Formulario de insumo', () => {
  it('rechaza el nombre duplicado (excepción paso 5) y los campos vacíos', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<InsumoForm onClose={() => undefined} />);

    await user.type(screen.getByLabelText(/Nombre/, { selector: 'input' }), 'KOH 20%');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(screen.getByText('Ya existe un insumo con ese nombre.')).toBeInTheDocument();
    expect(screen.getByText('Seleccione la categoría.')).toBeInTheDocument();
    expect(screen.getByText('Seleccione la ubicación.')).toBeInTheDocument();
  });

  it('sin backend crea el insumo en el dataset demo con los umbrales por defecto', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(
      <>
        <InsumoForm onClose={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.type(screen.getByLabelText(/Nombre/, { selector: 'input' }), 'Calcoflúor blanco');
    const selects = screen.getAllByRole('combobox');
    await user.selectOptions(selects[0], 'Reactivos');
    await user.selectOptions(selects[2], 'Estante A-1');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Insumo creado')).toBeInTheDocument();
    const creado = invStore.get().insumos.find((i) => i.nombre === 'Calcoflúor blanco');
    expect(creado?.umbral).toBe(1);
    expect(creado?.dias).toBe(30);
  });

  it('con backend materializa la categoría del demo y crea el insumo (patrón pacientes)', async () => {
    const mock = stubFetchRouter({
      '/api/v1/insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/categorias-insumos': jsonRoute({
        id: 'aaaaaaa1-0000-4000-8000-000000000001',
        nombre: 'Reactivos',
        descripcion: '',
        estado: 'activo',
      }),
      '/api/v1/ubicaciones-almacenamiento': jsonRoute({
        id: 'aaaaaaa1-0000-4000-8000-000000000002',
        nombre: 'Estante A-1',
        descripcion: '',
        estado: 'activo',
      }),
      '/api/v1/insumos': jsonRoute({
        id: 'aaaaaaa1-0000-4000-8000-000000000003',
        nombre: 'Calcoflúor blanco',
        descripcion: '',
        unidad_medida: 'g',
        categoria_id: 'aaaaaaa1-0000-4000-8000-000000000001',
        categoria_nombre: 'Reactivos',
        ubicacion_id: 'aaaaaaa1-0000-4000-8000-000000000002',
        ubicacion_nombre: 'Estante A-1',
        umbral_minimo: 1,
        dias_alerta_vencimiento: 30,
        estado: 'activo',
        fecha_creacion: '2026-12-03T10:00:00',
        stock_actual: 0,
        lotes: [],
      }),
    });
    await hidratarInventario();
    const user = userEvent.setup();
    render(
      <>
        <InsumoForm onClose={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.type(screen.getByLabelText(/Nombre/, { selector: 'input' }), 'Calcoflúor blanco');
    const selects = screen.getAllByRole('combobox');
    await user.selectOptions(selects[0], 'Reactivos');
    await user.selectOptions(selects[2], 'Estante A-1');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Insumo creado')).toBeInTheDocument();
    const llamada = mock.mock.calls.find(([url]) => url === '/api/v1/insumos');
    expect(llamada).toBeDefined();
    const body = JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body));
    expect(body.nombre).toBe('Calcoflúor blanco');
    expect(body.categoria_id).toBe('aaaaaaa1-0000-4000-8000-000000000001');
    expect(body.ubicacion_id).toBe('aaaaaaa1-0000-4000-8000-000000000002');
  });
});

/* ─── LAB-U05 · Umbrales de alerta (UCE-LAB-08, S6) ─────── */

describe('LAB-U05 · Umbrales de alerta', () => {
  it('valida valores mayores a cero (paso 4)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<Umbrales id="KOH" onClose={() => undefined} />);

    await user.clear(screen.getByLabelText(/Stock mínimo de alerta/, { selector: 'input' }));
    await user.type(screen.getByLabelText(/Stock mínimo de alerta/, { selector: 'input' }), '0');
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }));

    expect(screen.getByText('Debe ser un número mayor a 0.')).toBeInTheDocument();
  });

  it('con backend envía el PATCH de umbrales del contrato A8 (S6)', async () => {
    const mock = stubGetsLab({
      [`/api/v1/insumos/${INSUMO_REAL.id}/umbrales`]: jsonRoute({ ...INSUMO_REAL, umbral_minimo: 300, dias_alerta_vencimiento: 45 }),
    });
    await hidratarInventario();
    const insumo = invStore.get().insumos.find((i) => i.nombre === 'Agar Sabouraud')!;
    const user = userEvent.setup();
    render(
      <>
        <Umbrales id={insumo.id} onClose={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.clear(screen.getByLabelText(/Stock mínimo de alerta/, { selector: 'input' }));
    await user.type(screen.getByLabelText(/Stock mínimo de alerta/, { selector: 'input' }), '300');
    await user.clear(screen.getByLabelText(/Días de anticipación/, { selector: 'input' }));
    await user.type(screen.getByLabelText(/Días de anticipación/, { selector: 'input' }), '45');
    await user.click(screen.getByRole('button', { name: 'Guardar cambios' }));

    expect(await screen.findByText('Umbrales actualizados. Las alertas se recalcularon.')).toBeInTheDocument();
    const llamada = mock.mock.calls.find(([url]) => url === `/api/v1/insumos/${insumo.id}/umbrales`);
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({ umbral_minimo: 300, dias_alerta_vencimiento: 45 });
  });
});
