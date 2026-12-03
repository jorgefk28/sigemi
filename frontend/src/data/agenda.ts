/**
 * Agenda persistence bridge (A-16/A-17 of `odd/DECISIONES-AUTONOMAS.md`).
 *
 * Same two rules as `data/pacientes.ts`, applied to every agenda entity:
 *
 * 1. **Backend rows win, the demo dataset survives**: each store holds
 *    `[...reales, ...demo sin la misma clave natural]`, so a fresh database
 *    still shows the prototype's agenda and a real booking appears on top.
 *    A failed *read* falls back to the demo rows silently (A-16: the data
 *    must stay visible); a failed *write* surfaces the spec's error state.
 * 2. **Writes route by identity**: a row the backend owns goes through the
 *    API; a demo row mutates locally and leaves a demo audit entry. A demo
 *    turno is never `POST`ed first (unlike a demo patient) because creating a
 *    real turno has side effects the level-1 flow owns: WhatsApp notification
 *    and reminder enqueueing (REC-20 pasos 9-10).
 *
 * Availability never has a demo fallback (A15): the selection grids call
 * `GET /agenda/disponibilidad` and show the transport error while T4b is not
 * deployed. The formula is never recomputed here.
 */

import { logAudit } from '../screens/sigemi/core';
import { loadToken } from '../session/sessionStore';
import {
  cancelarTurno,
  createBloqueoDiaFranja,
  createBloqueoEspacio,
  createEspacio,
  createGrupoEspacio,
  createPeriodoInhabilitado,
  createSerie,
  createTipoBloqueo,
  createTurno,
  deactivateBloqueoAgenda,
  deactivateEspacio,
  deactivateGrupoEspacio,
  deactivateTipoBloqueo,
  desbloquearBloqueo,
  getAgenda,
  getConfiguracionAgenda,
  registrarAsistencia as registrarAsistenciaApi,
  reprogramarTurno as reprogramarTurnoApi,
  updateBloqueoAgenda,
  updateConfiguracionAgenda,
  updateEspacio,
  updateGrupoEspacio,
  updatePeriodoInhabilitado,
  updateTipoBloqueo,
  type AgendaFiltros,
  type AusenciaProfesional,
  type BloqueoAgenda,
  type BloqueoDiaFranjaCreate,
  type BloqueoEspacioCreate,
  type ConfiguracionAgenda,
  type ConfiguracionAgendaUpdate,
  type DisponibilidadProfesional,
  type DisponibilidadProfesionalCreate,
  type EspacioAtencion,
  type EspacioCreate,
  type GrupoEspacio,
  type GrupoEspacioCreate,
  type PeriodoInhabilitado,
  type PeriodoInhabilitadoCreate,
  type TipoBloqueo,
  type TipoBloqueoCreate,
  type TurnoAgenda,
} from '../api/agenda';
import {
  createAusenciaProfesional,
  createDisponibilidadProfesional,
  deactivateAusenciaProfesional,
  deactivateDisponibilidadProfesional,
  listAusenciasProfesional,
  listBloqueosAgenda,
  listDisponibilidadesProfesional,
  listEspacios,
  listGruposEspacio,
  listPeriodosInhabilitados,
  listProfesionales,
  listTiposBloqueo,
  updateAusenciaProfesional,
  updateDisponibilidadProfesional,
  type AusenciaProfesionalCreate,
} from '../api/agenda';
import {
  ausenciasStore,
  bloqueosStore,
  claveTurno,
  configStore,
  disponibilidadesStore,
  espaciosStore,
  esActivo,
  fechaDe,
  gruposStore,
  periodosStore,
  profesionalesStore,
  SEMILLA,
  tiposBloqueoStore,
  turnosStore,
  aMinutos,
} from './agendaDemo';

/* ─── Identidad: qué fila es del backend ─────────────────── */

