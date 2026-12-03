/**
 * Agenda demo dataset and screen model (A-16/A-17 bridge source).
 *
 * The five agenda screens (REC-U01..U04, U10) read these stores; the bridge in
 * `data/agenda.ts` puts real backend rows **above** the demo rows, deduplicated
 * by each entity's natural key, exactly like `data/pacientes.ts` does for
 * patients. A fresh database still shows the delivered prototype's agenda.
 *
 * The prototype froze its operating date at `HOY` (19/10/2026, see
 * `sigemi/core.tsx`); the demo rows are anchored there so the grid opens with
 * content, the same way every other demo module of the delivery does.
 *
 * Availability is NOT part of this dataset (A15): the selection grids consume
 * `GET /agenda/disponibilidad` and show the transport error state while the
 * endpoint does not answer. No client-side recomputation of the formula.
 */

import { createStore, HOY } from '../screens/sigemi/core';
import type {
  AusenciaProfesional,
  BloqueoAgenda,
  ConfiguracionAgenda,
  DisponibilidadProfesional,
  EspacioAtencion,
  GrupoEspacio,
  PeriodoInhabilitado,
  ProfesionalAgenda,
  TipoBloqueo,
  TurnoAgenda,
} from '../api/agenda';

/* ─── Fechas y horas ─────────────────────────────────────── */

const p2 = (n: number) => String(n).padStart(2, '0');

/** `Date` → `YYYY-MM-DD` (local, no timezone). */
export function isoDe(d: Date): string {
  return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
}

/** The prototype's operating date, as `YYYY-MM-DD`. */
export const HOY_ISO = isoDe(HOY);

/** `YYYY-MM-DD` → `dd/mm/yyyy`. */
export function fechaAr(iso: string): string {
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
}

/** `YYYY-MM-DDTHH:mm` → `HH:mm`. */
export const horaDe = (fechaHora: string): string => fechaHora.slice(11, 16);

/** `YYYY-MM-DDTHH:mm` → `YYYY-MM-DD`. */
export const fechaDe = (fechaHora: string): string => fechaHora.slice(0, 10);

/** `HH:MM` → minutes since midnight. */
export const aMinutos = (hora: string): number => {
  const [h, m] = hora.split(':').map(Number);
  return h * 60 + m;
};

/** Minutes since midnight → `HH:MM`. */
export const deMinutos = (min: number): string => `${p2(Math.floor(min / 60))}:${p2(min % 60)}`;

/** `YYYY-MM-DD` plus n days. */
export function agregarDias(iso: string, dias: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  const fecha = new Date(y, m - 1, d + dias);
  return isoDe(fecha);
}

const CODIGOS_DIA = ['D', 'L', 'M', 'X', 'J', 'V', 'S'] as const;

/** Level-3 single-letter weekday code of a `YYYY-MM-DD` date. */
export const diaSemana = (iso: string): string => {
  const [y, m, d] = iso.split('-').map(Number);
  return CODIGOS_DIA[new Date(y, m - 1, d).getDay()];
};

export const DIAS_HABILES: { codigo: string; etiqueta: string }[] = [
  { codigo: 'L', etiqueta: 'Lunes' },
  { codigo: 'M', etiqueta: 'Martes' },
  { codigo: 'X', etiqueta: 'Miércoles' },
  { codigo: 'J', etiqueta: 'Jueves' },
  { codigo: 'V', etiqueta: 'Viernes' },
  { codigo: 'S', etiqueta: 'Sábado' },
  { codigo: 'D', etiqueta: 'Domingo' },
];

const NOMBRE_DIA = ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'] as const;

/** `YYYY-MM-DD` → «Lunes 19/10/2026». */
export function etiquetaDia(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  return `${NOMBRE_DIA[new Date(y, m - 1, d).getDay()]} ${fechaAr(iso)}`;
}

/** Monday of the week a `YYYY-MM-DD` date belongs to. */
export function inicioDeSemana(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number);
  const fecha = new Date(y, m - 1, d);
  return agregarDias(iso, -(fecha.getDay() === 0 ? 6 : fecha.getDay() - 1));
}

/** First day of the month a `YYYY-MM-DD` date belongs to. */
export function inicioDeMes(iso: string): string {
  return `${iso.slice(0, 7)}-01`;
}

