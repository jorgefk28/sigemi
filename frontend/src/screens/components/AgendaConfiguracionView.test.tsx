import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgendaConfiguracionView } from './AgendaConfiguracionView';
import { setSesion } from '../sigemi/core';
import { jsonResponse, jsonRoute, stubFetchRouter } from '../../test/fixtures';
import { reiniciarAgenda } from '../../data/agenda';

/**
 * REC-U10 · Configuración de Agenda (UCE-REC-07 pasos 1-9; UCE-REC-30
 * pasos 1-9; A13/A14).
 *
 * One case per pinned rule: only Administrador reaches the tabs, the general
 * form is the P3 core (singleton `configuracion_agenda`), the tabs compose
 * P1+P3 and the REC-30 overlap warnings inform but do not block.
 */

const CONFIG = {
  id: 'demo-configuracion-agenda',
  dias_habiles: ['L', 'M', 'X', 'J', 'V'],
  horario_inicio_manana: '08:00',
  horario_fin_manana: '12:30',
  horario_inicio_tarde: '16:00',
  horario_fin_tarde: '19:30',
  duracion_turno: 30,
  intervalo_entre_turnos: 10,
  max_turnos_por_franja: 2,
  fecha_modificacion: null,
};

const TIPO = { id: 'demo-tb-2', nombre: 'Mantenimiento', descripcion: 'Mantenimiento de equipos', estado: 'activo' };
const ESPACIO = {
  id: 'demo-ea-1',
  nombre: 'Consultorio 1',
  tipo_espacio: 'consultorio',
  capacidad_paralela: 1,
  grupo_espacio_id: 'demo-ge-1',
  grupo_espacio_nombre: 'Planta baja',
  descripcion: null,
  estado: 'activo',
};
const PROFESIONAL = {
  id: 'demo-pr-1',
  usuario_id: 'demo-us-1',
  nombre: 'Claudia B.',
  apellido: 'Ramírez',
  matricula: 'MQR-31421',
  especialidad: 'Micología clínica',
};
const PERIODO = {
  id: 'demo-pi-1',
  tipo_bloqueo_id: 'demo-tb-2',
  tipo_bloqueo_nombre: 'Mantenimiento',
  fecha_inicio: '2026-10-21',
  fecha_fin: '2026-10-21',
  hora_inicio: null,
  hora_fin: null,
  motivo: 'Mantenimiento programado',
  recurrencia: 'ninguna',
  estado: 'activo',
};

const LISTAS = {
  '/api/v1/espacios-atencion?limit=100&offset=0': jsonRoute({ items: [ESPACIO], total: 1, limit: 100, offset: 0 }),
  '/api/v1/grupos-espacio?limit=100&offset=0': jsonRoute({
    items: [{ id: 'demo-ge-1', nombre: 'Planta baja', descripcion: null, estado: 'activo' }],
    total: 1,
    limit: 100,
    offset: 0,
  }),
  '/api/v1/tipos-bloqueo?limit=100&offset=0': jsonRoute({
    items: [TIPO, { id: 'demo-tb-3', nombre: 'Capacitación', descripcion: null, estado: 'activo' }],
    total: 2,
    limit: 100,
    offset: 0,
  }),
  '/api/v1/periodos-inhabilitados?limit=100&offset=0': jsonRoute({ items: [PERIODO], total: 1, limit: 100, offset: 0 }),
  '/api/v1/bloqueos-agenda?limit=100&offset=0': jsonRoute({ items: [], total: 0, limit: 100, offset: 0 }),
  '/api/v1/profesionales?limit=100&offset=0': jsonRoute({ items: [PROFESIONAL], total: 1, limit: 100, offset: 0 }),
  '/api/v1/profesionales/demo-pr-1/disponibilidades?limit=100&offset=0': jsonRoute({
    items: [],
    total: 0,
    limit: 100,
    offset: 0,
  }),
  '/api/v1/profesionales/demo-pr-1/ausencias?limit=100&offset=0': jsonRoute({
    items: [],
    total: 0,
    limit: 100,
    offset: 0,
  }),
};

function sesion(roles: string[]) {
  setSesion({ nombre: 'Laura', apellido: 'Benítez', roles });
}