const realesTurnos = new Map<string, TurnoAgenda>();
const realesBloqueos = new Map<string, BloqueoAgenda>();
const realesPeriodos = new Map<string, PeriodoInhabilitado>();
const realesEspacios = new Map<string, EspacioAtencion>();
const realesGrupos = new Map<string, GrupoEspacio>();
const realesTiposBloqueo = new Map<string, TipoBloqueo>();
const realesDisponibilidades = new Map<string, DisponibilidadProfesional>();
const realesAusencias = new Map<string, AusenciaProfesional>();

const esReal = (map: Map<string, unknown>, id: string): boolean => map.has(id);

/* ─── Lectura de la ventana de la grilla ──────────────────── */

const porNombre = (a: { nombre: string }, b: { nombre: string }) => a.nombre.localeCompare(b.nombre);
const porFecha = (
  a: { fecha_inicio: string; hora_inicio: string | null },
  b: { fecha_inicio: string; hora_inicio: string | null },
) => a.fecha_inicio.localeCompare(b.fecha_inicio) || (a.hora_inicio ?? '').localeCompare(b.hora_inicio ?? '');

const claveBloqueo = (b: BloqueoAgenda): string =>
  `${b.fecha_inicio}|${b.fecha_fin}|${b.hora_inicio ?? ''}|${b.espacio_id ?? ''}|${b.grupo_espacio_id ?? ''}|${b.motivo}`;
const clavePeriodo = (p: PeriodoInhabilitado): string =>
  `${p.fecha_inicio}|${p.fecha_fin}|${p.hora_inicio ?? ''}|${p.motivo}`;

function combinarTurnos(): void {
  const claves = new Set([...realesTurnos.values()].map(claveTurno));
  const demo = turnosStore
    .get()
    .filter((t) => !realesTurnos.has(t.id))
    .filter((t) => !claves.has(claveTurno(t)));
  const reales = [...realesTurnos.values()].sort(
    (a, b) => a.fecha_hora.localeCompare(b.fecha_hora) || a.paciente_apellido.localeCompare(b.paciente_apellido),
  );
  turnosStore.set(() => [...reales, ...demo]);
}

function combinarBloqueos(): void {
  const claves = new Set([...realesBloqueos.values()].map(claveBloqueo));
  const demo = bloqueosStore
    .get()
    .filter((b) => !realesBloqueos.has(b.id))
    .filter((b) => !claves.has(claveBloqueo(b)));
  bloqueosStore.set(() => [...[...realesBloqueos.values()].sort(porFecha), ...demo]);
}

function combinarPeriodos(): void {
  const claves = new Set([...realesPeriodos.values()].map(clavePeriodo));
  const demo = periodosStore
    .get()
    .filter((p) => !realesPeriodos.has(p.id))
    .filter((p) => !claves.has(clavePeriodo(p)));
  periodosStore.set(() => [...[...realesPeriodos.values()].sort(porFecha), ...demo]);
}

/**
 * Load one agenda window (REC-U06 paso 2) and merge it over the demo rows.
 * Real rows accumulate across windows: the backend owns them, the screen only
 * asks for what is visible. A transport failure keeps the demo rows (A-16).
 */
export async function cargarAgenda(filtros: AgendaFiltros): Promise<void> {
  const ventana = await getAgenda(loadToken(), filtros);
  for (const turno of ventana.turnos) {
    realesTurnos.set(turno.id, turno);
  }
  for (const bloqueo of ventana.bloqueos) {
    realesBloqueos.set(bloqueo.id, bloqueo);
  }
  for (const periodo of ventana.periodos) {
    realesPeriodos.set(periodo.id, periodo);
  }
  combinarTurnos();
  combinarBloqueos();
  combinarPeriodos();
}

/** A turno this session has seen, real or demo. */
export function obtenerTurno(id: string): TurnoAgenda | undefined {
  return realesTurnos.get(id) ?? turnosStore.get().find((t) => t.id === id);
}

/* ─── Escrituras sobre turnos ────────────────────────────── */

function actualizarTurnoReal(turno: TurnoAgenda): void {
  realesTurnos.set(turno.id, turno);
  combinarTurnos();
}

