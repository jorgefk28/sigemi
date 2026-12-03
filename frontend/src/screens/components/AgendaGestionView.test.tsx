import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgendaGestionView } from './AgendaGestionView';
import { setSesion } from '../sigemi/core';
import { jsonRoute, stubFetchRouter } from '../../test/fixtures';
import type { TurnoAgenda } from '../../api/agenda';
import { cargarAgenda, obtenerTurno, reiniciarAgenda } from '../../data/agenda';
import type { AgendaNav } from './agendaNav';

/**
 * REC-U01 · Gestión de Agenda (spec «Paso 3 (cerrado)» del feature doc).
 *
 * One case per pinned rule: A-17 bridge (real rows above the demo), REC-06
 * filters, R2 role gating, REC-15 attendance (with the incomplete-record
 * stop), REC-21 cancellation with the <24 h double confirm, REC-08/A17
 * blocking and REC-27 unblocking.
 */

const HOY = '2026-10-19';
const VENTANA = `/api/v1/agenda?desde=${HOY}&hasta=${HOY}`;
const VACIA = { turnos: [], bloqueos: [], periodos: [] };

let seq = 0;
function turnoReal(extra: Partial<TurnoAgenda> = {}): TurnoAgenda {
  seq += 1;
  return {
    id: `11111111-1111-4111-8111-${String(seq).padStart(12, '0')}`,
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

function sesion(roles: string[]) {
  setSesion({ nombre: 'Ana', apellido: 'García', roles });
}

const navPorDefecto: AgendaNav = vi.fn() as unknown as AgendaNav;

function montar(nav: AgendaNav = navPorDefecto) {
  return { nav, ...render(<AgendaGestionView nav={nav} />) };
}

beforeEach(() => {
  sessionStorage.setItem('sigemi.access_token', 'token-agenda');
  sesion(['administrador']);
  reiniciarAgenda();
});

describe('REC-U01 · Gestión de Agenda', () => {
  it('muestra la grilla del día con las acciones de administrador', async () => {
    stubFetchRouter({ [VENTANA]: jsonRoute(VACIA) });

    montar();

    expect(await screen.findByText('Gestión de Agenda')).toBeInTheDocument();
    // Demo rows survive an empty backend answer (A-16).
    expect(screen.getByText(/Gómez Torres, Luis A\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Nuevo Turno' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bloquear Día/Franja' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Configuración' })).toBeInTheDocument();
  });

  it('antepone las filas reales del backend por encima del demo (A-17)', async () => {
    const real = turnoReal();
    const fetchMock = stubFetchRouter({ [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }) });

    montar();

    expect(await screen.findByText(/Pérez, Real/)).toBeInTheDocument();
    // The demo row stays behind the real one.
    expect(screen.getByText(/Gómez Torres, Luis A\./)).toBeInTheDocument();
    // The load went through the proposed window contract.
    expect(fetchMock.mock.calls.some(([url]) => url === VENTANA)).toBe(true);
  });

  it('filtra por DNI exacto y normalizado (UCE-REC-06 paso 4)', async () => {
    stubFetchRouter({
      [VENTANA]: jsonRoute(VACIA),
      [`${VENTANA}&dni=27384901`]: jsonRoute(VACIA),
    });
    const user = userEvent.setup();
    montar();

    await screen.findByText(/Gómez Torres, Luis A\./);
    // Dotted input, normalised match.
    await user.type(screen.getByLabelText(/DNI del paciente/i), '27.384.901');
    await user.click(screen.getByRole('button', { name: 'Buscar' }));

    expect(await screen.findByText(/Ramírez, Claudia B\./)).toBeInTheDocument();
    expect(screen.queryByText(/Gómez Torres, Luis A\./)).not.toBeInTheDocument();
  });

  it('oculta las acciones de agenda a un bioquímico (R2, presentación)', async () => {
    sesion(['bioquimico']);
    stubFetchRouter({ [VENTANA]: jsonRoute(VACIA) });

    montar();
    await screen.findByText(/Gómez Torres, Luis A\./);

    expect(screen.queryByRole('button', { name: 'Bloquear Día/Franja' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Configuración' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '+ Nuevo Turno' })).toBeInTheDocument();
  });

  it('registra asistencia «Presente» contra el endpoint propuesto (UCE-REC-15)', async () => {
    const real = turnoReal();
    const fetchMock = stubFetchRouter({
      [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }),
      [`/api/v1/turnos/${real.id}/asistencia`]: jsonRoute({ ...real, estado: 'atendido' }),
    });
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: /Pérez, Real/ }));
    await user.click(screen.getByRole('button', { name: 'Registrar Asistencia' }));
    await user.click(screen.getByText('Presente'));
    await user.click(screen.getByRole('button', { name: 'Confirmar asistencia' }));

    expect(await screen.findByText('Asistencia registrada: turno atendido.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === `/api/v1/turnos/${real.id}/asistencia`);
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ asistencia: 'presente' });
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer token-agenda');
  });

  it('registra «Ausente» con motivo opcional en el cuerpo (UCE-REC-15, secuencia Ausente)', async () => {
    const real = turnoReal();
    const fetchMock = stubFetchRouter({
      [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }),
      [`/api/v1/turnos/${real.id}/asistencia`]: jsonRoute({ ...real, estado: 'no_asistio' }),
    });
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: /Pérez, Real/ }));
    await user.click(screen.getByRole('button', { name: 'Registrar Asistencia' }));
    await user.click(screen.getByText('Ausente'));
    await user.type(screen.getByLabelText(/Motivo de inasistencia/i), 'Avisó por WhatsApp');
    await user.click(screen.getByRole('button', { name: 'Confirmar asistencia' }));

    expect(await screen.findByText('Asistencia registrada: el bloque quedó liberado.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === `/api/v1/turnos/${real.id}/asistencia`);
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      asistencia: 'ausente',
      motivo_inasistencia: 'Avisó por WhatsApp',
    });
  });

  it('un paciente con registro incompleto bloquea «Presente» y ofrece completarlo (REC-15 paso 6)', async () => {
    const real = turnoReal({ paciente_nivel_registro: 'temprano' });
    stubFetchRouter({ [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }) });
    const { nav } = montar();
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: /Pérez, Real/ }));
    await user.click(screen.getByRole('button', { name: 'Registrar Asistencia' }));
    await user.click(screen.getByText('Presente'));

    expect(screen.getByText(/datos demográficos incompletos/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmar asistencia' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Completar registro del paciente' }));
    expect(nav).toHaveBeenCalledWith({ pantalla: 'paciente-completar', dni: '30.111.222' });
  });

  it('cancelar a menos de 24 horas exige la confirmación adicional (UCE-REC-21 exc paso 2)', async () => {
    const real = turnoReal({ fecha_hora: `${HOY}T14:00` });
    const fetchMock = stubFetchRouter({
      [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }),
      [`/api/v1/turnos/${real.id}/cancelar`]: jsonRoute({ ...real, estado: 'cancelado' }),
    });
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: /Pérez, Real/ }));
    await user.click(screen.getByRole('button', { name: 'Cancelar Turno' }));

    expect(screen.getByText(/en menos de 24 horas/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmar cancelación' })).toBeDisabled();
    // Aborting leaves everything untouched (REC-21 exc paso 5).
    await user.click(screen.getByRole('button', { name: 'Cerrar' }));

    await user.click(screen.getByRole('button', { name: 'Cancelar Turno' }));
    await user.click(screen.getByText(/Confirmo la cancelación con menos de 24 horas/));
    await user.click(screen.getByRole('button', { name: 'Confirmar cancelación' }));

    expect(await screen.findByText('Turno cancelado.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === `/api/v1/turnos/${real.id}/cancelar`);
    expect(llamada).toBeDefined();
    expect((llamada?.[1] as RequestInit | undefined)?.method).toBe('POST');
  });

  it('el bloqueo queda deshabilitado mientras haya turnos activos (A17, REC-08 exc paso 6)', async () => {
    stubFetchRouter({ [VENTANA]: jsonRoute(VACIA) });
    const user = userEvent.setup();
    montar();
    await screen.findByText(/Gómez Torres, Luis A\./);

    await user.click(screen.getByRole('button', { name: 'Bloquear Día/Franja' }));

    // The demo day carries four active turnos (confirmados y pendientes).
    expect(screen.getByText(/Resolvé cada uno/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmar Bloqueo' })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(/Tipo de bloqueo/i), 'demo-tb-2');
    await user.type(screen.getByLabelText(/^Motivo/i), 'Obras');
    expect(screen.getByRole('button', { name: 'Confirmar Bloqueo' })).toBeDisabled();
    // No blocking request left the browser while turnos remain unresolved.
    expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/v1/bloqueos-agenda')).toBe(false);
  });

  it('aplica el bloqueo cuando el rango no tiene turnos activos (UCE-REC-08)', async () => {
    const fetchMock = stubFetchRouter({
      [VENTANA]: jsonRoute(VACIA),
      '/api/v1/bloqueos-agenda': jsonRoute({
        id: '33333333-3333-4333-8333-333333333333',
        tipo_bloqueo_id: 'demo-tb-2',
        tipo_bloqueo_nombre: 'Mantenimiento',
        espacio_id: null,
        grupo_espacio_id: null,
        fecha_inicio: '2026-11-05',
        fecha_fin: '2026-11-05',
        hora_inicio: null,
        hora_fin: null,
        motivo: 'Obras en el laboratorio',
        estado: 'activo',
      }),
    });
    const user = userEvent.setup();
    montar();
    await screen.findByText(/Gómez Torres, Luis A\./);

    await user.click(screen.getByRole('button', { name: 'Bloquear Día/Franja' }));
    await user.selectOptions(screen.getByLabelText(/Tipo de bloqueo/i), 'demo-tb-2');
    fireEvent.change(screen.getByLabelText(/^Desde/i), { target: { value: '2026-11-05' } });
    fireEvent.change(screen.getByLabelText(/^Hasta/i), { target: { value: '2026-11-05' } });
    await user.type(screen.getByLabelText(/^Motivo/i), 'Obras en el laboratorio');
    await user.click(screen.getByRole('button', { name: 'Confirmar Bloqueo' }));

    expect(await screen.findByText('Bloqueo aplicado a la agenda.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/bloqueos-agenda');
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      tipo_bloqueo_id: 'demo-tb-2',
      fecha_inicio: '2026-11-05',
      fecha_fin: '2026-11-05',
      hora_inicio: null,
      hora_fin: null,
      motivo: 'Obras en el laboratorio',
    });
  });

  it('desbloquea con confirmación y retira el bloqueo de la grilla (UCE-REC-27)', async () => {
    stubFetchRouter({ [VENTANA]: jsonRoute(VACIA) });
    const user = userEvent.setup();
    montar();
    await screen.findByText(/Gómez Torres, Luis A\./);

    // 19 → 20 → 21 → 22: the demo day-franja block of the 22nd.
    for (let i = 0; i < 3; i += 1) {
      await user.click(screen.getByRole('button', { name: 'Período siguiente' }));
    }
    expect(screen.getAllByText(/No disponible — Reunión de staff/i).length).toBeGreaterThan(0);

    await user.click(screen.getAllByRole('button', { name: 'Desbloquear' })[0]);
    await user.click(screen.getByRole('button', { name: 'Confirmar desbloqueo' }));

    expect(await screen.findByText('Bloqueo retirado de la agenda.')).toBeInTheDocument();
    expect(screen.queryByText(/No disponible — Reunión de staff/i)).not.toBeInTheDocument();
  });

  it('ofrece las vistas semanal y mensual y profundiza al día (P7)', async () => {
    stubFetchRouter({ [VENTANA]: jsonRoute(VACIA) });
    const user = userEvent.setup();
    montar();
    await screen.findByText(/Gómez Torres, Luis A\./);

    await user.click(screen.getByRole('radio', { name: 'Semana' }));
    expect(screen.getByText('23/10/2026')).toBeInTheDocument();
    // Drill into Tuesday the 20th, which carries the two demo turnos.
    await user.click(screen.getByTitle('Ver 20/10/2026 08:00'));
    expect(await screen.findByText(/Medina, Sofía L\./)).toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'Mes' }));
    expect(screen.getByText(/4 turnos/)).toBeInTheDocument();
    // The 21st is fully inhabilitada by the demo periodo (REC-30 paso 6).
    fireEvent.click(screen.getByText('21'));
    expect((await screen.findAllByText(/Inhabilitada — Mantenimiento/i)).length).toBeGreaterThan(0);
  });
});

describe('REC-U01 · puente de datos', () => {
  it('merges a real window over the demo rows keeping both addressable', async () => {
    const real = turnoReal();
    stubFetchRouter({ [VENTANA]: jsonRoute({ turnos: [real], bloqueos: [], periodos: [] }) });
    await cargarAgenda({ desde: HOY, hasta: HOY });

    expect(obtenerTurno(real.id)?.paciente_apellido).toBe('Pérez');
  });
});
