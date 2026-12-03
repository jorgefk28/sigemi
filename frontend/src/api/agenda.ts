import { apiRequest, buildQuery, type Paginated } from './http';

/**
 * Agenda API (UCE-REC-06/07/08/15/20/21/22/24/27/30).
 *
 * **Proposed contract** (feature doc `## Screens`, «Paso 3 (cerrado)»): none of
 * these endpoints exists yet. T4b builds the backend from the same specs; if a
 * name or shape changes, the correction is recorded in the feature doc `## Log`.
 * Field names follow level 3 exactly (`backend/app/models/agenda.py`):
 * `fecha_hora`, `reprogramaciones`, `motivo_inasistencia`, `dias_habiles`
 * (single-letter weekday codes), `horario_inicio_manana`, …
 *
 * The availability formula is backend-only (A15): `GET /agenda/disponibilidad`
 * composes configuración + periodos + bloqueos + turnos reservados + capa
 * profesional, and this client never recomputes it.
 */

/* ─── Turnos ─────────────────────────────────────────────── */

/** `turno.estado` (level 3, `TurnoEstado`). */
export type EstadoTurno =
  | 'confirmado'
  | 'pendiente'
  | 'cancelado'
  | 'atendido'
  | 'no_asistio';

export interface TurnoAgenda {
  id: string;
  /** Local `YYYY-MM-DDTHH:mm`. */
  fecha_hora: string;
  estado: EstadoTurno;
  paciente_id: string;
  paciente_dni: string;
  paciente_nombre: string;
  paciente_apellido: string;
  /** Proposed: lets REC-U01 apply REC-15 paso 6 without a second request. */
  paciente_nivel_registro: 'completo' | 'temprano';
  tipo_analisis_id: string | null;
  tipo_analisis_nombre: string | null;
  profesional_id: string | null;
  serie_id: string | null;
  reprogramaciones: number;
  motivo_inasistencia: string | null;
}

/** `bloqueo_agenda`, as the grid sees it (REC-08 paso 7). */
export interface BloqueoAgenda {
  id: string;
  tipo_bloqueo_id: string | null;
  tipo_bloqueo_nombre: string | null;
  espacio_id: string | null;
  grupo_espacio_id: string | null;
  /** Calendar dates, `YYYY-MM-DD`. */
  fecha_inicio: string;
  fecha_fin: string;
  /** `HH:MM`; absent means the whole day. */
  hora_inicio: string | null;
  hora_fin: string | null;
  motivo: string;
  estado: string;
}

/** `periodo_inhabilitado` (REC-30 paso 6). */
export interface PeriodoInhabilitado {
  id: string;
  tipo_bloqueo_id: string | null;
  tipo_bloqueo_nombre: string | null;
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio: string | null;
  hora_fin: string | null;
  motivo: string;
  recurrencia: 'ninguna' | 'semanal' | 'anual';
  estado: string;
}

/**
 * Windowed agenda view (REC-06 paso 2: «bloques horarios ocupados y libres»).
 * Parameterised by dates, not by `limit`/`offset`, so it is not a paged list.
 */
export interface AgendaVentana {
  turnos: TurnoAgenda[];
  bloqueos: BloqueoAgenda[];
  periodos: PeriodoInhabilitado[];
}

export interface AgendaFiltros {
  /** Calendar dates, `YYYY-MM-DD`. */
  desde: string;
  hasta: string;
  /** REC-06 paso 4: exact, normalised match. */
  dni?: string;
  estado?: EstadoTurno;
}

export function getAgenda(token: string | null, filtros: AgendaFiltros): Promise<AgendaVentana> {
  const query = buildQuery({
    desde: filtros.desde,
    hasta: filtros.hasta,
    dni: filtros.dni,
    estado: filtros.estado,
  });
  return apiRequest<AgendaVentana>(`/agenda?${query}`, { token });
}

/* ─── Disponibilidad (A15 / A16) ──────────────────────────── */

/** One free block of the shared availability formula. */
export interface FranjaDisponibilidad {
  /** Calendar date, `YYYY-MM-DD`. */
  fecha: string;
  hora_inicio: string;
  hora_fin: string;
  /** Free capacity of the block (spaces run in parallel). */
  cupos: number;
}

export interface DisponibilidadFiltros {
  desde: string;
  hasta: string;
  /** Layer 5 applies only when the turno has a professional assigned (A15). */
  profesional_id?: string;
}