function mutarTurnoDemo(id: string, cambios: Partial<TurnoAgenda>): TurnoAgenda {
  const fila = turnosStore.get().find((t) => t.id === id);
  if (!fila) {
    throw new Error('Turno no encontrado');
  }
  const nueva = { ...fila, ...cambios };
  turnosStore.set((list) => list.map((t) => (t.id === id ? nueva : t)));
  return nueva;
}

/** REC-15: `presente` → `atendido`; `ausente` → `no_asistio` + REC-04. */
export async function registrarAsistencia(
  turno: TurnoAgenda,
  asistencia: 'presente' | 'ausente',
  motivoInasistencia?: string,
): Promise<TurnoAgenda> {
  if (esReal(realesTurnos, turno.id)) {
    const nueva = await registrarAsistenciaApi(loadToken(), turno.id, {
      asistencia,
      motivo_inasistencia: motivoInasistencia,
    });
    actualizarTurnoReal(nueva);
    return nueva;
  }
  const demo = mutarTurnoDemo(turno.id, {
    estado: asistencia === 'presente' ? 'atendido' : 'no_asistio',
    motivo_inasistencia: asistencia === 'ausente' ? motivoInasistencia ?? null : null,
  });
  logAudit({
    modulo: 'Agenda',
    accion: 'MODIFICAR',
    entidad: 'Turno',
    entidadId: turno.id,
    resumen: `Asistencia «${asistencia}» de ${turno.paciente_apellido}, ${turno.paciente_nombre}`,
    cambios: [{ campo: 'estado', antes: turno.estado, despues: demo.estado }],
  });
  return demo;
}

/** REC-21: logical cancellation without motivo (A21). */
export async function cancelar(turno: TurnoAgenda): Promise<TurnoAgenda> {
  if (esReal(realesTurnos, turno.id)) {
    const nueva = await cancelarTurno(loadToken(), turno.id);
    actualizarTurnoReal(nueva);
    return nueva;
  }
  const demo = mutarTurnoDemo(turno.id, { estado: 'cancelado' });
  logAudit({
    modulo: 'Agenda',
    accion: 'CANCELAR',
    entidad: 'Turno',
    entidadId: turno.id,
    resumen: `Cancelación del turno de ${turno.paciente_apellido}, ${turno.paciente_nombre}`,
    cambios: [{ campo: 'estado', antes: turno.estado, despues: 'cancelado' }],
  });
  return demo;
}

/** REC-22: new franja; the backend increments `reprogramaciones`. */
export async function reprogramar(turno: TurnoAgenda, fechaHoraNueva: string): Promise<TurnoAgenda> {
  if (esReal(realesTurnos, turno.id)) {
    const nueva = await reprogramarTurnoApi(loadToken(), turno.id, { fecha_hora: fechaHoraNueva });
    actualizarTurnoReal(nueva);
    return nueva;
  }
  const demo = mutarTurnoDemo(turno.id, {
    fecha_hora: fechaHoraNueva,
    reprogramaciones: turno.reprogramaciones + 1,
  });
  logAudit({
    modulo: 'Agenda',
    accion: 'MODIFICAR',
    entidad: 'Turno',
    entidadId: turno.id,
    resumen: `Reprogramación de ${turno.paciente_apellido} a ${fechaHoraNueva.replace('T', ' ')}`,
    cambios: [
      { campo: 'fecha_hora', antes: turno.fecha_hora, despues: fechaHoraNueva },
      { campo: 'reprogramaciones', antes: String(turno.reprogramaciones), despues: String(demo.reprogramaciones) },
    ],
  });
  return demo;
}

/** REC-20: a new turno is real by definition (its patient was resolved). */
export async function crearTurnoManual(datos: {
  paciente_id: string;
  fecha_hora: string;
  tipo_analisis_id: string;
}): Promise<TurnoAgenda> {
  const creado = await createTurno(loadToken(), datos);
  actualizarTurnoReal(creado);
  return creado;
}

