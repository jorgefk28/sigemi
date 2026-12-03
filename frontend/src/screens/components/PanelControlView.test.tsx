import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PanelControlView from './PanelControlView';
import { restaurarDemo } from '../../data/insumos';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';

/**
 * Feature 10, costura REP-U02 — tarjeta «Alertas de stock» del Panel de
 * Control (RF-09, S10). Alimenta la tarjeta con el mismo puente que LAB-U12:
 * filas reales de `GET /insumos/alertas`, alertas derivadas del dataset demo
 * cuando el endpoint no contesta, y «Sin datos disponibles» cuando responde
 * vacío (UCE-REP-02 excepción paso 2).
 */

beforeEach(() => {
  restaurarDemo();
  sessionStorage.setItem('sigemi.access_token', 'token-panel');
});

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

const ALERTA_REAL = {
  tipo: 'stock' as const,
  insumo_id: '11111111-1111-4111-8111-111111111111',
  insumo_nombre: 'Agar Sabouraud',
  unidad_medida: 'g',
  stock_actual: 120,
  umbral_minimo: 200,
  lote_id: null,
  numero_lote: null,
  fecha_vencimiento: null,
  dias_alerta_vencimiento: 30,
};

function renderPanel(onNavigate = () => undefined) {
  return render(<PanelControlView analisis={[]} onNavigate={onNavigate} />);
}

describe('REP-U02 · Tarjeta «Alertas de stock»', () => {
  it('conserva el resto del panel entregado (las demás tarjetas siguen ahí)', async () => {
    stubFetchRouter({});
    renderPanel();

    expect(screen.getByText('Turnos de hoy')).toBeInTheDocument();
    expect(screen.getByText('Carga de trabajo')).toBeInTheDocument();
    expect(screen.getByText('Próximos turnos')).toBeInTheDocument();
    expect(screen.getByText('Indicadores de agenda')).toBeInTheDocument();
    // La tarjeta ya no está hard-codeada: espera al puente.
    expect(await screen.findByText('Hisopos estériles')).toBeInTheDocument();
  });

  it('sin backend deriva las alertas del dataset demo (puente A-17)', async () => {
    stubFetchRouter({});
    renderPanel();

    // HIS agotado (stock 0) y KOH bajo mínimo (120 ≤ 250).
    expect(await screen.findByText('Hisopos estériles')).toBeInTheDocument();
    expect(screen.getByText('KOH 20%')).toBeInTheDocument();
    expect(screen.getAllByText('Agotado').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Bajo mínimo').length).toBeGreaterThanOrEqual(1);
    // Un lote vencido alerta con más razón (S10.1: la fecha está dentro de la ventana).
    expect(screen.getAllByText('Vencido').length).toBeGreaterThanOrEqual(1);
  });

  it('muestra las alertas reales del endpoint cuando responde', async () => {
    stubFetchRouter({
      '/api/v1/insumos/alertas?limit=5&offset=0': jsonRoute({ items: [ALERTA_REAL], total: 1, limit: 5, offset: 0 }),
    });
    renderPanel();

    expect(await screen.findByText('Agar Sabouraud')).toBeInTheDocument();
    expect(screen.getAllByText('Bajo mínimo').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/120 \/ mín\. 200 g/)).toBeInTheDocument();
    // La fila hard-codeada de la demo ya no existe.
    expect(screen.queryByText('Cloranfenicol 50 mg')).not.toBeInTheDocument();
  });

  it('el vacío del endpoint muestra «Sin datos disponibles» (UCE-REP-02 exc. paso 2)', async () => {
    stubFetchRouter({
      '/api/v1/insumos/alertas?limit=5&offset=0': jsonResponse({ items: [], total: 0, limit: 5, offset: 0 }),
    });
    renderPanel();

    expect(await screen.findByText('Sin datos disponibles')).toBeInTheDocument();
    expect(screen.getByText('No hay alertas de stock o vencimiento.')).toBeInTheDocument();
  });

  it('el pie navega al módulo de Insumos', async () => {
    stubFetchRouter({});
    const onNavigate = vi.fn();
    renderPanel(onNavigate);
    await screen.findByText('Hisopos estériles');

    await userEvent.click(screen.getByRole('button', { name: /Ir a Insumos/ }));
    expect(onNavigate).toHaveBeenCalledWith('Insumos y Stock');
  });
});