export function getDisponibilidad(
  token: string | null,
  filtros: DisponibilidadFiltros,
): Promise<{ items: FranjaDisponibilidad[] }> {
  const query = buildQuery({
    desde: filtros.desde,
    hasta: filtros.hasta,
    profesional_id: filtros.profesional_id,
  });
  return apiRequest<{ items: FranjaDisponibilidad[] }>(`/agenda/disponibilidad?${query}`, {
    token,
  });
}

/**
 * Suggested date of each toma of a series (REC-24 paso 4: the periodicity of
 * the study is backend knowledge). Proposed read next to the serie write.
 */
export function getPlanSerie(
  token: string | null,
  filtros: { tipo_analisis_id: string; cantidad: number; desde: string },
): Promise<{ tomas: { toma: number; fecha_sugerida: string }[] }> {
  const query = buildQuery({
    tipo_analisis_id: filtros.tipo_analisis_id,
    cantidad: filtros.cantidad,
    desde: filtros.desde,
  });
  return apiRequest<{ tomas: { toma: number; fecha_sugerida: string }[] }>(
    `/agenda/plan-serie?${query}`,
    { token },
  );
}

/* ─── Escrituras sobre turnos ────────────────────────────── */

/** REC-20 pasos 5-6: patient, franja and study type. Nothing else is asked. */
export interface TurnoCreate {
  paciente_id: string;
  /** Local `YYYY-MM-DDTHH:mm`. */
  fecha_hora: string;
  tipo_analisis_id: string;
}

export function createTurno(token: string | null, datos: TurnoCreate): Promise<TurnoAgenda> {
  return apiRequest<TurnoAgenda>('/turnos', { method: 'POST', token, body: datos });
}

/** REC-15: `presente` marks `atendido`; `ausente` frees the block (REC-04). */
export function registrarAsistencia(
  token: string | null,
  id: string,
  datos: { asistencia: 'presente' | 'ausente'; motivo_inasistencia?: string },
): Promise<TurnoAgenda> {
  return apiRequest<TurnoAgenda>(`/turnos/${id}/asistencia`, {
    method: 'POST',
    token,
    body: datos,
  });
}

/** REC-21: logical cancellation. No motivo (A21). */
export function cancelarTurno(token: string | null, id: string): Promise<TurnoAgenda> {
  return apiRequest<TurnoAgenda>(`/turnos/${id}/cancelar`, { method: 'POST', token });
}

/** REC-22: new franja; `reprogramaciones` increments on the backend. */
export function reprogramarTurno(
  token: string | null,
  id: string,
  datos: { fecha_hora: string },
): Promise<TurnoAgenda> {
  return apiRequest<TurnoAgenda>(`/turnos/${id}/reprogramar`, {
    method: 'POST',
    token,
    body: datos,
  });
}

/** REC-24 paso 6: the N turnos are created in one transaction, linked by `serie_id`. */
export interface SerieCreate {
  paciente_id: string;
  tipo_analisis_id: string;
  tomas: { fecha_hora: string }[];
}

export function createSerie(
  token: string | null,
  datos: SerieCreate,
): Promise<{ serie_id: string; turnos: TurnoAgenda[] }> {
  return apiRequest<{ serie_id: string; turnos: TurnoAgenda[] }>('/turnos-seriados', {
    method: 'POST',
    token,
    body: datos,
  });
}

/* ─── Bloqueos de día/franja (REC-U01; A13) ───────────────── */

/**
 * REC-08: block without `espacio_id`/`grupo_espacio_id`. `tipo_bloqueo_id` is
 * NOT NULL in level 3, so the dialog asks for it even though REC-08 is silent.
 */
export interface BloqueoDiaFranjaCreate {
  tipo_bloqueo_id: string;
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio?: string | null;
  hora_fin?: string | null;
  motivo: string;
}

export function createBloqueoDiaFranja(
  token: string | null,
  datos: BloqueoDiaFranjaCreate,
): Promise<BloqueoAgenda> {
  return apiRequest<BloqueoAgenda>('/bloqueos-agenda', { method: 'POST', token, body: datos });
}

/** REC-27: the backend rejects a range that is not blocked (exc paso 6). */
export function desbloquearBloqueo(token: string | null, id: string): Promise<BloqueoAgenda> {
  return apiRequest<BloqueoAgenda>(`/bloqueos-agenda/${id}/desbloquear`, {
    method: 'POST',
    token,
  });
}

