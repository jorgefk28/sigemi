import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { TrazabilidadMovimientos } from './inventarioTrazabilidad';
import { ToastHost } from './core';
import { hidratarInventario, restaurarDemo } from '../../data/insumos';
import { jsonRoute, stubFetchRouter } from '../../test/fixtures';

/**
 * Feature 10, fase 1 — LAB-U09 · Trazabilidad de movimientos (UCE-LAB-07, S5).
 *
 * Tabla cronológica filtrable por insumo, tipo, usuario y rango de fechas;
 * rango inválido ⇒ la consulta se rechaza (excepción paso 2); la exportación
 * CSV del resultado visible no persiste ningún reporte (asunción A9).
 */

const TOKEN = 'token-trazabilidad';
const VACIO = { items: [], total: 0, limit: 100, offset: 0 };

const crearObjetoOriginal = URL.createObjectURL;
const revocarOriginal = URL.revokeObjectURL;

beforeAll(() => {
  // jsdom no implementa createObjectURL/revokeObjectURL; la exportación los usa.
  URL.createObjectURL = () => 'blob:movimientos';
  URL.revokeObjectURL = () => undefined;
});

afterAll(() => {
  if (crearObjetoOriginal) URL.createObjectURL = crearObjetoOriginal;
  URL.revokeObjectURL = revocarOriginal;
});

beforeEach(() => {
  restaurarDemo();
  sessionStorage.setItem('sigemi.access_token', TOKEN);
});

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe('LAB-U09 · Trazabilidad de movimientos', () => {
  it('muestra la tabla cronológica con las columnas de la postcondición', async () => {
    stubFetchRouter({});
    render(<TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} />);

    // Postcondición: fecha, tipo, usuario, cantidad, lote y destino.
    expect(await screen.findByText('18/10/2026 11:02')).toBeInTheDocument();
    expect(screen.getAllByText('Guantes nitrilo M').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('AS-2401').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Práctica 3')).toBeInTheDocument();
    expect(screen.getAllByText('Sosa, Martín').length).toBeGreaterThanOrEqual(1);
    // La devolución referencia al retiro original (S5.3).
    expect(screen.getByText(/Ret\. M-0182 · Utilizable/)).toBeInTheDocument();
  });

  it('rechaza el rango de fechas inválido (excepción paso 2)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} />);

    await screen.findByText('18/10/2026 11:02');
    await user.type(screen.getByLabelText(/Desde/), '2026-10-19');
    await user.type(screen.getByLabelText(/Hasta/), '2026-10-01');

    expect(screen.getByText('La fecha desde no puede ser posterior a la hasta.')).toBeInTheDocument();
    expect(screen.getByText(/No se encontraron movimientos con los criterios ingresados/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '⬇ Exportar CSV' })).toBeDisabled();
  });

  it('filtra por insumo y por tipo de movimiento (comentarios UC-LAB-07)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(<TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} />);

    await screen.findByText('18/10/2026 11:02');
    const selects = screen.getAllByRole('combobox');
    await user.selectOptions(selects[0], 'AGS');
    await user.selectOptions(selects[1], 'Retiro');

    expect(screen.getByText('15/10/2026 14:02')).toBeInTheDocument();
    expect(screen.queryByText('18/10/2026 11:02')).not.toBeInTheDocument();
    expect(screen.queryByText(/Ret\. M-0182/)).not.toBeInTheDocument();
  });

  it('exporta el resultado visible en CSV sin persistir reporte (A9)', async () => {
    stubFetchRouter({});
    const user = userEvent.setup();
    render(
      <>
        <TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} />
        <ToastHost />
      </>,
    );

    await screen.findByText('18/10/2026 11:02');
    await user.click(screen.getByRole('button', { name: '⬇ Exportar CSV' }));

    expect(await screen.findByText('Se exportaron 7 movimientos.')).toBeInTheDocument();
  });

  it('con backend usa el endpoint de exportación del contrato A8', async () => {
    const mock = stubFetchRouter({
      '/api/v1/insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/categorias-insumos?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/ubicaciones-almacenamiento?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/movimientos-inventario?limit=100&offset=0': jsonRoute(VACIO),
      '/api/v1/movimientos-inventario/exportar': () =>
        Promise.resolve(new Response('fecha;tipo;cantidad\n', { status: 200, headers: { 'Content-Type': 'text/csv' } })),
    });
    await hidratarInventario();
    const user = userEvent.setup();
    render(
      <>
        <TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} />
        <ToastHost />
      </>,
    );

    await screen.findByText('18/10/2026 11:02');
    await user.click(screen.getByRole('button', { name: '⬇ Exportar CSV' }));

    expect(await screen.findByText(/movimientos\./)).toBeInTheDocument();
    const llamada = mock.mock.calls.find(([url]) => url === '/api/v1/movimientos-inventario/exportar');
    expect(llamada).toBeDefined();
    expect((llamada?.[1] as RequestInit | undefined)?.headers).toMatchObject({ Authorization: `Bearer ${TOKEN}` });
  });
});

describe('LAB-U09 · enlace desde el detalle (S3.4)', () => {
  it('recibe el insumo prefiltrado', async () => {
    stubFetchRouter({});
    render(<TrazabilidadMovimientos onNavigate={() => undefined} onBack={() => undefined} insumoId="AGS" />);

    const tabla = await screen.findByRole('table');
    expect(within(tabla).getAllByText('Agar Sabouraud').length).toBeGreaterThanOrEqual(1);
    // Los selectores siempre listan todos los insumos: el filtro se afirma en la tabla.
    expect(within(tabla).queryByText('Guantes nitrilo M')).not.toBeInTheDocument();
    expect(within(tabla).queryByText('KOH 20%')).not.toBeInTheDocument();
  });
});
