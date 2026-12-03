import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import InsumosView from './InsumosView';
import { setSesion } from './core';
import { restaurarDemo } from '../../data/insumos';
import { jsonRoute, stubFetchRouter } from '../../test/fixtures';

/**
 * Feature 10, fase 1 — pantallas LAB-U01/U02/U12 (UCE-LAB-05, UCE-LAB-17).
 *
 * El módulo se alimenta por el puente A-17: filas reales del backend por
 * encima del dataset demo, deduplicadas por nombre; sin backend, el dataset
 * demo queda intacto. Los vacíos son los literales del nivel 1.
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

const CATEGORIAS = {
  items: [
    { id: '22222222-2222-4222-8222-222222222222', nombre: 'Medios de cultivo', descripcion: 'Medios reales', estado: 'activo' },
  ],
  total: 1, limit: 100, offset: 0,
};

const UBICACIONES = {
  items: [
    { id: '33333333-3333-4333-8333-333333333333', nombre: 'Estante A-3', descripcion: 'Estante', estado: 'activo' },
  ],
  total: 1, limit: 100, offset: 0,
};

const MOVIMIENTOS = {
  items: [
    {
      id: '55555555-5555-4555-8555-555555555555',
      fecha: '2026-12-01T09:15:00',
      tipo_movimiento: 'ingreso',
      cantidad: 350,
      lote_id: '44444444-4444-4444-8444-444444444444',
      numero_lote: 'AS-9501',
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
    },
  ],
  total: 1, limit: 100, offset: 0,
};

const VACIO = { items: [], total: 0, limit: 100, offset: 0 };

/** Router con el contrato A8 respondiendo: modo real. */
function stubBackendLab() {
  return stubFetchRouter({
    '/api/v1/insumos?limit=100&offset=0': jsonRoute({ items: [INSUMO_REAL], total: 1, limit: 100, offset: 0 }),
    '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(CATEGORIAS),
    '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(UBICACIONES),
    '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(MOVIMIENTOS),
    '/api/v1/analisis?limit=100&offset=0': jsonRoute(VACIO),
    '/api/v1/insumos/alertas?limit=20&offset=0': jsonRoute(VACIO),
    '/api/v1/insumos/alertas?limit=5&offset=0': jsonRoute(VACIO),
  });
}

function sesionAdmin() {
  setSesion({ nombre: 'Laura', apellido: 'Benítez', roles: ['administrador'] });
}

