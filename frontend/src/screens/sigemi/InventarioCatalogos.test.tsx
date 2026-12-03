import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CatalogoInsumos, CatalogosSimples } from './inventarioCatalogos';
import { setSesion, ToastHost } from './core';
import { invStore, restaurarDemo } from '../../data/insumos';
import { stubFetchRouter } from '../../test/fixtures';

/**
 * Feature 10, fase 1 — LAB-U03/U10/U11 (UCE-LAB-06 y UCE-LAB-12 · RF-17).
 *
 * Mutaciones sólo Administrador; la baja es lógica y conserva los registros.
 * La desactivación de una categoría CON insumos asociados está permitida
 * (excepción paso 6 de UCE-LAB-12): la demo la bloqueaba y la spec no.
 */

beforeEach(() => {
  restaurarDemo();
  sessionStorage.setItem('sigemi.access_token', 'token-catalogos');
});

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

function sesion(roles: string[]) {
  setSesion({ nombre: 'Laura', apellido: 'Benítez', roles });
}

describe('LAB-U03 · Catálogo de insumos (UCE-LAB-06)', () => {
  it('es gestión de Administrador: otro rol no accede', () => {
    stubFetchRouter({});
    sesion(['bioquimico']);
    render(<CatalogoInsumos onNavigate={() => undefined} onBack={() => undefined} onEditar={() => undefined} onCategorias={() => undefined} onUbicaciones={() => undefined} />);

    expect(screen.getByText('No tiene permisos para acceder a esta sección')).toBeInTheDocument();
  });

  it('lista el catálogo con sus acciones y enlaza categorías y ubicaciones', async () => {
    stubFetchRouter({});
    sesion(['administrador']);
    const onEditar = vi.fn();
    const onCategorias = vi.fn();
    const onUbicaciones = vi.fn();
    const user = userEvent.setup();
    render(
      <CatalogoInsumos
        onNavigate={() => undefined}
        onBack={() => undefined}
        onEditar={onEditar}
        onCategorias={onCategorias}
        onUbicaciones={onUbicaciones}
      />,
    );

    expect(screen.getByText('KOH 20%')).toBeInTheDocument();
    expect(screen.getByText('Cubreobjetos 22×22')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Categorías' }));
    expect(onCategorias).toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Ubicaciones' }));
    expect(onUbicaciones).toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: '+ Nuevo insumo' }));
    expect(onEditar).toHaveBeenCalled();
    expect(onEditar.mock.calls[0]).toEqual([]);
  });

  it('desactivar es baja lógica: conserva el insumo con su histórico (S4.4)', async () => {
    stubFetchRouter({});
    sesion(['administrador']);
    const user = userEvent.setup();
    render(
      <>
        <CatalogoInsumos onNavigate={() => undefined} onBack={() => undefined} onEditar={() => undefined} onCategorias={() => undefined} onUbicaciones={() => undefined} />
        <ToastHost />
      </>,
    );

    const tabla = screen.getByRole('table');
    const filaKoh = within(tabla).getAllByText('KOH 20%')[0].closest('tr')!;
    await user.click(within(filaKoh).getByRole('button', { name: '⏻ Desactivar' }));

    // El nombre va dentro de <strong>: se afirma el resto del diálogo y la acción.
    expect(screen.getByText(/No admitirá ingresos, retiros ni devoluciones/)).toBeInTheDocument();
    expect(screen.getByText(/Sus movimientos históricos se conservan/)).toBeInTheDocument();
    await user.click(screen.getAllByRole('button', { name: 'Desactivar' }).at(-1)!);

    expect(await screen.findByText(/KOH 20% desactivado/)).toBeInTheDocument();
    const koh = invStore.get().insumos.find((i) => i.id === 'KOH')!;
    expect(koh.activo).toBe(false);
    expect(invStore.get().movs.some((m) => m.insumoId === 'KOH')).toBe(true);
  });
});

describe('LAB-U10 · Categorías de insumos (UCE-LAB-12, S8)', () => {
  it('permite desactivar una categoría con insumos asociados, conservándolos (excepción paso 6)', async () => {
    stubFetchRouter({});
    sesion(['administrador']);
    const user = userEvent.setup();
    render(
      <>
        <CatalogosSimples kind="categorias" onNavigate={() => undefined} onBack={() => undefined} />
        <ToastHost />
      </>,
    );

    const tabla = screen.getByRole('table');
    const fila = within(tabla).getAllByText('Reactivos')[0].closest('tr')!;
    await user.click(within(fila).getByRole('button', { name: '⏻ Desactivar' }));

    expect(await screen.findByText(/"Reactivos" desactivada\. Los insumos asociados se conservan\./)).toBeInTheDocument();
    expect(invStore.get().categorias.find((c) => c.nombre === 'Reactivos')!.activo).toBe(false);
    // Los insumos asociados siguen en el catálogo con su categoría.
    expect(invStore.get().insumos.find((i) => i.id === 'KOH')!.categoria).toBe('Reactivos');
  });

  it('crea una categoría nueva en el dataset demo sin backend', async () => {
    stubFetchRouter({});
    sesion(['administrador']);
    const user = userEvent.setup();
    render(
      <>
        <CatalogosSimples kind="categorias" onNavigate={() => undefined} onBack={() => undefined} />
        <ToastHost />
      </>,
    );

    await user.click(screen.getByRole('button', { name: '+ Nueva categoría' }));
    await user.type(screen.getByLabelText(/Nombre/), 'Colorantes');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Cambios guardados')).toBeInTheDocument();
    expect(invStore.get().categorias.some((c) => c.nombre === 'Colorantes' && c.activo)).toBe(true);
  });
});

describe('LAB-U11 · Ubicaciones de almacenamiento (RF-17, G4)', () => {
  it('muestra el campo Descripción del nivel 3 y crea una ubicación', async () => {
    stubFetchRouter({});
    sesion(['administrador']);
    const user = userEvent.setup();
    render(
      <>
        <CatalogosSimples kind="ubicaciones" onNavigate={() => undefined} onBack={() => undefined} />
        <ToastHost />
      </>,
    );

    // Nivel 3: `ubicacion_almacenamiento.descripcion` (la demo decía «Tipo»).
    expect(screen.getAllByText('Heladera (2-8 °C)').length).toBeGreaterThanOrEqual(1);

    await user.click(screen.getByRole('button', { name: '+ Nueva ubicación' }));
    await user.type(screen.getByLabelText(/Nombre/), 'Heladera R-3');
    await user.type(screen.getByLabelText(/Descripción/), 'Heladera (2-8 °C)');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Cambios guardados')).toBeInTheDocument();
    expect(invStore.get().ubicaciones.some((x) => x.nombre === 'Heladera R-3' && x.activo)).toBe(true);
  });
});