/** Last day of the month a `YYYY-MM-DD` date belongs to. */
export function finDeMes(iso: string): string {
  const [y, m] = iso.split('-').map(Number);
  return isoDe(new Date(y, m, 0));
}

/* ─── Franjas derivadas de la configuración ──────────────── */

export interface Franja {
  horaInicio: string;
  horaFin: string;
}

/**
 * Blocks of one day derived from `configuracion_agenda` (REC-U06 paso 2: the
 * grid shows «bloques horarios ocupados y libres»). Returns `[]` on a
 * non-working day. This is presentation geometry only: what is *free* inside
 * each block is decided by the backend (A15) or shown from the loaded rows.
 */
export function construirFranjas(config: ConfiguracionAgenda, fechaIso: string): Franja[] {
  if (!config.dias_habiles.includes(diaSemana(fechaIso))) {
    return [];
  }
  const paso = config.duracion_turno + config.intervalo_entre_turnos;
  const franjas: Franja[] = [];
  const tramos: { desde: string | null; hasta: string | null }[] = [
    { desde: config.horario_inicio_manana, hasta: config.horario_fin_manana },
    { desde: config.horario_inicio_tarde, hasta: config.horario_fin_tarde },
  ];
  for (const tramo of tramos) {
    if (!tramo.desde || !tramo.hasta) {
      continue;
    }
    for (let inicio = aMinutos(tramo.desde); inicio + config.duracion_turno <= aMinutos(tramo.hasta); inicio += paso) {
      franjas.push({
        horaInicio: deMinutos(inicio),
        horaFin: deMinutos(inicio + config.duracion_turno),
      });
    }
  }
  return franjas;
}

/** Whether a bloqueo/periodo row covers a whole `YYYY-MM-DD` date. */
export function cubreFecha(
  fila: { fecha_inicio: string; fecha_fin: string },
  fechaIso: string,
): boolean {
  return fila.fecha_inicio <= fechaIso && fechaIso <= fila.fecha_fin;
}

/** Whether a bloqueo/periodo row covers an `HH:MM` time on a covered date. */
export function cubreHora(fila: { hora_inicio: string | null; hora_fin: string | null }, hora: string): boolean {
  if (!fila.hora_inicio || !fila.hora_fin) {
    return true; // whole day
  }
  const m = aMinutos(hora);
  return aMinutos(fila.hora_inicio) <= m && m < aMinutos(fila.hora_fin);
}

/* ─── Estados de turno (catálogo cerrado del nivel 3) ─────── */

export const ETIQUETA_ESTADO: Record<TurnoAgenda['estado'], string> = {
  confirmado: 'Confirmado',
  pendiente: 'Pendiente',
  cancelado: 'Cancelado',
  atendido: 'Atendido',
  no_asistio: 'No asistió',
};

/** Tono de `Pill` por estado. */
export const TONO_ESTADO: Record<TurnoAgenda['estado'], 'blue' | 'gray' | 'red' | 'green' | 'amber'> = {
  confirmado: 'blue',
  pendiente: 'gray',
  cancelado: 'red',
  atendido: 'green',
  no_asistio: 'amber',
};

/** REC-08 exc paso 6 / A17: a turno that still occupies the agenda. */
export const esActivo = (turno: TurnoAgenda): boolean =>
  turno.estado === 'confirmado' || turno.estado === 'pendiente';

/** Natural key of a turno row: same patient at the same slot is the same row. */
export const claveTurno = (turno: TurnoAgenda): string => `${turno.fecha_hora}|${turno.paciente_dni}`;

/* ─── Dataset demo ────────────────────────────────────────── */

