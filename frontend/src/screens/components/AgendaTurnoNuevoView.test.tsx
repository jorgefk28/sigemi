import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgendaTurnoNuevoView } from './AgendaTurnoNuevoView';
import { setSesion } from '../sigemi/core';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';
import type { Paciente } from '../../api/pacientes';
import type { AgendaDestino } from './agendaNav';

/**
 * REC-U02 · Agendar turno manual (UCE-REC-20 pasos 2-12).
 *
 * One case per pinned rule: exact DNI resolution with the REC-16 exception
 * hop, backend-computed availability (A15/A16), the three mandatory inputs,
 * the franja-revalidation exception (exc paso 6) and the field-scoped 400.
 */

const HOY = '2026-10-19';
const TIPOS_URL = '/api/v1/tipos-analisis?limit=20&offset=0';
const DISPONIBILIDAD_URL = `/api/v1/agenda/disponibilidad?desde=${HOY}&hasta=${HOY}`;
const PACIENTE_URL = '/api/v1/pacientes?dni=27384901&limit=1&offset=0';

const PACIENTE: Paciente = {
  id: '22222222-2222-4222-8222-222222222222',
  numero_registro: 'PAC-AB12CD34',
  dni: '27384901',
  nombre: 'Claudia B.',
  apellido: 'Ramírez',
  fecha_nacimiento: '1979-04-12',
  sexo: 'Femenino',
  domicilio: 'Av. Uruguay 1840, Posadas',
  telefono: '376-4412-908',
  correo_electronico: 'c.ramirez@mail.com',
  obra_social: 'IPS Misiones',
  nivel_registro: 'completo',
  estado: 'activo',
  fecha_ingreso: '2025-03-02T10:00:00',
};

const TIPOS = [
  { id: '44444444-4444-4444-8444-444444444444', nombre: 'Micosis ungueal', descripcion: null, estado: 'activo' },
];

const FRANJAS = {
  items: [
    { fecha: HOY, hora_inicio: '08:00', hora_fin: '08:30', cupos: 2 },
    { fecha: HOY, hora_inicio: '08:40', hora_fin: '09:10', cupos: 1 },
    { fecha: HOY, hora_inicio: '09:20', hora_fin: '09:50', cupos: 0 },
  ],
};

/** The two calls every mount makes: the catalog and the default-date availability. */
function stubBase(extra: Record<string, ReturnType<typeof jsonResponse> | ReturnType<typeof jsonRoute>> = {}) {
  return stubFetchRouter({
    [TIPOS_URL]: jsonRoute({ items: TIPOS, total: TIPOS.length, limit: 20, offset: 0 }),
    [DISPONIBILIDAD_URL]: jsonRoute(FRANJAS),
    ...extra,
  });
}

function sesion(roles: string[]) {
  setSesion({ nombre: 'Ana', apellido: 'García', roles });
}

function montar() {
  const nav = vi.fn();
  render(<AgendaTurnoNuevoView nav={nav as unknown as (destino: AgendaDestino) => void} />);
  return nav;
}

async function resolverPaciente(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/^DNI/i), '27384901');
  await user.click(screen.getByRole('button', { name: 'Buscar paciente' }));
  expect(await screen.findByText(/Ramírez, Claudia B\./)).toBeInTheDocument();
}

beforeEach(() => {
  sessionStorage.setItem('sigemi.access_token', 'token-agenda');
  sesion(['bioquimico']);
});