/** REC-24 paso 6: the N turnos are created atomically, linked by `serie_id`. */
export async function crearSerie(datos: {
  paciente_id: string;
  tipo_analisis_id: string;
  tomas: { fecha_hora: string }[];
}): Promise<{ serie_id: string; turnos: TurnoAgenda[] }> {
  const serie = await createSerie(loadToken(), datos);
  for (const turno of serie.turnos) {
    actualizarTurnoReal(turno);
  }
  return serie;
}

/* ─── Bloqueos de día/franja (REC-U01, A13/A17) ───────────── */

/** REC-08: create a block without espacio; activos are resolved first (A17). */
export async function bloquearDiaFranja(datos: BloqueoDiaFranjaCreate): Promise<BloqueoAgenda> {
  const creado = await createBloqueoDiaFranja(loadToken(), datos);
  realesBloqueos.set(creado.id, creado);
  combinarBloqueos();
  return creado;
}

/** REC-27: unlock; the backend rejects a range that is not blocked. */
export async function desbloquear(bloqueo: BloqueoAgenda): Promise<BloqueoAgenda> {
  if (esReal(realesBloqueos, bloqueo.id)) {
    const nueva = await desbloquearBloqueo(loadToken(), bloqueo.id);
    realesBloqueos.set(nueva.id, nueva);
    combinarBloqueos();
    return nueva;
  }
  const nueva = { ...bloqueo, estado: 'inactivo' };
  bloqueosStore.set((list) => list.map((b) => (b.id === bloqueo.id ? nueva : b)));
  logAudit({
    modulo: 'Agenda',
    accion: 'BLOQUEAR',
    entidad: 'BloqueoAgenda',
    entidadId: bloqueo.id,
    resumen: `Desbloqueo: ${bloqueo.motivo}`,
    cambios: [{ campo: 'estado', antes: bloqueo.estado, despues: 'inactivo' }],
  });
  return nueva;
}

/* ─── Consultas derivadas para los diálogos ───────────────── */

/** Turnos activos inside a date (and optional hour) range — A17 and A22. */
export function turnosActivosEnRango(
  turnos: TurnoAgenda[],
  desde: string,
  hasta: string,
  horaInicio?: string,
  horaFin?: string,
): TurnoAgenda[] {
  return turnos.filter((t) => {
    if (!esActivo(t)) {
      return false;
    }
    const fecha = fechaDe(t.fecha_hora);
    if (fecha < desde || fecha > hasta) {
      return false;
    }
    if (horaInicio && horaFin) {
      const minutos = aMinutos(t.fecha_hora.slice(11, 16));
      return minutos >= aMinutos(horaInicio) && minutos < aMinutos(horaFin);
    }
    return true;
  });
}

/** Date-range overlap, used by the REC-30 solapamiento warnings. */
export function seSolapan(
  a: { fecha_inicio: string; fecha_fin: string; hora_inicio: string | null; hora_fin: string | null },
  b: { fecha_inicio: string; fecha_fin: string; hora_inicio: string | null; hora_fin: string | null },
): boolean {
  const fechas = a.fecha_inicio <= b.fecha_fin && b.fecha_inicio <= a.fecha_fin;
  if (!fechas || !a.hora_inicio || !a.hora_fin || !b.hora_inicio || !b.hora_fin) {
    return fechas;
  }
  return aMinutos(a.hora_inicio) < aMinutos(b.hora_fin) && aMinutos(b.hora_inicio) < aMinutos(a.hora_fin);
}

/* ─── Configuración de agenda (REC-U10 General) ──────────── */

export async function hidratarConfiguracion(): Promise<void> {
  const config = await getConfiguracionAgenda(loadToken());
  configStore.set(() => config);
}

/** REC-07 paso 9: «Configuración guardada exitosamente»; the backend audits. */
export async function guardarConfiguracion(
  datos: ConfiguracionAgendaUpdate,
): Promise<ConfiguracionAgenda> {
  const guardada = await updateConfiguracionAgenda(loadToken(), datos);
  configStore.set(() => guardada);
  return guardada;
}

