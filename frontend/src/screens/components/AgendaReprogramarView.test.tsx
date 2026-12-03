import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgendaReprogramarView } from './AgendaReprogramarView';
import { setSesion } from '../sigemi/core';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';
import type { TurnoAgenda } from '../../api/agenda';
import { cargarAgenda } from '../../data/agenda';

/**
 * REC-U04 · Reprogramar turno (UCE-REC-22 pasos 3-13).
 *
 * One case per pinned rule: the shared availability is consumed from the
 * backend (A15), the third reprogramación requires an Administrador (A18,
 * supuesto aprobado) and an occupied slot is revalidated on confirm (exc
 * paso 7). No motivo (A21).
 */

const HOY = '2026-10-19';
const VENTANA = `/api/v1/agenda?desde=${HOY}&hasta=${HOY}`;
const DISP_URL = `/api/v1/agenda/disponibilidad?desde=${HOY}&hasta=${HOY}`;

let seq = 0;
function real(extra: Partial<TurnoAgenda> = {}): TurnoAgenda {
  seq += 1;
  return {
    id: `77777777-7777-4777-8777-${String(seq).padStart(12, '0')}`,
    fecha_hora: `${HOY}T14:00`,
    estado: 'confirmado',
    paciente_id: '22222222-2222-4222-8222-222222222222',
    paciente_dni: '30.111.222',
    paciente_nombre: 'Real',
    paciente_apellido: 'Pérez',
    paciente_nivel_registro: 'completo',
    tipo_analisis_id: null,
    tipo_analisis_nombre: 'Micosis superficial',
    profesional_id: null,
    serie_id: null,
    reprogramaciones: 0,
    motivo_inasistencia: null,
    ...extra,
  };
}

const FRANJAS = {
  items: [
    { fecha: HOY, hora_inicio: '09:20', hora_fin: '09:50', cupos: 1 },
    { fecha: HOY, hora_inicio: '10:00', hora_fin: '10:30', cupos: 0 },
  ],
};

function sesion(roles: string[]) {
  setSesion({ nombre: 'Ana', apellido: 'García', roles });
}

/** Load the real row through the bridge before mounting the screen. */
async function cargar(turno: TurnoAgenda) {
  stubFetchRouter({ [VENTANA]: jsonRoute({ turnos: [turno], bloqueos: [], periodos: [] }) });
  await cargarAgenda({ desde: HOY, hasta: HOY });
}

function montar(id: string) {
  const nav = vi.fn();
  render(
    <AgendaReprogramarView
      turnoId={id}
      nav={nav as unknown as Parameters<typeof AgendaReprogramarView>[0]['nav']}
    />,
  );
  return nav;
}

beforeEach(() => {
  sessionStorage.setItem('sigemi.access_token', 'token-reprogramar');
  sesion(['bioquimico']);
});

