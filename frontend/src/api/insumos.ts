import { apiBlobRequest, apiRequest, buildQuery, withQuery, type Paginated } from './http';

/**
 * Laboratory inventory API (feature 10, S1-S10 of
 * `odd/tasks/10-recursos-laboratorio.md`).
 *
 * Contract A8 of the feature document: `/api/v1/insumos`, `/insumos/{id}`,
 * `/insumos/{id}/umbrales`, `/insumos/alertas`, `/categorias-insumos`,
 * `/ubicaciones-almacenamiento` and `/movimientos-inventario` (+ `/exportar`).
 * Field names follow the level-3 columns (`unidad_medida`, `umbral_minimo`,
 * `dias_alerta_vencimiento`, …); every list answers the repository envelope
 * `{items, total, limit, offset}` and every rejection is `{"detail", "campo"}`.
 *
 * The listings resolve their foreign keys (`categoria_nombre`,
 * `ubicacion_nombre`, `numero_lote`, `usuario_nombre`, `analisis_codigo`) so a
 * row never costs a second request — the same rule the analysis listing
 * already follows. Stock is never a stored column: the backend derives it as
 * Σ `lote.cantidad_actual` and exposes it as `stock_actual` (level-3 decision;
 * the client never writes it).
 */

/* ─── Insumo ─────────────────────────────────────────────── */

export interface LoteApi {
  id: string;
  numero_lote: string;
  /** `YYYY-MM-DD` (the backend's `date`). */
  fecha_ingreso: string;
  fecha_vencimiento: string;
  cantidad_inicial: number;
  cantidad_actual: number;
  /** Closed catalog `activo | agotado | vencido`; alerts never depend on it (A4). */
  estado: string;
}

export interface InsumoApi {
  id: string;
  nombre: string;
  descripcion: string | null;
  unidad_medida: string;
  categoria_id: string;
  categoria_nombre: string;
  ubicacion_id: string;
  ubicacion_nombre: string;
  umbral_minimo: number;
  dias_alerta_vencimiento: number;
  /** `activo | inactivo` — logical deactivation keeps history (UCE-LAB-06). */
  estado: string;
  fecha_creacion: string;
  /** Derived stock: Σ `lote.cantidad_actual`. Never written by the client. */
  stock_actual: number;
  lotes: LoteApi[];
}

/** Filters named after the level-3 column, plus `q` and the alert filter (A7). */
export interface InsumoFilters {
  q?: string;
  categoria_id?: string;
  estado?: string;
  /** Under threshold, exhausted or near expiry (UCE-LAB-05 paso 3, A7). */
  solo_alertas?: boolean;
  limit?: number;
  offset?: number;
}

export interface InsumoPayload {
  nombre: string;
  descripcion?: string | null;
  unidad_medida: string;
  categoria_id: string;
  ubicacion_id: string;
  umbral_minimo: number;
  dias_alerta_vencimiento: number;
}

export function listInsumos(token: string | null, filters: InsumoFilters = {}): Promise<Paginated<InsumoApi>> {
  const query = buildQuery({
    q: filters.q,
    categoria_id: filters.categoria_id,
    estado: filters.estado,
    solo_alertas: filters.solo_alertas === undefined ? undefined : String(filters.solo_alertas),
    limit: filters.limit ?? INSUMOS_PAGE_SIZE,
    offset: filters.offset ?? 0,
  });
  return apiRequest<Paginated<InsumoApi>>(`/insumos?${query}`, { token });
}

export function getInsumo(token: string | null, id: string): Promise<InsumoApi> {
  return apiRequest<InsumoApi>(`/insumos/${id}`, { token });
}

export function createInsumo(token: string | null, datos: InsumoPayload): Promise<InsumoApi> {
  return apiRequest<InsumoApi>('/insumos', { method: 'POST', token, body: datos });
}

/** Partial modification (UCE-LAB-06); `estado` carries the logical reactivation. */
export function updateInsumo(
  token: string | null,
  id: string,
  cambios: Partial<InsumoPayload & { estado: string }>,
): Promise<InsumoApi> {
  return apiRequest<InsumoApi>(`/insumos/${id}`, { method: 'PATCH', token, body: cambios });
}

/** Logical deactivation: movements survive, new writes are rejected (S4). */
export function deactivateInsumo(token: string | null, id: string): Promise<InsumoApi> {
  return apiRequest<InsumoApi>(`/insumos/${id}/baja`, { method: 'POST', token });
}

