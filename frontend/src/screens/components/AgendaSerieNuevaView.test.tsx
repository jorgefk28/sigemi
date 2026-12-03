import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgendaSerieNuevaView } from './AgendaSerieNuevaView';
import { setSesion } from '../sigemi/core';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';
import type { Paciente } from '../../api/pacientes';

/**
 * REC-U03 · Agendar serie de turnos (UCE-REC-24 pasos 1-8).
 *
 * One case per pinned rule: the backend owns the periodicity (paso 4, A15),
 * the serie is transactional (exc paso 6) and the group of tomas is presented
 * as a repeatable P3 field (A14/A16).
 */

const HOY = '2026-10-19';
const TIPOS_URL = '/api/v1/tipos-analisis?limit=20&offset=0';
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

const TIPO = { id: '44444444-4444-4444-8444-444444444444', nombre: 'Micosis profunda', descripcion: null, estado: 'activo' };

const PLAN_URL = `/api/v1/agenda/plan-serie?tipo_analisis_id=${TIPO.id}&cantidad=2&desde=${HOY}`;

const FRANJA = (fecha: string) => ({
  items: [{ fecha, hora_inicio: '08:00', hora_fin: '08:30', cupos: 2 }],
});

function sesion(roles: string[]) {
  setSesion({ nombre: 'Ana', apellido: 'García', roles });
}

function montar() {
  const nav = vi.fn();
  render(<AgendaSerieNuevaView nav={nav} />);
  return nav;
}

async function resolverPaciente(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText(/^DNI/i), '27384901');
  await user.click(screen.getByRole('button', { name: 'Buscar paciente' }));
  expect(await screen.findByText(/Ramírez, Claudia B\./)).toBeInTheDocument();
}

beforeEach(() => {
  sessionStorage.setItem('sigemi.access_token', 'token-serie');
  sesion(['bioquimico']);
});

describe('REC-U03 · Agendar serie de turnos', () => {
  it('la fecha sugerida de cada toma la calcula el backend (REC-24 paso 4, A15)', async () => {
    stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [TIPO], total: 1, limit: 20, offset: 0 }),
      [PLAN_URL]: jsonRoute({
        tomas: [
          { toma: 1, fecha_sugerida: '2026-10-19' },
          { toma: 2, fecha_sugerida: '2026-10-26' },
        ],
      }),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-19&hasta=2026-10-19`]: jsonRoute(FRANJA('2026-10-19')),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-26&hasta=2026-10-26`]: jsonRoute(FRANJA('2026-10-26')),
    });
    const user = userEvent.setup();
    montar();

    await user.selectOptions(await screen.findByLabelText(/Tipo de análisis/i), TIPO.id);

    expect(await screen.findByText('Toma 1')).toBeInTheDocument();
    expect(screen.getByText('Toma 2')).toBeInTheDocument();
    // Two suggested dates, one grilla each: the formula never runs in the browser.
    expect(await screen.findAllByRole('option', { name: /08:00–08:30/ })).toHaveLength(2);
  });

  it('«Confirmar Serie» exige paciente, tipo y franja en cada toma (pasos 5-6)', async () => {
    stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [TIPO], total: 1, limit: 20, offset: 0 }),
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      [PLAN_URL]: jsonRoute({
        tomas: [
          { toma: 1, fecha_sugerida: '2026-10-19' },
          { toma: 2, fecha_sugerida: '2026-10-26' },
        ],
      }),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-19&hasta=2026-10-19`]: jsonRoute(FRANJA('2026-10-19')),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-26&hasta=2026-10-26`]: jsonRoute(FRANJA('2026-10-26')),
    });
    const user = userEvent.setup();
    montar();

    await resolverPaciente(user);
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPO.id);

    const [primera, segunda] = await screen.findAllByRole('option', { name: /08:00–08:30/ });
    await user.click(primera);
    expect(screen.getByRole('button', { name: 'Confirmar Serie' })).toBeDisabled();
    await user.click(segunda);
    expect(screen.getByRole('button', { name: 'Confirmar Serie' })).toBeEnabled();
  });

  it('registra las N tomas en una sola transacción contra `/turnos-seriados` (paso 6)', async () => {
    const fetchMock = stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [TIPO], total: 1, limit: 20, offset: 0 }),
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      [PLAN_URL]: jsonRoute({
        tomas: [
          { toma: 1, fecha_sugerida: '2026-10-19' },
          { toma: 2, fecha_sugerida: '2026-10-26' },
        ],
      }),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-19&hasta=2026-10-19`]: jsonRoute(FRANJA('2026-10-19')),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-26&hasta=2026-10-26`]: jsonRoute(FRANJA('2026-10-26')),
      '/api/v1/turnos-seriados': jsonRoute({ serie_id: '66666666-6666-4666-8666-666666666666', turnos: [] }),
    });
    const nav = montar();
    const user = userEvent.setup();

    await resolverPaciente(user);
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPO.id);
    const opciones = await screen.findAllByRole('option', { name: /08:00–08:30/ });
    await user.click(opciones[0]);
    await user.click(opciones[1]);
    await user.click(screen.getByRole('button', { name: 'Confirmar Serie' }));

    expect(await screen.findByText('Serie de turnos registrada.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/turnos-seriados');
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({
      paciente_id: PACIENTE.id,
      tipo_analisis_id: TIPO.id,
      tomas: [{ fecha_hora: '2026-10-19T08:00' }, { fecha_hora: '2026-10-26T08:00' }],
    });
    expect(nav).toHaveBeenCalledWith({ pantalla: 'gestion' });
  });

  it('una franja ocupada rechaza la serie entera, sin serie parcial (exc paso 6)', async () => {
    const fetchMock = stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [TIPO], total: 1, limit: 20, offset: 0 }),
      [PACIENTE_URL]: jsonRoute({ items: [PACIENTE], total: 1, limit: 1, offset: 0 }),
      [PLAN_URL]: jsonRoute({
        tomas: [
          { toma: 1, fecha_sugerida: '2026-10-19' },
          { toma: 2, fecha_sugerida: '2026-10-26' },
        ],
      }),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-19&hasta=2026-10-19`]: jsonRoute(FRANJA('2026-10-19')),
      [`/api/v1/agenda/disponibilidad?desde=2026-10-26&hasta=2026-10-26`]: jsonRoute(FRANJA('2026-10-26')),
      '/api/v1/turnos-seriados': jsonResponse(
        { detail: 'La franja 2026-10-26 08:00 ya no está disponible', campo: 'fecha_hora' },
        400,
      ),
    });
    const nav = montar();
    const user = userEvent.setup();

    await resolverPaciente(user);
    await user.selectOptions(screen.getByLabelText(/Tipo de análisis/i), TIPO.id);
    const opciones = await screen.findAllByRole('option', { name: /08:00–08:30/ });
    await user.click(opciones[0]);
    await user.click(opciones[1]);
    await user.click(screen.getByRole('button', { name: 'Confirmar Serie' }));

    expect(await screen.findByText(/La franja 2026-10-26 08:00 ya no está disponible/i)).toBeInTheDocument();
    // Atomic: nothing navigated away and the user must re-select.
    expect(nav).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/v1/turnos-seriados')).toHaveLength(1);
  });

  it('catálogo vacío no permite planificar la serie', async () => {
    stubFetchRouter({
      [TIPOS_URL]: jsonRoute({ items: [], total: 0, limit: 20, offset: 0 }),
    });
    montar();

    expect(await screen.findByText(/No hay tipos de análisis cargados/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Confirmar Serie' })).toBeDisabled();
  });
});