/* ─── Pestañas de REC-U10 ────────────────────────────────── */

function combinarSimple<T extends { id: string }>(
  storeSet: (fn: (s: T[]) => T[]) => void,
  storeGet: () => T[],
  reales: Map<string, T>,
  clave: (fila: T) => string,
  orden: (a: T, b: T) => number,
): void {
  const claves = new Set([...reales.values()].map(clave));
  const demo = storeGet().filter((f) => !reales.has(f.id)).filter((f) => !claves.has(clave(f)));
  storeSet(() => [...[...reales.values()].sort(orden), ...demo]);
}

const combinarEspacios = () =>
  combinarSimple((fn) => espaciosStore.set(fn), () => espaciosStore.get(), realesEspacios, (e) => e.nombre.toLowerCase(), porNombre);
const combinarGrupos = () =>
  combinarSimple((fn) => gruposStore.set(fn), () => gruposStore.get(), realesGrupos, (g) => g.nombre.toLowerCase(), porNombre);
const combinarTiposBloqueo = () =>
  combinarSimple((fn) => tiposBloqueoStore.set(fn), () => tiposBloqueoStore.get(), realesTiposBloqueo, (t) => t.nombre.toLowerCase(), porNombre);

/**
 * Test seam: drop the session-owned cache and restore the delivered dataset.
 * A session change must never leave another operator's rows on screen.
 */
export function reiniciarAgenda(): void {
  realesTurnos.clear();
  realesBloqueos.clear();
  realesPeriodos.clear();
  realesEspacios.clear();
  realesGrupos.clear();
  realesTiposBloqueo.clear();
  realesDisponibilidades.clear();
  realesAusencias.clear();
  turnosStore.set(() => [...SEMILLA.turnos]);
  bloqueosStore.set(() => [...SEMILLA.bloqueos]);
  periodosStore.set(() => [...SEMILLA.periodos]);
  espaciosStore.set(() => [...SEMILLA.espacios]);
  gruposStore.set(() => [...SEMILLA.grupos]);
  tiposBloqueoStore.set(() => [...SEMILLA.tiposBloqueo]);
  profesionalesStore.set(() => [...SEMILLA.profesionales]);
  disponibilidadesStore.set(() => [...SEMILLA.disponibilidades]);
  ausenciasStore.set(() => [...SEMILLA.ausencias]);
}

export async function hidratarEspacios(): Promise<void> {
  const pagina = await listEspacios(loadToken(), { limit: 100 });
  for (const espacio of pagina.items) {
    realesEspacios.set(espacio.id, espacio);
  }
  combinarEspacios();
}

export async function hidratarGrupos(): Promise<void> {
  const pagina = await listGruposEspacio(loadToken());
  for (const grupo of pagina.items) {
    realesGrupos.set(grupo.id, grupo);
  }
  combinarGrupos();
}

export async function hidratarTiposBloqueo(): Promise<void> {
  const pagina = await listTiposBloqueo(loadToken());
  for (const tipo of pagina.items) {
    realesTiposBloqueo.set(tipo.id, tipo);
  }
  combinarTiposBloqueo();
}

export async function hidratarPeriodos(): Promise<void> {
  const pagina = await listPeriodosInhabilitados(loadToken());
  for (const periodo of pagina.items) {
    realesPeriodos.set(periodo.id, periodo);
  }
  combinarPeriodos();
}

export async function hidratarBloqueos(): Promise<void> {
  const pagina = await listBloqueosAgenda(loadToken());
  for (const bloqueo of pagina.items) {
    realesBloqueos.set(bloqueo.id, bloqueo);
  }
  combinarBloqueos();
}

export async function hidratarProfesionales(): Promise<void> {
  const pagina = await listProfesionales(loadToken());
  const matriculas = new Set(pagina.items.map((p) => p.matricula));
  profesionalesStore.set(() => [
    ...pagina.items,
    ...profesionalesStore.get().filter((p) => !matriculas.has(p.matricula)),
  ]);
}