/** Thresholds per insumo (UCE-LAB-08); both values must be greater than zero. */
export function updateUmbrales(
  token: string | null,
  id: string,
  cambios: { umbral_minimo: number; dias_alerta_vencimiento: number },
): Promise<InsumoApi> {
  return apiRequest<InsumoApi>(`/insumos/${id}/umbrales`, { method: 'PATCH', token, body: cambios });
}

/* ─── Alertas (UCE-LAB-17 · RF-09) ───────────────────────── */

export interface AlertaApi {
  tipo: 'stock' | 'vencimiento';
  insumo_id: string;
  insumo_nombre: string;
  unidad_medida: string;
  stock_actual: number;
  umbral_minimo: number;
  /** Present on vencimiento alerts; `null` when the alert is about stock. */
  lote_id: string | null;
  numero_lote: string | null;
  fecha_vencimiento: string | null;
  dias_alerta_vencimiento: number;
}

export function listAlertas(
  token: string | null,
  filters: { limit?: number; offset?: number } = {},
): Promise<Paginated<AlertaApi>> {
  const query = buildQuery({ limit: filters.limit ?? INSUMOS_PAGE_SIZE, offset: filters.offset ?? 0 });
  return apiRequest<Paginated<AlertaApi>>(`/insumos/alertas?${query}`, { token });
}

/* ─── Categorías de insumos (UCE-LAB-12) ─────────────────── */

export interface CategoriaInsumoApi {
  id: string;
  nombre: string;
  descripcion: string | null;
  estado: string;
}

export interface CatalogoLabFilters {
  q?: string;
  estado?: string;
  limit?: number;
  offset?: number;
}

export function listCategoriasInsumos(
  token: string | null,
  filters: CatalogoLabFilters = {},
): Promise<Paginated<CategoriaInsumoApi>> {
  const query = buildQuery({
    q: filters.q,
    estado: filters.estado,
    limit: filters.limit ?? INSUMOS_PAGE_SIZE,
    offset: filters.offset ?? 0,
  });
  return apiRequest<Paginated<CategoriaInsumoApi>>(`/categorias-insumos?${query}`, { token });
}

export function createCategoriaInsumo(
  token: string | null,
  datos: { nombre: string; descripcion?: string | null },
): Promise<CategoriaInsumoApi> {
  return apiRequest<CategoriaInsumoApi>('/categorias-insumos', { method: 'POST', token, body: datos });
}

export function updateCategoriaInsumo(
  token: string | null,
  id: string,
  cambios: Partial<{ nombre: string; descripcion: string | null; estado: string }>,
): Promise<CategoriaInsumoApi> {
  return apiRequest<CategoriaInsumoApi>(`/categorias-insumos/${id}`, { method: 'PATCH', token, body: cambios });
}

export function deactivateCategoriaInsumo(token: string | null, id: string): Promise<CategoriaInsumoApi> {
  return apiRequest<CategoriaInsumoApi>(`/categorias-insumos/${id}/baja`, { method: 'POST', token });
}

/* ─── Ubicaciones de almacenamiento (RF-17, G4) ──────────── */

export interface UbicacionApi {
  id: string;
  nombre: string;
  descripcion: string | null;
  estado: string;
}

export function listUbicaciones(
  token: string | null,
  filters: CatalogoLabFilters = {},
): Promise<Paginated<UbicacionApi>> {
  const query = buildQuery({
    q: filters.q,
    estado: filters.estado,
    limit: filters.limit ?? INSUMOS_PAGE_SIZE,
    offset: filters.offset ?? 0,
  });
  return apiRequest<Paginated<UbicacionApi>>(`/ubicaciones-almacenamiento?${query}`, { token });
}

export function createUbicacion(
  token: string | null,
  datos: { nombre: string; descripcion?: string | null },
): Promise<UbicacionApi> {
  return apiRequest<UbicacionApi>('/ubicaciones-almacenamiento', { method: 'POST', token, body: datos });
}

export function updateUbicacion(
  token: string | null,
  id: string,
  cambios: Partial<{ nombre: string; descripcion: string | null; estado: string }>,
): Promise<UbicacionApi> {
  return apiRequest<UbicacionApi>(`/ubicaciones-almacenamiento/${id}`, { method: 'PATCH', token, body: cambios });
}