/* ─── Configuración de agenda (REC-U10 General) ──────────── */

/** `configuracion_agenda` (level 3); `usuario_modificacion_id` is backend-owned. */
export interface ConfiguracionAgenda {
  id: string;
  /** Single-letter weekday codes (`DiaSemana`): 'L', 'M', 'X', 'J', 'V', 'S', 'D'. */
  dias_habiles: string[];
  horario_inicio_manana: string;
  horario_fin_manana: string;
  horario_inicio_tarde: string | null;
  horario_fin_tarde: string | null;
  duracion_turno: number;
  intervalo_entre_turnos: number;
  max_turnos_por_franja: number;
  fecha_modificacion: string | null;
}

export type ConfiguracionAgendaUpdate = Omit<
  ConfiguracionAgenda,
  'id' | 'fecha_modificacion'
>;

export function getConfiguracionAgenda(token: string | null): Promise<ConfiguracionAgenda> {
  return apiRequest<ConfiguracionAgenda>('/configuracion-agenda', { token });
}

export function updateConfiguracionAgenda(
  token: string | null,
  datos: ConfiguracionAgendaUpdate,
): Promise<ConfiguracionAgenda> {
  return apiRequest<ConfiguracionAgenda>('/configuracion-agenda', {
    method: 'PUT',
    token,
    body: datos,
  });
}

/* ─── Espacios y grupos (REC-30 paso 4) ───────────────────── */

export interface GrupoEspacio {
  id: string;
  nombre: string;
  descripcion: string | null;
  estado: string;
}

export interface EspacioAtencion {
  id: string;
  nombre: string;
  /** Level-3 `TipoEspacio`: 'consultorio' | 'box_toma_muestra'. */
  tipo_espacio: string;
  capacidad_paralela: number;
  grupo_espacio_id: string | null;
  grupo_espacio_nombre: string | null;
  descripcion: string | null;
  estado: string;
}

export interface EspacioCreate {
  nombre: string;
  tipo_espacio: string;
  capacidad_paralela: number;
  grupo_espacio_id?: string | null;
  descripcion?: string | null;
}

export interface GrupoEspacioCreate {
  nombre: string;
  descripcion?: string | null;
}

/** Repository convention: 20 per page, capped at 100 by the backend. */
export const AGENDA_PAGE_SIZE = 20;

export function listEspacios(
  token: string | null,
  filtros: { estado?: string; limit?: number; offset?: number } = {},
): Promise<Paginated<EspacioAtencion>> {
  const query = buildQuery({
    estado: filtros.estado,
    limit: filtros.limit ?? AGENDA_PAGE_SIZE,
    offset: filtros.offset ?? 0,
  });
  return apiRequest<Paginated<EspacioAtencion>>(`/espacios-atencion?${query}`, { token });
}

export function createEspacio(token: string | null, datos: EspacioCreate): Promise<EspacioAtencion> {
  return apiRequest<EspacioAtencion>('/espacios-atencion', { method: 'POST', token, body: datos });
}

export function updateEspacio(
  token: string | null,
  id: string,
  cambios: Partial<EspacioCreate>,
): Promise<EspacioAtencion> {
  return apiRequest<EspacioAtencion>(`/espacios-atencion/${id}`, {
    method: 'PATCH',
    token,
    body: cambios,
  });
}

export function deactivateEspacio(token: string | null, id: string): Promise<EspacioAtencion> {
  return apiRequest<EspacioAtencion>(`/espacios-atencion/${id}/baja`, { method: 'POST', token });
}

export function listGruposEspacio(token: string | null): Promise<Paginated<GrupoEspacio>> {
  return apiRequest<Paginated<GrupoEspacio>>(`/grupos-espacio?limit=100&offset=0`, { token });
}

export function createGrupoEspacio(
  token: string | null,
  datos: GrupoEspacioCreate,
): Promise<GrupoEspacio> {
  return apiRequest<GrupoEspacio>('/grupos-espacio', { method: 'POST', token, body: datos });
}

export function updateGrupoEspacio(
  token: string | null,
  id: string,
  cambios: Partial<GrupoEspacioCreate>,
): Promise<GrupoEspacio> {
  return apiRequest<GrupoEspacio>(`/grupos-espacio/${id}`, { method: 'PATCH', token, body: cambios });
}