export async function hidratarAgendaProfesional(profesionalId: string): Promise<void> {
  const [disponibilidades, ausencias] = await Promise.all([
    listDisponibilidadesProfesional(loadToken(), profesionalId),
    listAusenciasProfesional(loadToken(), profesionalId),
  ]);
  const claveDisponibilidad = (d: DisponibilidadProfesional) => `${d.profesional_id}|${d.dia_semana}`;
  const claveAusencia = (a: AusenciaProfesional) => `${a.profesional_id}|${a.fecha_inicio}|${a.fecha_fin}`;
  for (const d of disponibilidades.items) {
    realesDisponibilidades.set(d.id, d);
  }
  for (const a of ausencias.items) {
    realesAusencias.set(a.id, a);
  }
  const clavesD = new Set([...realesDisponibilidades.values()].map(claveDisponibilidad));
  const clavesA = new Set([...realesAusencias.values()].map(claveAusencia));
  disponibilidadesStore.set(() => [
    ...[...realesDisponibilidades.values()].sort((a, b) => a.dia_semana.localeCompare(b.dia_semana)),
    ...disponibilidadesStore.get().filter((d) => !realesDisponibilidades.has(d.id) && !clavesD.has(claveDisponibilidad(d))),
  ]);
  ausenciasStore.set(() => [
    ...[...realesAusencias.values()].sort(porFecha),
    ...ausenciasStore.get().filter((a) => !realesAusencias.has(a.id) && !clavesA.has(claveAusencia(a))),
  ]);
}

/* ─── Escrituras de las pestañas ─────────────────────────── */

export async function guardarEspacio(
  fila: EspacioAtencion | null,
  datos: EspacioCreate,
): Promise<EspacioAtencion> {
  if (fila && esReal(realesEspacios, fila.id)) {
    const nueva = await updateEspacio(loadToken(), fila.id, datos);
    realesEspacios.set(nueva.id, nueva);
    combinarEspacios();
    return nueva;
  }
  if (fila) {
    const nueva: EspacioAtencion = { ...fila, ...datos, grupo_espacio_nombre: fila.grupo_espacio_nombre };
    espaciosStore.set((list) => list.map((e) => (e.id === fila.id ? nueva : e)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'EspacioAtencion',
      entidadId: fila.id,
      resumen: `Espacio «${datos.nombre}»`,
    });
    return nueva;
  }
  const creada = await createEspacio(loadToken(), datos);
  realesEspacios.set(creada.id, creada);
  combinarEspacios();
  return creada;
}

export async function bajaEspacio(fila: EspacioAtencion): Promise<EspacioAtencion> {
  if (esReal(realesEspacios, fila.id)) {
    const nueva = await deactivateEspacio(loadToken(), fila.id);
    realesEspacios.set(nueva.id, nueva);
    combinarEspacios();
    return nueva;
  }
  const nueva = { ...fila, estado: 'inactivo' };
  espaciosStore.set((list) => list.map((e) => (e.id === fila.id ? nueva : e)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'EspacioAtencion',
    entidadId: fila.id,
    resumen: `Baja lógica del espacio «${fila.nombre}»`,
  });
  return nueva;
}

export async function guardarGrupo(fila: GrupoEspacio | null, datos: GrupoEspacioCreate): Promise<GrupoEspacio> {
  if (fila && esReal(realesGrupos, fila.id)) {
    const nueva = await updateGrupoEspacio(loadToken(), fila.id, datos);
    realesGrupos.set(nueva.id, nueva);
    combinarGrupos();
    return nueva;
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    gruposStore.set((list) => list.map((g) => (g.id === fila.id ? nueva : g)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'GrupoEspacio',
      entidadId: fila.id,
      resumen: `Grupo «${datos.nombre}»`,
    });
    return nueva;
  }
  const creada = await createGrupoEspacio(loadToken(), datos);
  realesGrupos.set(creada.id, creada);
  combinarGrupos();
  return creada;
}