export function deactivateUbicacion(token: string | null, id: string): Promise<UbicacionApi> {
  return apiRequest<UbicacionApi>(`/ubicaciones-almacenamiento/${id}/baja`, { method: 'POST', token });
}

/* ─── Movimientos (UCE-LAB-01/02/09, UCE-LAB-07) ─────────── */

export interface MovimientoApi {
  id: string;
  /** ISO timestamp of the movement. */
  fecha: string;
  tipo_movimiento: 'ingreso' | 'retiro' | 'devolucion';
  cantidad: number;
  lote_id: string;
  numero_lote: string;
  insumo_id: string;
  insumo_nombre: string;
  unidad_medida: string;
  usuario_id: string;
  usuario_nombre: string;
  ubicacion_id: string;
  ubicacion_nombre: string;
  analisis_id: string | null;
  /** Backend-composed human label of the associated analysis (level 3 has no code column). */
  analisis_destino: string | null;
  practica_educativa: boolean;
  devolucion_referencia_id: string | null;
}

/** Filters named after the level-3 column (UCE-LAB-07 comentarios). */
export interface MovimientoFilters {
  insumo_id?: string;
  tipo_movimiento?: 'ingreso' | 'retiro' | 'devolucion';
  usuario_id?: string;
  fecha_desde?: string;
  fecha_hasta?: string;
  limit?: number;
  offset?: number;
}

export interface MovimientoIngresoPayload {
  tipo_movimiento: 'ingreso';
  insumo_id: string;
  numero_lote: string;
  /** `YYYY-MM-DD`. */
  fecha_vencimiento: string;
  cantidad: number;
  ubicacion_id: string;
}

/**
 * One withdrawal consumes exactly one lote (A3): the screen suggests the FEFO
 * lot and the operator confirms or picks another. `practica_educativa` is the
 * level-3 boolean decision (no separate practice entity, L466).
 */
export interface MovimientoRetiroPayload {
  tipo_movimiento: 'retiro';
  lote_id: string;
  cantidad: number;
  analisis_id?: string | null;
  practica_educativa?: boolean;
  ubicacion_id: string;
}

/** Reversal of a previous withdrawal, total or partial (UCE-LAB-09). */
export interface MovimientoDevolucionPayload {
  tipo_movimiento: 'devolucion';
  devolucion_referencia_id: string;
  cantidad: number;
  ubicacion_id: string;
}

export type MovimientoPayload =
  | MovimientoIngresoPayload
  | MovimientoRetiroPayload
  | MovimientoDevolucionPayload;

/** Repository convention: 20 per page, capped at 100 by the backend. */
export const INSUMOS_PAGE_SIZE = 20;

export function listMovimientos(
  token: string | null,
  filters: MovimientoFilters = {},
): Promise<Paginated<MovimientoApi>> {
  const query = buildQuery({
    insumo_id: filters.insumo_id,
    tipo_movimiento: filters.tipo_movimiento,
    usuario_id: filters.usuario_id,
    fecha_desde: filters.fecha_desde,
    fecha_hasta: filters.fecha_hasta,
    limit: filters.limit ?? INSUMOS_PAGE_SIZE,
    offset: filters.offset ?? 0,
  });
  return apiRequest<Paginated<MovimientoApi>>(withQuery('/movimientos-inventario', query), { token });
}

export function createMovimiento(
  token: string | null,
  payload: MovimientoPayload,
): Promise<MovimientoApi> {
  return apiRequest<MovimientoApi>('/movimientos-inventario', { method: 'POST', token, body: payload });
}

/**
 * CSV export of the visible trace (UCE-LAB-07 paso 5). The file travels with a
 * UTF-8 BOM and `;` separators (repository convention). No report is persisted
 * on this path: `reporte_inventario` belongs to S9 (asunción A9).
 */
export function exportarMovimientos(
  token: string | null,
  filters: MovimientoFilters = {},
): Promise<Blob> {
  const query = buildQuery({
    insumo_id: filters.insumo_id,
    tipo_movimiento: filters.tipo_movimiento,
    usuario_id: filters.usuario_id,
    fecha_desde: filters.fecha_desde,
    fecha_hasta: filters.fecha_hasta,
  });
  return apiBlobRequest(withQuery('/movimientos-inventario/exportar', query), { token });
}