export function deactivateGrupoEspacio(token: string | null, id: string): Promise<GrupoEspacio> {
  return apiRequest<GrupoEspacio>(`/grupos-espacio/${id}/baja`, { method: 'POST', token });
}

/* ─── Tipos de bloqueo (REC-30 paso 5) ─────────────────────── */

export interface TipoBloqueo {
  id: string;
  nombre: string;
  descripcion: string | null;
  estado: string;
}

export interface TipoBloqueoCreate {
  nombre: string;
  descripcion?: string | null;
}

export function listTiposBloqueo(token: string | null): Promise<Paginated<TipoBloqueo>> {
  return apiRequest<Paginated<TipoBloqueo>>(`/tipos-bloqueo?limit=100&offset=0`, { token });
}

export function createTipoBloqueo(
  token: string | null,
  datos: TipoBloqueoCreate,
): Promise<TipoBloqueo> {
  return apiRequest<TipoBloqueo>('/tipos-bloqueo', { method: 'POST', token, body: datos });
}

export function updateTipoBloqueo(
  token: string | null,
  id: string,
  cambios: Partial<TipoBloqueoCreate>,
): Promise<TipoBloqueo> {
  return apiRequest<TipoBloqueo>(`/tipos-bloqueo/${id}`, { method: 'PATCH', token, body: cambios });
}

export function deactivateTipoBloqueo(token: string | null, id: string): Promise<TipoBloqueo> {
  return apiRequest<TipoBloqueo>(`/tipos-bloqueo/${id}/baja`, { method: 'POST', token });
}

/* ─── Periodos inhabilitados (REC-30 paso 6) ──────────────── */

/** Alta y edición only (the spec names no baja for periodos). */
export interface PeriodoInhabilitadoCreate {
  tipo_bloqueo_id: string;
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio?: string | null;
  hora_fin?: string | null;
  motivo: string;
  recurrencia: 'ninguna' | 'semanal' | 'anual';
}

export function listPeriodosInhabilitados(
  token: string | null,
): Promise<Paginated<PeriodoInhabilitado>> {
  return apiRequest<Paginated<PeriodoInhabilitado>>(`/periodos-inhabilitados?limit=100&offset=0`, {
    token,
  });
}

export function createPeriodoInhabilitado(
  token: string | null,
  datos: PeriodoInhabilitadoCreate,
): Promise<PeriodoInhabilitado> {
  return apiRequest<PeriodoInhabilitado>('/periodos-inhabilitados', {
    method: 'POST',
    token,
    body: datos,
  });
}

export function updatePeriodoInhabilitado(
  token: string | null,
  id: string,
  cambios: Partial<PeriodoInhabilitadoCreate>,
): Promise<PeriodoInhabilitado> {
  return apiRequest<PeriodoInhabilitado>(`/periodos-inhabilitados/${id}`, {
    method: 'PATCH',
    token,
    body: cambios,
  });
}

/* ─── Bloqueos por espacio o grupo (REC-30 paso 7; A13/A22) ── */

export interface BloqueoEspacioCreate {
  tipo_bloqueo_id: string;
  espacio_id?: string | null;
  grupo_espacio_id?: string | null;
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio?: string | null;
  hora_fin?: string | null;
  motivo: string;
}

export function listBloqueosAgenda(token: string | null): Promise<Paginated<BloqueoAgenda>> {
  return apiRequest<Paginated<BloqueoAgenda>>(`/bloqueos-agenda?limit=100&offset=0`, { token });
}

export function createBloqueoEspacio(
  token: string | null,
  datos: BloqueoEspacioCreate,
): Promise<BloqueoAgenda> {
  return apiRequest<BloqueoAgenda>('/bloqueos-agenda', { method: 'POST', token, body: datos });
}

export function updateBloqueoAgenda(
  token: string | null,
  id: string,
  cambios: Partial<BloqueoEspacioCreate>,
): Promise<BloqueoAgenda> {
  return apiRequest<BloqueoAgenda>(`/bloqueos-agenda/${id}`, { method: 'PATCH', token, body: cambios });
}

export function deactivateBloqueoAgenda(token: string | null, id: string): Promise<BloqueoAgenda> {
  return apiRequest<BloqueoAgenda>(`/bloqueos-agenda/${id}/baja`, { method: 'POST', token });
}