describe('REC-U04 · Reprogramar turno', () => {
  it('muestra el turno en edición con fecha, estado y reprogramaciones (paso 4)', async () => {
    const turno = real();
    await cargar(turno);
    stubFetchRouter({ [DISP_URL]: jsonRoute(FRANJAS) });
    montar(turno.id);

    expect(await screen.findByText('Turno en edición')).toBeInTheDocument();
    expect(screen.getAllByText(/Pérez, Real/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Fecha y hora actual:/)).toHaveTextContent('19/10/2026 · 14:00');
    expect(screen.getByText(/Reprogramaciones:/)).toHaveTextContent('Reprogramaciones: 0');
  });

  it('no pide motivo de reprogramación (A21)', async () => {
    const turno = real();
    await cargar(turno);
    stubFetchRouter({ [DISP_URL]: jsonRoute(FRANJAS) });
    montar(turno.id);
    await screen.findByText('Turno en edición');

    expect(screen.queryByLabelText(/motivo/i)).not.toBeInTheDocument();
  });

  it('confirma la nueva franja contra el endpoint propuesto (paso 8)', async () => {
    const turno = real();
    await cargar(turno);
    const fetchMock = stubFetchRouter({
      [DISP_URL]: jsonRoute(FRANJAS),
      [`/api/v1/turnos/${turno.id}/reprogramar`]: jsonRoute({
        ...turno,
        fecha_hora: `${HOY}T09:20`,
        reprogramaciones: 1,
      }),
    });
    const nav = montar(turno.id);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('option', { name: /09:20–09:50/ }));
    await user.click(screen.getByRole('button', { name: 'Confirmar Reprogramación' }));

    expect(await screen.findByText('Turno reprogramado exitosamente.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === `/api/v1/turnos/${turno.id}/reprogramar`);
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ fecha_hora: `${HOY}T09:20` });
    expect(nav).toHaveBeenCalledWith({ pantalla: 'gestion' });
  });

  it('con 2 reprogramaciones previas, un bioquímico no puede ejecutar (A18, exc paso 4)', async () => {
    const turno = real({ reprogramaciones: 2 });
    await cargar(turno);
    stubFetchRouter({ [DISP_URL]: jsonRoute(FRANJAS) });
    montar(turno.id);
    const user = userEvent.setup();

    await screen.findByText('Turno en edición');
    expect(screen.getByText(/Límite de reprogramaciones alcanzado/i)).toBeInTheDocument();
    expect(screen.getByText(/no puede ejecutar esta acción/i)).toBeInTheDocument();
    await user.click(screen.getByRole('option', { name: /09:20–09:50/ }));

    expect(screen.getByRole('button', { name: 'Confirmar Reprogramación' })).toBeDisabled();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  it('con 2 reprogramaciones previas, un Administrador confirma explícitamente (A18)', async () => {
    sesion(['administrador']);
    const turno = real({ reprogramaciones: 2 });
    await cargar(turno);
    stubFetchRouter({
      [DISP_URL]: jsonRoute(FRANJAS),
      [`/api/v1/turnos/${turno.id}/reprogramar`]: jsonRoute({
        ...turno,
        fecha_hora: `${HOY}T09:20`,
        reprogramaciones: 3,
      }),
    });
    montar(turno.id);
    const user = userEvent.setup();

    await screen.findByText('Turno en edición');
    await user.click(screen.getByRole('option', { name: /09:20–09:50/ }));
    const confirmar = screen.getByRole('button', { name: 'Confirmar Reprogramación' });
    expect(confirmar).toBeDisabled();

    await user.click(screen.getByRole('checkbox', { name: /Confirmo la reprogramación como Administrador/i }));
    expect(confirmar).toBeEnabled();
    await user.click(confirmar);

    expect(await screen.findByText('Turno reprogramado exitosamente.')).toBeInTheDocument();
  });

  it('una nueva franja ocupada avisa y pide una nueva selección (exc paso 7)', async () => {
    const turno = real();
    await cargar(turno);
    const fetchMock = stubFetchRouter({
      [DISP_URL]: jsonRoute(FRANJAS),
      [`/api/v1/turnos/${turno.id}/reprogramar`]: jsonResponse(
        { detail: 'El horario seleccionado ya no está disponible', campo: 'fecha_hora' },
        400,
      ),
    });
    const nav = montar(turno.id);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('option', { name: /09:20–09:50/ }));
    await user.click(screen.getByRole('button', { name: 'Confirmar Reprogramación' }));

    expect(await screen.findByText(/El horario seleccionado ya no está disponible/i)).toBeInTheDocument();
    // The availability was re-requested and the stale selection is dropped.
    expect(fetchMock.mock.calls.filter(([url]) => url === DISP_URL).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole('button', { name: 'Confirmar Reprogramación' })).toBeDisabled();
    expect(nav).not.toHaveBeenCalled();
  });

  it('un turno inexistente muestra el vacío y vuelve a la agenda', async () => {
    const nav = montar('00000000-0000-4000-8000-000000000000');
    const user = userEvent.setup();

    expect(await screen.findByText('No se encontró el turno')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Volver a la agenda' }));
    expect(nav).toHaveBeenCalledWith({ pantalla: 'gestion' });
  });
});