function stubBase(config: Record<string, unknown> = CONFIG) {
  return stubFetchRouter({
    '/api/v1/configuracion-agenda': (_url, init) =>
      Promise.resolve(init?.method === 'PUT' ? jsonResponse(config) : jsonResponse(CONFIG)),
    ...LISTAS,
    // Writes of the tabs answer the created row (the screen re-reads after each write).
    '/api/v1/espacios-atencion': jsonRoute({ ...ESPACIO, id: 'demo-ea-9', nombre: 'Consultorio 3' }),
    '/api/v1/grupos-espacio': jsonRoute({ id: 'demo-ge-9', nombre: 'Primer piso', descripcion: null, estado: 'activo' }),
    '/api/v1/tipos-bloqueo': jsonRoute({ ...TIPO, id: 'demo-tb-9', nombre: 'Feriado' }),
    '/api/v1/periodos-inhabilitados': jsonRoute({ ...PERIODO, id: 'demo-pi-2', motivo: 'Mantenimiento extendido' }),
    '/api/v1/bloqueos-agenda': jsonRoute({
      id: 'demo-ba-2',
      tipo_bloqueo_id: TIPO.id,
      tipo_bloqueo_nombre: TIPO.nombre,
      espacio_id: ESPACIO.id,
      grupo_espacio_id: null,
      fecha_inicio: '2026-10-19',
      fecha_fin: '2026-10-19',
      hora_inicio: null,
      hora_fin: null,
      motivo: 'Obras',
      estado: 'activo',
    }),
    '/api/v1/profesionales/demo-pr-1/disponibilidades': jsonRoute({
      id: 'demo-dp-9',
      profesional_id: PROFESIONAL.id,
      dia_semana: 'L',
      horario_inicio_manana: null,
      horario_fin_manana: null,
      horario_inicio_tarde: null,
      horario_fin_tarde: null,
      max_turnos_por_franja: 2,
      estado: 'activo',
    }),
    '/api/v1/profesionales/demo-pr-1/ausencias': jsonRoute({
      id: 'demo-ap-9',
      profesional_id: PROFESIONAL.id,
      fecha_inicio: '2026-11-02',
      fecha_fin: '2026-11-02',
      hora_inicio: null,
      hora_fin: null,
      motivo: 'Congreso',
      estado: 'activo',
    }),
  });
}

function montar() {
  const nav = vi.fn();
  render(<AgendaConfiguracionView nav={nav} />);
  return nav;
}

beforeEach(() => {
  sessionStorage.setItem('sigemi.access_token', 'token-config');
  sesion(['administrador']);
  reiniciarAgenda();
});