describe('REC-U02 · Agendar turno manual', () => {
  it('resuelve el paciente por DNI exacto y normalizado (UCE-REC-20 pasos 3-4)', async () => {
    const fetchMock = stubBase({ [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }) });
    const user = userEvent.setup();
    montar();

    await user.type(screen.getByLabelText(/^DNI/i), '27.384.901');
    await user.click(screen.getByRole('button', { name: 'Buscar paciente' }));

    expect(await screen.findByText(/Ramírez, Claudia B\./)).toBeInTheDocument();
    // Normalised: the request carried the DNI without dots.
    expect(fetchMock.mock.calls.some(([url]) => url === PACIENTE_URL)).toBe(true);
  });

  it('un DNI inexistente ofrece registrar al paciente (extensión UC-REC-16, exc paso 4)', async () => {
    stubBase({
      '/api/v1/pacientes?dni=30999888&limit=1&offset=0': jsonRoute({ items: [], total: 0, limit: 1, offset: 0 }),
    });
    const nav = montar();
    const user = userEvent.setup();

    await user.type(screen.getByLabelText(/^DNI/i), '30999888');
    await user.click(screen.getByRole('button', { name: 'Buscar paciente' }));

    expect(await screen.findByText(/Paciente no encontrado/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Registrar Paciente' }));
    expect(nav).toHaveBeenCalledWith({ pantalla: 'paciente-alta', dni: '30999888' });
  });

  it('muestra la disponibilidad del backend y permite elegir una franja (A15/A16)', async () => {
    stubBase();
    const user = userEvent.setup();
    montar();

    const libre = await screen.findByRole('option', { name: /08:00–08:30/ });
    // A franja without cupos is not selectable.
    expect(screen.getByRole('option', { name: /09:20–09:50 .*Ocupado/ })).toBeDisabled();
    await user.click(libre);

    expect(libre).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText(/Franja seleccionada:/)).toHaveTextContent('08:00–08:30');
  });

  it('«Confirmar Turno» exige paciente, franja y tipo de análisis (paso 6)', async () => {
    stubBase({ [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }) });
    const user = userEvent.setup();
    montar();

    expect(screen.getByRole('button', { name: 'Confirmar Turno' })).toBeDisabled();
    await resolverPaciente(user);
    expect(screen.getByRole('button', { name: 'Confirmar Turno' })).toBeDisabled();
    await user.click(await screen.findByRole('option', { name: /08:00–08:30/ }));
    expect(screen.getByRole('button', { name: 'Confirmar Turno' })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPOS[0].id);
    expect(screen.getByRole('button', { name: 'Confirmar Turno' })).toBeEnabled();
  });

  it('confirma el turno contra el endpoint propuesto y vuelve a la agenda (pasos 8-12)', async () => {
    const fetchMock = stubBase({
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      '/api/v1/turnos': jsonRoute({
        id: '55555555-5555-4555-8555-555555555555',
        fecha_hora: `${HOY}T08:00`,
        estado: 'confirmado',
        paciente_id: PACIENTE.id,
        paciente_dni: PACIENTE.dni,
        paciente_nombre: PACIENTE.nombre,
        paciente_apellido: PACIENTE.apellido,
        paciente_nivel_registro: 'completo',
        tipo_analisis_id: TIPOS[0].id,
        tipo_analisis_nombre: TIPOS[0].nombre,
        profesional_id: null,
        serie_id: null,
        reprogramaciones: 0,
        motivo_inasistencia: null,
      }),
    });
    const nav = montar();
    const user = userEvent.setup();

    await resolverPaciente(user);
    await user.click(await screen.findByRole('option', { name: /08:00–08:30/ }));
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPOS[0].id);
    await user.click(screen.getByRole('button', { name: 'Confirmar Turno' }));

    expect(await screen.findByText('Turno registrado exitosamente.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/turnos');
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({
      paciente_id: PACIENTE.id,
      fecha_hora: `${HOY}T08:00`,
      tipo_analisis_id: TIPOS[0].id,
    });
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer token-agenda');
    expect(nav).toHaveBeenCalledWith({ pantalla: 'gestion' });
  });

  it('una franja ocupada al confirmar avisa y actualiza la grilla (UCE-REC-20 exc paso 6)', async () => {
    const fetchMock = stubBase({
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      '/api/v1/turnos': jsonResponse(
        { detail: 'El horario seleccionado ya no está disponible', campo: 'fecha_hora' },
        400,
      ),
    });
    const nav = montar();
    const user = userEvent.setup();

    await resolverPaciente(user);
    await user.click(await screen.findByRole('option', { name: /08:00–08:30/ }));
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPOS[0].id);
    await user.click(screen.getByRole('button', { name: 'Confirmar Turno' }));

    expect(await screen.findByText(/El horario seleccionado ya no está disponible/i)).toBeInTheDocument();
    // The availability was re-requested so a new slot can be picked.
    const refetches = fetchMock.mock.calls.filter(([url]) => url === DISPONIBILIDAD_URL).length;
    expect(refetches).toBeGreaterThanOrEqual(2);
    // The stale selection is gone: the confirm button waits for a new franja.
    expect(screen.getByRole('button', { name: 'Confirmar Turno' })).toBeDisabled();
    expect(nav).not.toHaveBeenCalledWith({ pantalla: 'gestion' });
  });

  it('un 400 con campo muestra el mensaje bajo el campo (R3)', async () => {
    stubBase({
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      '/api/v1/turnos': jsonResponse(
        { detail: 'El tipo de análisis no está activo', campo: 'tipo_analisis_id' },
        400,
      ),
    });
    const nav = montar();
    const user = userEvent.setup();

    await resolverPaciente(user);
    await user.click(await screen.findByRole('option', { name: /08:00–08:30/ }));
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPOS[0].id);
    await user.click(screen.getByRole('button', { name: 'Confirmar Turno' }));

    expect(await screen.findByText('El tipo de análisis no está activo')).toBeInTheDocument();
    // The screen stays open: nothing was navigated away.
    expect(nav).not.toHaveBeenCalled();
  });

  it('catálogo de tipos vacío ofrece ir a Catálogos Clínicos', async () => {
    stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [], total: 0, limit: 20, offset: 0 }),
      [DISPONIBILIDAD_URL]: jsonRoute(FRANJAS),
    });
    const nav = montar();

    expect(await screen.findByText(/No hay tipos de análisis cargados/i)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Ir a Catálogos Clínicos'));
    expect(nav).toHaveBeenCalledWith({ pantalla: 'pagina', page: 'Catálogos Clínicos' });
  });

  it('sin endpoint de disponibilidad muestra el estado de transporte, sin fórmula local (A15)', async () => {
    stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: TIPOS, total: TIPOS.length, limit: 20, offset: 0 }),
      [DISPONIBILIDAD_URL]: () => Promise.reject(new TypeError('Network request failed')),
    });
    montar();

    expect(await screen.findByText(/No se pudo cargar la disponibilidad/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reintentar' })).toBeInTheDocument();
    // No fabricated franjas ever appear.
    expect(screen.queryByText(/cupos? libres?/i)).not.toBeInTheDocument();
  });
});