export async function bajaGrupo(fila: GrupoEspacio): Promise<GrupoEspacio> {
  if (esReal(realesGrupos, fila.id)) {
    const nueva = await deactivateGrupoEspacio(loadToken(), fila.id);
    realesGrupos.set(nueva.id, nueva);
    combinarGrupos();
    return nueva;
  }
  const nueva = { ...fila, estado: 'inactivo' };
  gruposStore.set((list) => list.map((g) => (g.id === fila.id ? nueva : g)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'GrupoEspacio',
    entidadId: fila.id,
    resumen: `Baja lógica del grupo «${fila.nombre}»`,
  });
  return nueva;
}

export async function guardarTipoBloqueo(fila: TipoBloqueo | null, datos: TipoBloqueoCreate): Promise<TipoBloqueo> {
  if (fila && esReal(realesTiposBloqueo, fila.id)) {
    const nueva = await updateTipoBloqueo(loadToken(), fila.id, datos);
    realesTiposBloqueo.set(nueva.id, nueva);
    combinarTiposBloqueo();
    return nueva;
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    tiposBloqueoStore.set((list) => list.map((t) => (t.id === fila.id ? nueva : t)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'TipoBloqueo',
      entidadId: fila.id,
      resumen: `Tipo de bloqueo «${datos.nombre}»`,
    });
    return nueva;
  }
  const creada = await createTipoBloqueo(loadToken(), datos);
  realesTiposBloqueo.set(creada.id, creada);
  combinarTiposBloqueo();
  return creada;
}

export async function bajaTipoBloqueo(fila: TipoBloqueo): Promise<TipoBloqueo> {
  if (esReal(realesTiposBloqueo, fila.id)) {
    const nueva = await deactivateTipoBloqueo(loadToken(), fila.id);
    realesTiposBloqueo.set(nueva.id, nueva);
    combinarTiposBloqueo();
    return nueva;
  }
  const nueva = { ...fila, estado: 'inactivo' };
  tiposBloqueoStore.set((list) => list.map((t) => (t.id === fila.id ? nueva : t)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'TipoBloqueo',
    entidadId: fila.id,
    resumen: `Baja lógica del tipo «${fila.nombre}»`,
  });
  return nueva;
}

export async function guardarPeriodo(
  fila: PeriodoInhabilitado | null,
  datos: PeriodoInhabilitadoCreate,
): Promise<PeriodoInhabilitado> {
  if (fila && esReal(realesPeriodos, fila.id)) {
    const nueva = await updatePeriodoInhabilitado(loadToken(), fila.id, datos);
    realesPeriodos.set(nueva.id, nueva);
    combinarPeriodos();
    return nueva;
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    periodosStore.set((list) => list.map((p) => (p.id === fila.id ? nueva : p)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'PeriodoInhabilitado',
      entidadId: fila.id,
      resumen: `Periodo «${datos.motivo}»`,
    });
    return nueva;
  }
  const creada = await createPeriodoInhabilitado(loadToken(), datos);
  realesPeriodos.set(creada.id, creada);
  combinarPeriodos();
  return creada;
}

/** REC-30 paso 7: bloqueo por espacio o grupo (A22 advierte, no impide). */
export async function guardarBloqueoEspacio(
  fila: BloqueoAgenda | null,
  datos: BloqueoEspacioCreate,
): Promise<BloqueoAgenda> {
  if (fila && esReal(realesBloqueos, fila.id)) {
    const nueva = await updateBloqueoAgenda(loadToken(), fila.id, datos);
    realesBloqueos.set(nueva.id, nueva);
    combinarBloqueos();
    return nueva;
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    bloqueosStore.set((list) => list.map((b) => (b.id === fila.id ? nueva : b)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'BloqueoAgenda',
      entidadId: fila.id,
      resumen: `Bloqueo «${datos.motivo}»`,
    });
    return nueva;
  }
  const creada = await createBloqueoEspacio(loadToken(), datos);
  realesBloqueos.set(creada.id, creada);
  combinarBloqueos();
  return creada;
}