const CONFIG_DEMO: ConfiguracionAgenda = {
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

const TIPOS_BLOQUEO_DEMO: TipoBloqueo[] = [
  { id: 'demo-tb-1', nombre: 'Feriado', descripcion: 'Día no laborable nacional o provincial', estado: 'activo' },
  { id: 'demo-tb-2', nombre: 'Mantenimiento', descripcion: 'Mantenimiento de equipos o infraestructura', estado: 'activo' },
  { id: 'demo-tb-3', nombre: 'Capacitación', descripcion: 'Actividad académica del laboratorio', estado: 'activo' },
];

const GRUPOS_DEMO: GrupoEspacio[] = [
  { id: 'demo-ge-1', nombre: 'Planta baja', descripcion: 'Consultorios de atención ambulatoria', estado: 'activo' },
  { id: 'demo-ge-2', nombre: 'Primer piso', descripcion: 'Área de toma de muestras', estado: 'activo' },
];

const ESPACIOS_DEMO: EspacioAtencion[] = [
  { id: 'demo-ea-1', nombre: 'Consultorio 1', tipo_espacio: 'consultorio', capacidad_paralela: 1, grupo_espacio_id: 'demo-ge-1', grupo_espacio_nombre: 'Planta baja', descripcion: 'Atención de micosis superficiales', estado: 'activo' },
  { id: 'demo-ea-2', nombre: 'Consultorio 2', tipo_espacio: 'consultorio', capacidad_paralela: 1, grupo_espacio_id: 'demo-ge-1', grupo_espacio_nombre: 'Planta baja', descripcion: null, estado: 'activo' },
  { id: 'demo-ea-3', nombre: 'Box de toma de muestras', tipo_espacio: 'box_toma_muestra', capacidad_paralela: 2, grupo_espacio_id: 'demo-ge-2', grupo_espacio_nombre: 'Primer piso', descripcion: 'Toma de material para micosis profundas', estado: 'activo' },
];

const PERIODOS_DEMO: PeriodoInhabilitado[] = [
  {
    id: 'demo-pi-1',
    tipo_bloqueo_id: 'demo-tb-2',
    tipo_bloqueo_nombre: 'Mantenimiento',
    fecha_inicio: '2026-10-21',
    fecha_fin: '2026-10-21',
    hora_inicio: null,
    hora_fin: null,
    motivo: 'Mantenimiento programado de la campana de flujo laminar',
    recurrencia: 'ninguna',
    estado: 'activo',
  },
];

/** Bloqueos de día/franja sin espacio: los crea REC-U01 (A13). */
const BLOQUEOS_DEMO: BloqueoAgenda[] = [
  {
    id: 'demo-ba-1',
    tipo_bloqueo_id: 'demo-tb-3',
    tipo_bloqueo_nombre: 'Capacitación',
    espacio_id: null,
    grupo_espacio_id: null,
    fecha_inicio: '2026-10-22',
    fecha_fin: '2026-10-22',
    hora_inicio: '16:00',
    hora_fin: '19:00',
    motivo: 'Reunión de staff del laboratorio',
    estado: 'activo',
  },
];

const PROFESIONALES_DEMO: ProfesionalAgenda[] = [
  { id: 'demo-pr-1', usuario_id: 'demo-us-1', nombre: 'Claudia B.', apellido: 'Ramírez', matricula: 'MQR-31421', especialidad: 'Micología clínica' },
];

const DISPONIBILIDADES_DEMO: DisponibilidadProfesional[] = [
  { id: 'demo-dp-1', profesional_id: 'demo-pr-1', dia_semana: 'L', horario_inicio_manana: '08:00', horario_fin_manana: '12:30', horario_inicio_tarde: null, horario_fin_tarde: null, max_turnos_por_franja: 2, estado: 'activo' },
  { id: 'demo-dp-2', profesional_id: 'demo-pr-1', dia_semana: 'X', horario_inicio_manana: '08:00', horario_fin_manana: '12:30', horario_inicio_tarde: '16:00', horario_fin_tarde: '19:30', max_turnos_por_franja: 2, estado: 'activo' },
  { id: 'demo-dp-3', profesional_id: 'demo-pr-1', dia_semana: 'V', horario_inicio_manana: null, horario_fin_manana: null, horario_inicio_tarde: '16:00', horario_fin_tarde: '19:30', max_turnos_por_franja: 1, estado: 'activo' },
];

const AUSENCIAS_DEMO: AusenciaProfesional[] = [
  { id: 'demo-ap-1', profesional_id: 'demo-pr-1', fecha_inicio: '2026-10-28', fecha_fin: '2026-10-30', hora_inicio: null, hora_fin: null, motivo: 'Jornada de la Asociación Misionesa de Micología', estado: 'activo' },
];

const T = (
  id: string,
  fechaHora: string,
  estado: TurnoAgenda['estado'],
  dni: string,
  nombre: string,
  apellido: string,
  tipo: string,
  extra: Partial<TurnoAgenda> = {},
): TurnoAgenda => ({
  id,
  fecha_hora: fechaHora,
  estado,
  paciente_id: `demo-pac-${dni.replace(/\./g, '')}`,
  paciente_dni: dni,
  paciente_nombre: nombre,
  paciente_apellido: apellido,
  paciente_nivel_registro: 'completo',
  tipo_analisis_id: null,
  tipo_analisis_nombre: tipo,
  profesional_id: null,
  serie_id: null,
  reprogramaciones: 0,
  motivo_inasistencia: null,
  ...extra,
});

/** Semana operativa del prototipo: lunes 19 a viernes 23 de octubre de 2026. */
const TURNOS_DEMO: TurnoAgenda[] = [
  T('demo-t101', '2026-10-19T08:00', 'atendido', '27.384.901', 'Claudia B.', 'Ramírez', 'Micosis ungueal'),
  T('demo-t102', '2026-10-19T08:40', 'confirmado', '33.210.005', 'Luis A.', 'Gómez Torres', 'Micosis superficial'),
  T('demo-t103', '2026-10-19T09:20', 'pendiente', '20.771.442', 'Ana M.', 'Pereyra', 'Micosis profunda'),
  T('demo-t104', '2026-10-19T10:00', 'no_asistio', '18.902.673', 'Marcelo F.', 'Juárez', 'Micosis superficial', { motivo_inasistencia: 'No se presentó sin avisar' }),
  T('demo-t105', '2026-10-19T11:20', 'confirmado', '35.448.120', 'Beatriz N.', 'Torres', 'Micosis profunda', { reprogramaciones: 2 }),
  T('demo-t106', '2026-10-19T16:40', 'cancelado', '22.116.759', 'Pablo O.', 'Rodríguez', 'Micosis ungueal'),
  // Alta temprana del prototipo: registro incompleto (REC-15 paso 6).
  T('demo-t107', '2026-10-19T17:20', 'confirmado', '43.007.661', 'Inés P.', 'Navarro', 'Micosis profunda', { paciente_nivel_registro: 'temprano' }),
  T('demo-t108', '2026-10-20T08:00', 'confirmado', '29.553.314', 'Sofía L.', 'Medina', 'Micosis superficial'),
  T('demo-t109', '2026-10-20T09:20', 'confirmado', '26.040.516', 'Tomás G.', 'Herrera', 'Micosis ungueal'),
  T('demo-t110', '2026-10-23T10:00', 'pendiente', '31.879.003', 'Elena V.', 'Castro', 'Micosis profunda'),
];

/* ─── Stores ─────────────────────────────────────────────── */

export const turnosStore = createStore<TurnoAgenda[]>(TURNOS_DEMO);
export const bloqueosStore = createStore<BloqueoAgenda[]>(BLOQUEOS_DEMO);
export const periodosStore = createStore<PeriodoInhabilitado[]>(PERIODOS_DEMO);
export const configStore = createStore<ConfiguracionAgenda>(CONFIG_DEMO);
export const espaciosStore = createStore<EspacioAtencion[]>(ESPACIOS_DEMO);
export const gruposStore = createStore<GrupoEspacio[]>(GRUPOS_DEMO);
export const tiposBloqueoStore = createStore<TipoBloqueo[]>(TIPOS_BLOQUEO_DEMO);
export const profesionalesStore = createStore<ProfesionalAgenda[]>(PROFESIONALES_DEMO);
export const disponibilidadesStore = createStore<DisponibilidadProfesional[]>(DISPONIBILIDADES_DEMO);
export const ausenciasStore = createStore<AusenciaProfesional[]>(AUSENCIAS_DEMO);

/** The seed captured before the first hydration replaces a store. */
export const SEMILLA = {
  turnos: TURNOS_DEMO,
  bloqueos: BLOQUEOS_DEMO,
  periodos: PERIODOS_DEMO,
  espacios: ESPACIOS_DEMO,
  grupos: GRUPOS_DEMO,
  tiposBloqueo: TIPOS_BLOQUEO_DEMO,
  profesionales: PROFESIONALES_DEMO,
  disponibilidades: DISPONIBILIDADES_DEMO,
  ausencias: AUSENCIAS_DEMO,
} as const;