beforeEach(() => {
  restaurarDemo();
  sessionStorage.setItem('sigemi.access_token', TOKEN);
});

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe('LAB-U01 · Inventario (UCE-LAB-05)', () => {
  it('hidrata las filas reales por encima del dataset demo, deduplicadas por nombre', async () => {
    stubBackendLab();
    sesionAdmin();
    render(<InsumosView onNavigate={() => undefined} />);

    // La fila real reemplaza a su gemela demo: una sola fila por tabla
    // (el prototipo renderiza móvil y escritorio a la vez: 2 filas en pantalla).
    await screen.findAllByText('KOH 20%');
    const tabla = screen.getByRole('table');
    expect(within(tabla).getAllByText('Agar Sabouraud')).toHaveLength(1);
    // El dataset demo no se pierde (móvil + escritorio).
    expect(screen.getAllByText('KOH 20%').length).toBeGreaterThanOrEqual(1);
    // La categoría resuelta del backend no duplica la del demo en el filtro.
    expect(screen.getAllByRole('option', { name: 'Medios de cultivo' })).toHaveLength(1);
  });

  it('sin backend, el dataset demo queda intacto (puente A-17)', async () => {
    stubFetchRouter({});
    sesionAdmin();
    render(<InsumosView onNavigate={() => undefined} />);

    expect((await screen.findAllByText('Agar Sabouraud')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('KOH 20%').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Guantes nitrilo M').length).toBeGreaterThanOrEqual(1);
  });

  it('el filtro «Solo alertas» deja sólo insumos agotados, bajo umbral o por vencer (A7)', async () => {
    stubFetchRouter({});
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Guantes nitrilo M');
    await user.click(screen.getByLabelText('Solo alertas'));

    // Agotado (HIS, stock 0), bajo mínimo (KOH 120 ≤ 250) y vencido (MSL: 30/09/2026).
    expect(screen.getAllByText('Hisopos estériles').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('KOH 20%').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Medio Sabouraud líquido').length).toBeGreaterThanOrEqual(1);
    // Sin alerta: desaparece.
    expect(screen.queryByText('Guantes nitrilo M')).not.toBeInTheDocument();
  });

  it('los vacíos son los literales del nivel 1 (excepciones paso 2 y 4)', async () => {
    stubFetchRouter({});
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    // Excepción paso 4: filtros sin resultados.
    await screen.findAllByText('Guantes nitrilo M');
    const buscador = screen.getByPlaceholderText('Buscar insumo…');
    await user.type(buscador, 'insumo inexistente');
    expect(await screen.findByText('No se encontraron insumos')).toBeInTheDocument();

    // Excepción paso 2: catálogo vacío.
    await user.clear(buscador);
    await user.click(screen.getByRole('button', { name: 'Vacío' }));
    expect(await screen.findByText('No hay insumos registrados')).toBeInTheDocument();
  });
});

describe('LAB-U02 · Detalle de insumo (UCE-LAB-05 pasos 5-6)', () => {
  it('muestra lotes con estado, movimientos y enlaza la trazabilidad filtrada (S3.4)', async () => {
    stubFetchRouter({});
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Agar Sabouraud');
    await user.click(screen.getAllByText('Agar Sabouraud')[0]);

    // Paso 6: detalle con stock, lotes y estado.
    expect(screen.getAllByText('AS-2401').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Resumen')).toBeInTheDocument();
    expect(screen.getByText('Umbral mínimo')).toBeInTheDocument();

    // El detalle enlaza a LAB-U09 filtrada por el insumo.
    await user.click(screen.getByRole('button', { name: 'Movimientos' }));
    expect(screen.getAllByText('MIC-2026-0042').length).toBeGreaterThanOrEqual(1);
    await user.click(screen.getByRole('button', { name: /Ver trazabilidad completa/ }));
    expect(screen.getByText('Trazabilidad de movimientos')).toBeInTheDocument();
    // La vista arranca en «Cargando»: se espera a que la tabla pinte el retiro del AGS.
    expect(await screen.findByText('15/10/2026 14:02')).toBeInTheDocument();
    // Filtrada por el insumo: sólo sus movimientos (M-0210 dejó el AGS en MIC-2026-0042).
    expect(screen.getAllByText('MIC-2026-0042').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('MIC-2026-0038')).not.toBeInTheDocument();
  });

  it('conserva el detalle entregado: ficha con datos y acciones de administrador', async () => {
    stubFetchRouter({});
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Agar Sabouraud');
    await user.click(screen.getAllByText('Agar Sabouraud')[0]);
    await user.click(screen.getByRole('button', { name: 'Ficha' }));

    expect(screen.getByText('Días de alerta de vencimiento')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '✏ Editar ficha' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '⚙ Configurar umbrales' })).toBeInTheDocument();
  });
});

describe('LAB-U12 · Alertas de stock y vencimiento (UCE-LAB-17, S10)', () => {
  it('deriva las alertas del dataset demo cuando el endpoint no contesta', async () => {
    stubFetchRouter({});
    sesionAdmin();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Guantes nitrilo M');
    await screen.getByRole('button', { name: /🔔 Alertas/ }).click();

    expect((await screen.findAllByText('Hisopos estériles')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Agotado').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Por vencer').length).toBeGreaterThanOrEqual(1);
  });

  it('muestra las alertas reales y navega al detalle del insumo (pasos 4-5)', async () => {
    stubFetchRouter({
      '/api/v1/insumos?limit=100&offset=0': jsonRoute({ items: [INSUMO_REAL], total: 1, limit: 100, offset: 0 }),
      '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/insumos/alertas?limit=20&offset=0': jsonRoute({
        items: [
          {
            tipo: 'vencimiento',
            insumo_id: '11111111-1111-4111-8111-111111111111',
            insumo_nombre: 'Agar Sabouraud',
            unidad_medida: 'g',
            stock_actual: 350,
            umbral_minimo: 200,
            lote_id: '44444444-4444-4444-8444-444444444444',
            numero_lote: 'AS-9501',
            fecha_vencimiento: '2027-01-15',
            dias_alerta_vencimiento: 30,
          },
        ],
        total: 1, limit: 20, offset: 0,
      }),
    });
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Guantes nitrilo M');
    await user.click(screen.getByRole('button', { name: /🔔 Alertas/ }));

    expect((await screen.findAllByText('AS-9501')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Por vencer').length).toBeGreaterThanOrEqual(1);

    // Pasos 4-5: seleccionar una alerta navega al insumo, su stock, lote y vencimiento.
    await user.click(screen.getAllByText('AS-9501')[0]);
    expect(screen.getByText('Resumen')).toBeInTheDocument();
    expect(screen.getAllByText('Agar Sabouraud').length).toBeGreaterThanOrEqual(1);
  });

  it('el vacío es el literal del nivel 1 (excepción paso 2)', async () => {
    stubFetchRouter({
      '/api/v1/insumos?limit=100&offset=0': jsonRoute({ items: [INSUMO_REAL], total: 1, limit: 100, offset: 0 }),
      '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/insumos/alertas?limit=20&offset=0': jsonRoute({ items: [], total: 0, limit: 20, offset: 0 }),
    });
    sesionAdmin();
    const user = userEvent.setup();
    render(<InsumosView onNavigate={() => undefined} />);

    await screen.findAllByText('Guantes nitrilo M');
    await user.click(screen.getByRole('button', { name: /🔔 Alertas/ }));

    expect(await screen.findByText('No hay alertas de stock o vencimiento')).toBeInTheDocument();
  });
});