describe('REC-U10 · Configuración de Agenda', () => {
  it('oculta toda la configuración a un bioquímico (R2, precondición REC-07/REC-30)', async () => {
    sesion(['bioquimico']);
    stubBase();

    montar();

    expect(await screen.findByText(/No tiene permisos para acceder a esta sección/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'General' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '+ Nuevo Espacio' })).not.toBeInTheDocument();
  });

  it('guarda la configuración general del singleton (REC-07 pasos 2-9)', async () => {
    const fetchMock = stubBase({ ...CONFIG, duracion_turno: 45 });
    const user = userEvent.setup();
    montar();

    const duracion = await screen.findByLabelText(/Duración del turno/i);
    fireEvent.change(duracion, { target: { value: '45' } });
    await user.click(screen.getByRole('button', { name: 'Guardar Configuración' }));

    expect(await screen.findByText('Configuración guardada exitosamente.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/v1/configuracion-agenda' && (init as RequestInit | undefined)?.method === 'PUT',
    );
    expect(llamada).toBeDefined();
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      dias_habiles: ['L', 'M', 'X', 'J', 'V'],
      horario_inicio_manana: '08:00',
      horario_fin_manana: '12:30',
      horario_inicio_tarde: '16:00',
      horario_fin_tarde: '19:30',
      duracion_turno: 45,
      intervalo_entre_turnos: 10,
      max_turnos_por_franja: 2,
    });
  });

  it('un 400 con campo no guarda y muestra el mensaje en el campo (REC-07 exc paso 7)', async () => {
    stubFetchRouter({
      '/api/v1/configuracion-agenda': (_url, init) =>
        Promise.resolve(
          init?.method === 'PUT'
            ? jsonResponse({ detail: 'La duración debe ser positiva', campo: 'duracion_turno' }, 400)
            : jsonResponse(CONFIG),
        ),
      ...LISTAS,
    });
    const user = userEvent.setup();
    montar();

    await screen.findByLabelText(/Duración del turno/i);
    await user.click(screen.getByRole('button', { name: 'Guardar Configuración' }));

    expect(await screen.findByText('La duración debe ser positiva')).toBeInTheDocument();
  });

  it('da de alta un espacio de atención con el tipo del catálogo (REC-30 paso 4)', async () => {
    const fetchMock = stubBase();
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: 'Espacios' }));
    await user.click(await screen.findByRole('button', { name: '+ Nuevo Espacio' }));
    await user.type(screen.getByLabelText(/^Nombre/i), 'Consultorio 3');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Espacio guardado.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/espacios-atencion');
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      nombre: 'Consultorio 3',
      tipo_espacio: 'consultorio',
      capacidad_paralela: 1,
      grupo_espacio_id: null,
      descripcion: null,
    });
  });

  it('da de alta un tipo de bloqueo, el catálogo cerrado de REC-U10 (REC-30 paso 5, P6)', async () => {
    const fetchMock = stubBase();
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: 'Tipos de bloqueo' }));
    await user.click(await screen.findByRole('button', { name: '+ Nuevo Tipo' }));
    await user.type(screen.getByLabelText(/^Nombre/i), 'Feriado');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Tipo de bloqueo guardado.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/tipos-bloqueo');
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      nombre: 'Feriado',
      descripcion: null,
    });
  });

  it('advierte el solapamiento de periodos pero permite mantenerlo (REC-30 exc paso 6)', async () => {
    const fetchMock = stubBase();
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: 'Periodos inhabilitados' }));
    await user.click(await screen.findByRole('button', { name: '+ Nuevo Periodo' }));
    await user.selectOptions(screen.getByLabelText(/Tipo de bloqueo/i), TIPO.id);
    fireEvent.change(screen.getByLabelText(/^Desde/i), { target: { value: '2026-10-21' } });
    fireEvent.change(screen.getByLabelText(/^Hasta/i), { target: { value: '2026-10-21' } });
    await user.type(screen.getByLabelText(/^Motivo/i), 'Mantenimiento extendido');

    expect(screen.getByText(/Se solapa con 1 periodo existente/i)).toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(jsonResponse({ ...PERIODO, id: 'demo-pi-2', motivo: 'Mantenimiento extendido' }));
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Periodo guardado.')).toBeInTheDocument();
    expect(screen.queryByText(/Se solapa con 1 periodo existente/i)).not.toBeInTheDocument();
  });

  it('advierte los turnos activos de un bloqueo por espacio sin impedirlo (A22)', async () => {
    const fetchMock = stubBase();
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: 'Bloqueos' }));
    await user.click(await screen.findByRole('button', { name: '+ Nuevo Bloqueo' }));
    await user.selectOptions(screen.getByLabelText(/Tipo de bloqueo/i), TIPO.id);
    await user.selectOptions(screen.getByLabelText(/Espacio/i), ESPACIO.id);
    fireEvent.change(screen.getByLabelText(/^Desde/i), { target: { value: '2026-10-19' } });
    fireEvent.change(screen.getByLabelText(/^Hasta/i), { target: { value: '2026-10-19' } });
    await user.type(screen.getByLabelText(/^Motivo/i), 'Obras');

    expect(screen.getByText(/El rango tiene 4 turnos activos/i)).toBeInTheDocument();

    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        id: 'demo-ba-2',
        tipo_bloqueo_id: TIPO.id,
        tipo_bloqueo_nombre: TIPO.nombre,
        espacio_id: ESPACIO.id,
        grupo_espacio_id: null,
        fecha_inicio: '2026-10-19',
        fecha_fin: '2026-10-19',
        hora_inicio: null,
        hora_fin: null,
        motivo: 'Obras',
        estado: 'activo',
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Bloqueo guardado.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === '/api/v1/bloqueos-agenda');
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      tipo_bloqueo_id: TIPO.id,
      espacio_id: ESPACIO.id,
      grupo_espacio_id: null,
      fecha_inicio: '2026-10-19',
      fecha_fin: '2026-10-19',
      hora_inicio: null,
      hora_fin: null,
      motivo: 'Obras',
    });
  });

  it('registra disponibilidad semanal del profesional sin ofrecer reagendación (A19)', async () => {
    const fetchMock = stubBase();
    const user = userEvent.setup();
    montar();

    await user.click(await screen.findByRole('button', { name: 'Profesionales' }));
    await user.selectOptions(await screen.findByLabelText(/^Profesional/i), PROFESIONAL.id);
    await user.click(await screen.findByRole('button', { name: '+ Nueva disponibilidad' }));

    // The availability form is the worker's weekly schedule: no absence flow here.
    expect(screen.queryByLabelText(/^Motivo/i)).not.toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        id: 'demo-dp-9',
        profesional_id: PROFESIONAL.id,
        dia_semana: 'L',
        horario_inicio_manana: null,
        horario_fin_manana: null,
        horario_inicio_tarde: null,
        horario_fin_tarde: null,
        max_turnos_por_franja: 2,
        estado: 'activo',
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText('Disponibilidad guardada.')).toBeInTheDocument();
    const llamada = fetchMock.mock.calls.find(([url]) => url === `/api/v1/profesionales/${PROFESIONAL.id}/disponibilidades`);
    expect(JSON.parse(String((llamada?.[1] as RequestInit | undefined)?.body))).toEqual({
      dia_semana: 'L',
      horario_inicio_manana: null,
      horario_fin_manana: null,
      horario_inicio_tarde: null,
      horario_fin_tarde: null,
      max_turnos_por_franja: 2,
    });
  });
});