/* ─── Profesionales, disponibilidad y ausencias (REC-30 paso 8) ── */

/** `profesional` resolved with its user, for the Profesionales tab selector. */
export interface ProfesionalAgenda {
  id: string;
  usuario_id: string;
  nombre: string;
  apellido: string;
  matricula: string;
  especialidad: string | null;
}

export function listProfesionales(token: string | null): Promise<Paginated<ProfesionalAgenda>> {
  return apiRequest<Paginated<ProfesionalAgenda>>(`/profesionales?limit=100&offset=0`, { token });
}

export interface DisponibilidadProfesional {
  id: string;
  profesional_id: string;
  /** Level-3 `dia_semana` (single-letter code). */
  dia_semana: string;
  horario_inicio_manana: string | null;
  horario_fin_manana: string | null;
  horario_inicio_tarde: string | null;
  horario_fin_tarde: string | null;
  max_turnos_por_franja: number;
  estado: string;
}

export interface DisponibilidadProfesionalCreate {
  dia_semana: string;
  horario_inicio_manana?: string | null;
  horario_fin_manana?: string | null;
  horario_inicio_tarde?: string | null;
  horario_fin_tarde?: string | null;
  max_turnos_por_franja: number;
}

export interface AusenciaProfesional {
  id: string;
  profesional_id: string;
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio: string | null;
  hora_fin: string | null;
  motivo: string;
  estado: string;
}

export interface AusenciaProfesionalCreate {
  fecha_inicio: string;
  fecha_fin: string;
  hora_inicio?: string | null;
  hora_fin?: string | null;
  motivo: string;
}

export function listDisponibilidadesProfesional(
  token: string | null,
  profesionalId: string,
): Promise<Paginated<DisponibilidadProfesional>> {
  return apiRequest<Paginated<DisponibilidadProfesional>>(
    `/profesionales/${profesionalId}/disponibilidades?limit=100&offset=0`,
    { token },
  );
}

export function createDisponibilidadProfesional(
  token: string | null,
  profesionalId: string,
  datos: DisponibilidadProfesionalCreate,
): Promise<DisponibilidadProfesional> {
  return apiRequest<DisponibilidadProfesional>(
    `/profesionales/${profesionalId}/disponibilidades`,
    { method: 'POST', token, body: datos },
  );
}

export function updateDisponibilidadProfesional(
  token: string | null,
  profesionalId: string,
  id: string,
  cambios: Partial<DisponibilidadProfesionalCreate>,
): Promise<DisponibilidadProfesional> {
  return apiRequest<DisponibilidadProfesional>(
    `/profesionales/${profesionalId}/disponibilidades/${id}`,
    { method: 'PATCH', token, body: cambios },
  );
}

export function deactivateDisponibilidadProfesional(
  token: string | null,
  profesionalId: string,
  id: string,
): Promise<DisponibilidadProfesional> {
  return apiRequest<DisponibilidadProfesional>(
    `/profesionales/${profesionalId}/disponibilidades/${id}/baja`,
    { method: 'POST', token },
  );
}

export function listAusenciasProfesional(
  token: string | null,
  profesionalId: string,
): Promise<Paginated<AusenciaProfesional>> {
  return apiRequest<Paginated<AusenciaProfesional>>(
    `/profesionales/${profesionalId}/ausencias?limit=100&offset=0`,
    { token },
  );
}

export function createAusenciaProfesional(
  token: string | null,
  profesionalId: string,
  datos: AusenciaProfesionalCreate,
): Promise<AusenciaProfesional> {
  return apiRequest<AusenciaProfesional>(`/profesionales/${profesionalId}/ausencias`, {
    method: 'POST',
    token,
    body: datos,
  });
}

export function updateAusenciaProfesional(
  token: string | null,
  profesionalId: string,
  id: string,
  cambios: Partial<AusenciaProfesionalCreate>,
): Promise<AusenciaProfesional> {
  return apiRequest<AusenciaProfesional>(`/profesionales/${profesionalId}/ausencias/${id}`, {
    method: 'PATCH',
    token,
    body: cambios,
  });
}

export function deactivateAusenciaProfesional(
  token: string | null,
  profesionalId: string,
  id: string,
): Promise<AusenciaProfesional> {
  return apiRequest<AusenciaProfesional>(
    `/profesionales/${profesionalId}/ausencias/${id}/baja`,
    { method: 'POST', token },
  );
}