export async function bajaBloqueoEspacio(fila: BloqueoAgenda): Promise<BloqueoAgenda> {
  if (esReal(realesBloqueos, fila.id)) {
    const nueva = await deactivateBloqueoAgenda(loadToken(), fila.id);
    realesBloqueos.set(nueva.id, nueva);
    combinarBloqueos();
    return nueva;
  }
  const nueva = { ...fila, estado: 'inactivo' };
  bloqueosStore.set((list) => list.map((b) => (b.id === fila.id ? nueva : b)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'BloqueoAgenda',
    entidadId: fila.id,
    resumen: `Baja lógica del bloqueo «${fila.motivo}»`,
  });
  return nueva;
}

/* ─── Disponibilidad y ausencias por profesional ─────────── */

export async function guardarDisponibilidad(
  profesionalId: string,
  fila: DisponibilidadProfesional | null,
  datos: DisponibilidadProfesionalCreate,
): Promise<DisponibilidadProfesional> {
  if (fila && esReal(realesDisponibilidades, fila.id)) {
    return updateDisponibilidadProfesional(loadToken(), profesionalId, fila.id, datos);
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    disponibilidadesStore.set((list) => list.map((d) => (d.id === fila.id ? nueva : d)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'DisponibilidadProfesional',
      entidadId: fila.id,
      resumen: `Disponibilidad ${datos.dia_semana}`,
    });
    return nueva;
  }
  return createDisponibilidadProfesional(loadToken(), profesionalId, datos);
}

export async function bajaDisponibilidad(
  profesionalId: string,
  fila: DisponibilidadProfesional,
): Promise<DisponibilidadProfesional> {
  if (esReal(realesDisponibilidades, fila.id)) {
    return deactivateDisponibilidadProfesional(loadToken(), profesionalId, fila.id);
  }
  const nueva = { ...fila, estado: 'inactivo' };
  disponibilidadesStore.set((list) => list.map((d) => (d.id === fila.id ? nueva : d)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'DisponibilidadProfesional',
    entidadId: fila.id,
    resumen: `Baja de la disponibilidad ${fila.dia_semana}`,
  });
  return nueva;
}

/** A19: registrar ausencia recalcula; no se ofrece reagendación (G12 residuo). */
export async function guardarAusencia(
  profesionalId: string,
  fila: AusenciaProfesional | null,
  datos: AusenciaProfesionalCreate,
): Promise<AusenciaProfesional> {
  if (fila && esReal(realesAusencias, fila.id)) {
    return updateAusenciaProfesional(loadToken(), profesionalId, fila.id, datos);
  }
  if (fila) {
    const nueva = { ...fila, ...datos };
    ausenciasStore.set((list) => list.map((a) => (a.id === fila.id ? nueva : a)));
    logAudit({
      modulo: 'Agenda',
      accion: 'MODIFICAR',
      entidad: 'AusenciaProfesional',
      entidadId: fila.id,
      resumen: `Ausencia «${datos.motivo}»`,
    });
    return nueva;
  }
  return createAusenciaProfesional(loadToken(), profesionalId, datos);
}

export async function bajaAusencia(
  profesionalId: string,
  fila: AusenciaProfesional,
): Promise<AusenciaProfesional> {
  if (esReal(realesAusencias, fila.id)) {
    return deactivateAusenciaProfesional(loadToken(), profesionalId, fila.id);
  }
  const nueva = { ...fila, estado: 'inactivo' };
  ausenciasStore.set((list) => list.map((a) => (a.id === fila.id ? nueva : a)));
  logAudit({
    modulo: 'Agenda',
    accion: 'DESACTIVAR',
    entidad: 'AusenciaProfesional',
    entidadId: fila.id,
    resumen: `Baja de la ausencia «${fila.motivo}»`,
  });
  return nueva;
}
