/**
 * Laboratory inventory bridge (feature 10, S1-S10 of
 * `odd/tasks/10-recursos-laboratorio.md`).
 *
 * The delivered screens keep their global store and their own model; this
 * module is the only place that talks to `/api/v1/insumos`,
 * `/categorias-insumos`, `/ubicaciones-almacenamiento`,
 * `/movimientos-inventario` and `/insumos/alertas`, and translates between the
 * two shapes. The pattern is the one fixed by `data/pacientes.ts`:
 *
 * 1. **Backend rows win, the demo dataset survives**: hydration merges
 *    `[...reales, ...demo sin la misma clave natural]`, so a fresh database
 *    still shows the prototype's inventory and a real row replaces its demo
 *    twin. Natural keys: insumo/categoría/ubicación by name, movements are
 *    chronological rows (real first, demo behind, like the audit bridge).
 * 2. **Writes follow the row's origin**:
 *    - a row that came from the server (UUID) writes through the API, and the
 *      backend rejection (`detail`/`campo`) reaches the form;
 *    - a self-contained write on a demo row (ingreso, insumo CRUD, umbrales,
 *      catálogos) materializes it server-side first — the same `asegurarId`
 *      chain `data/pacientes.ts` uses for demo patients;
 *    - a write that references inventory state that only exists in the demo
 *      (the lote of a retiro, the retiro of a devolución) stays local: the
 *      server has no such lote to act on and fabricating ingresos would
 *      pollute the real stock. The first real ingreso materializes the insumo
 *      and from then on the flow is real.
 * 3. **No backend, no problem**: when `GET /insumos` never answered (the LAB
 *    router is being built in parallel), hydration keeps the demo dataset and
 *    every write is local — exactly the delivered prototype behavior.
 *
 * Stock is never stored: `calc()` derives it as Σ `lote.cantidad_actual`
 * (level-3 decision) and the alert rules read `fecha_vencimiento` /
 * `dias_alerta_vencimiento`, never `lote.estado` (asunción A4).
 */

import { ApiError } from '../api/http';
import {
  createCategoriaInsumo,
  createInsumo,
  createMovimiento,
  createUbicacion,
  deactivateCategoriaInsumo,
  deactivateInsumo,
  deactivateUbicacion,
  exportarMovimientos,
  listAlertas,
  listCategoriasInsumos,
  listInsumos,
  listMovimientos,
  listUbicaciones,
  updateCategoriaInsumo,
  updateInsumo,
  updateUbicacion,
  updateUmbrales,
  type AlertaApi,
  type CategoriaInsumoApi,
  type InsumoApi,
  type MovimientoApi,
  type UbicacionApi,
} from '../api/insumos';
import { listAnalisis } from '../api/analisis';
import type { Tone } from '../screens/components/ui';
import {
  arToIso,
  createStore,
  currentUser,
  fmtDate,
  HOY,
  isoToAr,
  logAudit,
  num,
  nowStamp,
  parseDate,
} from '../screens/sigemi/core';
import { loadToken } from '../session/sessionStore';

/* ─── Modelo de pantalla (fechas dd/mm/yyyy como el prototipo) ── */

export interface Lote {
  /** Backend UUID; demo rows reuse the lote code as their id. */
  id: string;
  codigo: string;
  ingreso: string;
  vence: string;
  inicial: number;
  actual: number;
}
export interface Insumo {
  /** Backend UUID; demo rows carry the prototype's short ids. */
  id: string;
  nombre: string;
  categoria: string;
  unidad: string;
  umbral: number;
  dias: number;
  ubicacion: string;
  activo: boolean;
  descripcion?: string;
  lotes: Lote[];
}
export interface Mov {
  id: string;
  insumoId: string;
  fecha: string;
  hora: string;
  tipo: 'Ingreso' | 'Retiro' | 'Devolución';
  cantidad: number;
  alloc: { codigo: string; cant: number }[];
  destino: string;
  usuario: string;
  /** Retiros: cantidad ya devuelta (Σ devoluciones que lo referencian). */
  devuelto: number;
}
export interface Cat {
  id: string;
  nombre: string;
  descripcion: string;
  activo: boolean;
}
export interface Ubi {
  id: string;
  nombre: string;
  descripcion: string;
  activo: boolean;
}

/* ─── Dataset demo (el prototipo entregado, sin cambios de contenido) ── */

const L = (codigo: string, ingreso: string, vence: string, inicial: number, actual: number): Lote => ({
  id: codigo,
  codigo,
  ingreso,
  vence,
  inicial,
  actual,
});

const SEED: Insumo[] = [
  { id: 'AGS', nombre: 'Agar Sabouraud', categoria: 'Medios de cultivo', unidad: 'g', umbral: 200, dias: 30, ubicacion: 'Estante A-3', activo: true, descripcion: 'Medio de cultivo deshidratado con dextrosa al 4%.', lotes: [L('AS-2401', '02/03/2026', '15/01/2027', 500, 350), L('AS-2402', '10/06/2026', '12/12/2027', 500, 500)] },
  { id: 'KOH', nombre: 'KOH 20%', categoria: 'Reactivos', unidad: 'ml', umbral: 250, dias: 30, ubicacion: 'Heladera R-1', activo: true, lotes: [L('KO-2603', '05/04/2026', '31/03/2027', 500, 120)] },
  { id: 'HIS', nombre: 'Hisopos estériles', categoria: 'Descartables', unidad: 'unidades', umbral: 50, dias: 30, ubicacion: 'Estante B-2', activo: true, lotes: [L('HI-2602', '12/02/2026', '12/02/2029', 200, 0)] },
  { id: 'AZL', nombre: 'Azul de lactofenol', categoria: 'Reactivos', unidad: 'ml', umbral: 100, dias: 30, ubicacion: 'Estante A-1', activo: true, lotes: [L('AL-2511', '20/11/2025', '10/11/2026', 500, 300)] },
  { id: 'GNM', nombre: 'Guantes nitrilo M', categoria: 'Descartables', unidad: 'unidades', umbral: 300, dias: 30, ubicacion: 'Estante C-4', activo: true, lotes: [L('GN-2604', '08/04/2026', '31/08/2028', 1000, 700), L('GN-2610', '17/10/2026', '31/08/2028', 500, 500)] },
  { id: 'MSL', nombre: 'Medio Sabouraud líquido', categoria: 'Medios de cultivo', unidad: 'ml', umbral: 150, dias: 30, ubicacion: 'Heladera R-2', activo: true, lotes: [L('ML-2603', '01/03/2026', '30/09/2026', 600, 500)] },
  { id: 'CLO', nombre: 'Cloranfenicol', categoria: 'Reactivos', unidad: 'g', umbral: 10, dias: 30, ubicacion: 'Heladera R-1', activo: true, lotes: [L('CL-2605', '14/05/2026', '14/05/2028', 50, 38)] },
  { id: 'POB', nombre: 'Portaobjetos', categoria: 'Material de vidrio', unidad: 'unidades', umbral: 100, dias: 30, ubicacion: 'Estante C-4', activo: true, lotes: [L('PO-2601', '10/01/2026', '', 500, 410)] },
  { id: 'COB', nombre: 'Cubreobjetos 22×22', categoria: 'Material de vidrio', unidad: 'unidades', umbral: 100, dias: 30, ubicacion: 'Estante C-4', activo: true, lotes: [] },
  { id: 'TCH', nombre: 'Tinta china', categoria: 'Reactivos', unidad: 'ml', umbral: 20, dias: 30, ubicacion: 'Estante A-1', activo: true, lotes: [L('TC-2604', '22/04/2026', '22/04/2028', 100, 85)] },
  { id: 'ALC', nombre: 'Alcohol 70%', categoria: 'Reactivos', unidad: 'ml', umbral: 500, dias: 30, ubicacion: 'Estante B-2', activo: true, lotes: [L('AC-2609', '02/09/2026', '02/09/2028', 5000, 3200)] },
  { id: 'PDP', nombre: 'Placas de Petri 90 mm', categoria: 'Descartables', unidad: 'unidades', umbral: 40, dias: 30, ubicacion: 'Estante B-2', activo: true, lotes: [L('PP-2607', '03/07/2026', '03/07/2030', 200, 64)] },
  { id: 'LUG', nombre: 'Lugol', categoria: 'Reactivos', unidad: 'ml', umbral: 50, dias: 30, ubicacion: 'Estante A-1', activo: false, lotes: [L('LU-2502', '01/02/2025', '01/02/2027', 250, 40)] },
];

const SEED_MOV: Mov[] = [
  { id: 'M-0213', insumoId: 'GNM', fecha: '18/10/2026', hora: '11:02', tipo: 'Retiro', cantidad: 40, alloc: [{ codigo: 'GN-2604', cant: 40 }], destino: 'Práctica 3', usuario: 'Sosa, Martín', devuelto: 0 },
  { id: 'M-0212', insumoId: 'GNM', fecha: '17/10/2026', hora: '15:44', tipo: 'Ingreso', cantidad: 500, alloc: [{ codigo: 'GN-2610', cant: 500 }], destino: 'Ingreso de stock · Estante C-4', usuario: 'Benítez, Laura', devuelto: 0 },
  { id: 'M-0210', insumoId: 'AGS', fecha: '15/10/2026', hora: '14:02', tipo: 'Retiro', cantidad: 150, alloc: [{ codigo: 'AS-2401', cant: 150 }], destino: 'MIC-2026-0042', usuario: 'Ramírez, Claudia B.', devuelto: 0 },
  { id: 'M-0205', insumoId: 'KOH', fecha: '10/10/2026', hora: '09:30', tipo: 'Retiro', cantidad: 80, alloc: [{ codigo: 'KO-2603', cant: 80 }], destino: 'MIC-2026-0038', usuario: 'Ramírez, Claudia B.', devuelto: 0 },
  { id: 'M-0198', insumoId: 'HIS', fecha: '06/10/2026', hora: '10:15', tipo: 'Retiro', cantidad: 30, alloc: [{ codigo: 'HI-2602', cant: 30 }], destino: 'Práctica 2', usuario: 'Sosa, Martín', devuelto: 0 },
  { id: 'M-0190', insumoId: 'AGS', fecha: '02/10/2026', hora: '12:40', tipo: 'Devolución', cantidad: 20, alloc: [{ codigo: 'AS-2401', cant: 20 }], destino: 'Ret. M-0182 · Utilizable · Estante A-3', usuario: 'Sosa, Martín', devuelto: 0 },
  { id: 'M-0182', insumoId: 'AGS', fecha: '01/10/2026', hora: '08:55', tipo: 'Retiro', cantidad: 60, alloc: [{ codigo: 'AS-2401', cant: 60 }], destino: 'Práctica 1', usuario: 'Sosa, Martín', devuelto: 20 },
];

const CAT_SEED: Cat[] = [
  { id: 'Medios de cultivo', nombre: 'Medios de cultivo', descripcion: 'Medios sólidos y líquidos para aislamiento fúngico.', activo: true },
  { id: 'Reactivos', nombre: 'Reactivos', descripcion: 'Soluciones y colorantes para examen directo.', activo: true },
  { id: 'Descartables', nombre: 'Descartables', descripcion: 'Material de un solo uso.', activo: true },
  { id: 'Material de vidrio', nombre: 'Material de vidrio', descripcion: 'Portaobjetos, cubreobjetos y vidriería.', activo: true },
];

const UBI_SEED: Ubi[] = [
  { id: 'Estante A-1', nombre: 'Estante A-1', descripcion: 'Estante', activo: true },
  { id: 'Estante A-3', nombre: 'Estante A-3', descripcion: 'Estante', activo: true },
  { id: 'Estante B-2', nombre: 'Estante B-2', descripcion: 'Estante', activo: true },
  { id: 'Estante C-4', nombre: 'Estante C-4', descripcion: 'Estante', activo: true },
  { id: 'Heladera R-1', nombre: 'Heladera R-1', descripcion: 'Heladera (2-8 °C)', activo: true },
  { id: 'Heladera R-2', nombre: 'Heladera R-2', descripcion: 'Heladera (2-8 °C)', activo: true },
];

/** Selector rows for the retiro destination (demo data, also the API fallback). */
export const ANALISIS_SEL = [
  { id: 'MIC-2026-0042', tipo: 'Micosis ungueal', paciente: 'Ramírez, Claudia B.', dni: '••••5678' },
  { id: 'MIC-2026-0038', tipo: 'Micosis superficial', paciente: 'López, Ana', dni: '••••1290' },
  { id: 'MIC-2026-0341', tipo: 'Micosis ungueal', paciente: 'Ramírez, Claudia B.', dni: '••••4901' },
  { id: 'MIC-2026-0340', tipo: 'Micosis superficial', paciente: 'Gómez Torres, Luis A.', dni: '••••0005' },
];
export type AnalisisDestino = (typeof ANALISIS_SEL)[number];

/* ─── Store ──────────────────────────────────────────────── */

export interface EstadoInventario {
  insumos: Insumo[];
  movs: Mov[];
  categorias: Cat[];
  ubicaciones: Ubi[];
}

/** Demo dataset, captured before the first hydration merges real rows on top. */
const DEMO: EstadoInventario = { insumos: SEED, movs: SEED_MOV, categorias: CAT_SEED, ubicaciones: UBI_SEED };

export const invStore = createStore<EstadoInventario>(DEMO);
const setInv = invStore.set;

/**
 * Restores the demo dataset and forgets every server identity. Test seam: the
 * store is module-level and the demo writes would otherwise leak between
 * tests of the same file.
 */
export function restaurarDemo(): void {
  idsInsumos.clear();
  idsCategorias.clear();
  idsUbicaciones.clear();
  backendInsumosVivo = false;
  setInv(() => DEMO);
}

/* ─── Cálculo derivado (§5.8 del prototipo; A4: siempre por fechas) ── */

export const diasHasta = (d: string) => Math.ceil((parseDate(d).getTime() - HOY.getTime()) / 86400000);
export const loteVencido = (l: Lote) => !!l.vence && diasHasta(l.vence) < 0;
export const venceTs = (l: Lote) => (l.vence ? parseDate(l.vence).getTime() : 9e15);

export function estadoLote(l: Lote, dias: number): { tone: Tone; label: string } {
  if (l.actual === 0) return { tone: 'gray', label: 'Consumido' };
  if (loteVencido(l)) return { tone: 'red', label: '✕ Vencido' };
  if (l.vence && diasHasta(l.vence) <= dias) return { tone: 'orange', label: `◷ Vence en ${diasHasta(l.vence)} d` };
  return { tone: 'green', label: '✓ Activo' };
}

export function calc(i: Insumo) {
  const stock = i.lotes.reduce((a, l) => a + l.actual, 0);
  const disponible = i.lotes.filter((l) => !loteVencido(l)).reduce((a, l) => a + l.actual, 0);
  const conStock = i.lotes.filter((l) => l.actual > 0);
  const vencido = conStock.some(loteVencido);
  const vence = conStock.some((l) => !loteVencido(l) && !!l.vence && diasHasta(l.vence) <= i.dias);
  const prox = conStock.filter((l) => l.vence).sort((a, b) => venceTs(a) - venceTs(b))[0];
  const sinLotes = i.lotes.length === 0;
  const agotado = stock === 0;
  const bajo = !agotado && stock <= i.umbral;
  return { stock, disponible, conStock, vencido, vence, prox, sinLotes, agotado, bajo, alerta: agotado || bajo || vencido || vence };
}
export type Calc = ReturnType<typeof calc>;

/** FEFO suggestion: non-expired lotes with stock, nearest expiry first (RF-18). */
export const fefo = (lotes: Lote[]) =>
  lotes.filter((l) => l.actual > 0 && !loteVencido(l)).sort((a, b) => venceTs(a) - venceTs(b));

export const u = (n: number, un: string) => `${num(n)} ${un}`;

/* ─── Identidad de las filas reales ───────────────────────── */

const clave = (nombre: string) => nombre.trim().toLowerCase();
const idsInsumos = new Map<string, string>();
const idsCategorias = new Map<string, string>();
const idsUbicaciones = new Map<string, string>();

/** True once `GET /insumos` answered: the LAB router is deployed. */
let backendInsumosVivo = false;

/** ¿La fila vino del servidor (UUID) o es del dataset demo? */
const esReal = (i: Insumo) => idsInsumos.get(clave(i.nombre)) === i.id;

/** ¿El endpoint no está desplegado todavía? (fallo de red o ruta ausente) */
const endpointAusente = (e: unknown) => e instanceof ApiError && (e.status === undefined || e.status === 404);

/* ─── Mapeo API → pantalla ───────────────────────────────── */

const TIPO_LABEL: Record<MovimientoApi['tipo_movimiento'], Mov['tipo']> = {
  ingreso: 'Ingreso',
  retiro: 'Retiro',
  devolucion: 'Devolución',
};

function mapearInsumo(f: InsumoApi): Insumo {
  idsInsumos.set(clave(f.nombre), f.id);
  idsCategorias.set(clave(f.categoria_nombre), f.categoria_id);
  idsUbicaciones.set(clave(f.ubicacion_nombre), f.ubicacion_id);
  return {
    id: f.id,
    nombre: f.nombre,
    categoria: f.categoria_nombre,
    unidad: f.unidad_medida,
    umbral: Number(f.umbral_minimo),
    dias: f.dias_alerta_vencimiento,
    ubicacion: f.ubicacion_nombre,
    activo: f.estado === 'activo',
    descripcion: f.descripcion ?? undefined,
    lotes: f.lotes.map((l) => ({
      id: l.id,
      codigo: l.numero_lote,
      ingreso: isoToAr(l.fecha_ingreso),
      vence: isoToAr(l.fecha_vencimiento),
      inicial: Number(l.cantidad_inicial),
      actual: Number(l.cantidad_actual),
    })),
  };
}

function mapearCategoria(c: CategoriaInsumoApi): Cat {
  idsCategorias.set(clave(c.nombre), c.id);
  return { id: c.id, nombre: c.nombre, descripcion: c.descripcion ?? '', activo: c.estado === 'activo' };
}

function mapearUbicacion(x: UbicacionApi): Ubi {
  idsUbicaciones.set(clave(x.nombre), x.id);
  return { id: x.id, nombre: x.nombre, descripcion: x.descripcion ?? '', activo: x.estado === 'activo' };
}

function destinoDeMovimiento(m: MovimientoApi, ref?: MovimientoApi): string {
  if (m.tipo_movimiento === 'ingreso') return `Ingreso de stock · ${m.ubicacion_nombre}`;
  if (m.tipo_movimiento === 'retiro') {
    return m.practica_educativa ? 'Práctica educativa' : (m.analisis_destino ?? 'Análisis micológico');
  }
  const sobre = ref ? `retiro del ${fmtDate(new Date(ref.fecha))}` : 'retiro referenciado';
  return `Devolución sobre ${sobre} · ${m.ubicacion_nombre}`;
}

function mapearMovimientos(items: MovimientoApi[]): Mov[] {
  const porId = new Map(items.map((m) => [m.id, m]));
  const devueltos = new Map<string, number>();
  for (const m of items) {
    if (m.tipo_movimiento === 'devolucion' && m.devolucion_referencia_id) {
      devueltos.set(m.devolucion_referencia_id, (devueltos.get(m.devolucion_referencia_id) ?? 0) + Number(m.cantidad));
    }
  }
  return items.map((m) => {
    const fecha = new Date(m.fecha);
    return {
      id: m.id,
      insumoId: m.insumo_id,
      fecha: fmtDate(fecha),
      hora: fecha.toTimeString().slice(0, 5),
      tipo: TIPO_LABEL[m.tipo_movimiento],
      cantidad: Number(m.cantidad),
      alloc: [{ codigo: m.numero_lote, cant: Number(m.cantidad) }],
      destino: destinoDeMovimiento(m, m.devolucion_referencia_id ? porId.get(m.devolucion_referencia_id) : undefined),
      usuario: m.usuario_nombre,
      devuelto: m.tipo_movimiento === 'retiro' ? (devueltos.get(m.id) ?? 0) : 0,
    };
  });
}

/* ─── Hidratación (filas reales por encima, dedup por clave natural) ── */

export async function hidratarInventario(): Promise<void> {
  const token = loadToken();
  const [rIns, rCats, rUbis, rMovs] = await Promise.allSettled([
    listInsumos(token, { limit: 100 }),
    listCategoriasInsumos(token, { limit: 100 }),
    listUbicaciones(token, { limit: 100 }),
    listMovimientos(token, { limit: 100 }),
  ]);

  // Cada recurso se fusiona por su cuenta: un backend parcial (T1 deployado,
  // T2/T3 todavía no) sigue mostrando lo que sí contestó.
  const insumosReales = rIns.status === 'fulfilled' ? rIns.value.items.map(mapearInsumo) : null;
  if (insumosReales) backendInsumosVivo = true;
  const catsReales = rCats.status === 'fulfilled' ? rCats.value.items.map(mapearCategoria) : null;
  const ubisReales = rUbis.status === 'fulfilled' ? rUbis.value.items.map(mapearUbicacion) : null;
  const movsReales = rMovs.status === 'fulfilled' ? mapearMovimientos(rMovs.value.items) : null;

  setInv((s) => {
    const base: EstadoInventario = { insumos: s.insumos, movs: s.movs, categorias: s.categorias, ubicaciones: s.ubicaciones };
    if (insumosReales) {
      const ya = new Set(insumosReales.map((i) => clave(i.nombre)));
      base.insumos = [...insumosReales, ...DEMO.insumos.filter((i) => !ya.has(clave(i.nombre)))];
    }
    if (catsReales) {
      const ya = new Set(catsReales.map((c) => clave(c.nombre)));
      base.categorias = [...catsReales, ...DEMO.categorias.filter((c) => !ya.has(clave(c.nombre)))];
    }
    if (ubisReales) {
      const ya = new Set(ubisReales.map((x) => clave(x.nombre)));
      base.ubicaciones = [...ubisReales, ...DEMO.ubicaciones.filter((x) => !ya.has(clave(x.nombre)))];
    }
    if (movsReales) base.movs = [...movsReales, ...DEMO.movs];
    return base;
  });
}

/* ─── Escrituras ─────────────────────────────────────────── */

/**
 * Ejecuta una escritura: API primero, fallback local si el endpoint no está.
 * El fallback local NO rehidrata (las filas demo no se sobrescriben con el
 * dataset demo original) y registra el evento en la auditoría del prototipo,
 * como lo hacía la demo; la escritura real la audita el backend (S1.7, S2.9…).
 */
async function escribir<T>(real: () => Promise<T>, local: () => void): Promise<T | undefined> {
  if (!backendInsumosVivo) {
    local();
    return undefined;
  }
  try {
    const resultado = await real();
    await hidratarInventario().catch(() => undefined);
    return resultado;
  } catch (e) {
    if (endpointAusente(e)) {
      local();
      return undefined;
    }
    throw e;
  }
}

/** Resuelve la identidad de una fila demo creándola en el servidor (patrón pacientes). */
async function asegurarCategoria(nombre: string): Promise<string> {
  const conocido = idsCategorias.get(clave(nombre));
  if (conocido) return conocido;
  const creada = await createCategoriaInsumo(loadToken(), {
    nombre,
    descripcion: invStore.get().categorias.find((c) => c.nombre === nombre)?.descripcion ?? '',
  });
  idsCategorias.set(clave(creada.nombre), creada.id);
  return creada.id;
}

async function asegurarUbicacion(nombre: string): Promise<string> {
  const conocido = idsUbicaciones.get(clave(nombre));
  if (conocido) return conocido;
  const creada = await createUbicacion(loadToken(), {
    nombre,
    descripcion: invStore.get().ubicaciones.find((x) => x.nombre === nombre)?.descripcion ?? '',
  });
  idsUbicaciones.set(clave(creada.nombre), creada.id);
  return creada.id;
}

async function asegurarInsumo(i: Insumo): Promise<string> {
  const conocido = idsInsumos.get(clave(i.nombre));
  if (conocido) return conocido;
  const creado = await createInsumo(loadToken(), {
    nombre: i.nombre,
    descripcion: i.descripcion ?? '',
    unidad_medida: i.unidad,
    categoria_id: await asegurarCategoria(i.categoria),
    ubicacion_id: await asegurarUbicacion(i.ubicacion),
    umbral_minimo: i.umbral,
    dias_alerta_vencimiento: i.dias,
  });
  idsInsumos.set(clave(creado.nombre), creado.id);
  return creado.id;
}

export interface DatosIngreso {
  insumo: Insumo;
  numeroLote: string;
  /** `dd/mm/yyyy`. */
  vence: string;
  cantidad: number;
  ubicacion: string;
}

/** UCE-LAB-01 (S1): crea o suma el lote, registra el movimiento y audita. */
export async function registrarIngreso(d: DatosIngreso): Promise<void> {
  const local = () => {
    const antes = calc(d.insumo).stock;
    // A2/D2c también en el modo demo: lote repetido con igual vencimiento suma.
    const yaEsta = d.insumo.lotes.find((l) => l.codigo.toLowerCase() === d.numeroLote.toLowerCase());
    setInv((s) => ({
      ...s,
      insumos: s.insumos.map((i) =>
        i.id === d.insumo.id
          ? {
              ...i,
              lotes: yaEsta
                ? i.lotes.map((l) =>
                    l.codigo.toLowerCase() === d.numeroLote.toLowerCase()
                      ? { ...l, inicial: l.inicial + d.cantidad, actual: l.actual + d.cantidad }
                      : l,
                  )
                : [...i.lotes, L(d.numeroLote, fmtDate(HOY), d.vence, d.cantidad, d.cantidad)],
            }
          : i,
      ),
      movs: [
        {
          id: `M-${Date.now() % 10000}`,
          insumoId: d.insumo.id,
          ...nowStamp(),
          tipo: 'Ingreso',
          cantidad: d.cantidad,
          alloc: [{ codigo: d.numeroLote, cant: d.cantidad }],
          destino: `Ingreso de stock · ${d.ubicacion}`,
          usuario: currentUser(),
          devuelto: 0,
        },
        ...s.movs,
      ],
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'INGRESO',
      entidad: 'Lote',
      entidadId: d.numeroLote,
      resumen: `Ingreso de ${u(d.cantidad, d.insumo.unidad)} de ${d.insumo.nombre} (lote ${d.numeroLote})`,
      cambios: [{ campo: 'stock', antes: u(antes, d.insumo.unidad), despues: u(antes + d.cantidad, d.insumo.unidad) }],
    });
  };
  await escribir(
    async () => {
      const insumoId = await asegurarInsumo(d.insumo);
      const ubicacionId = await asegurarUbicacion(d.ubicacion);
      await createMovimiento(loadToken(), {
        tipo_movimiento: 'ingreso',
        insumo_id: insumoId,
        numero_lote: d.numeroLote,
        fecha_vencimiento: arToIso(d.vence),
        cantidad: d.cantidad,
        ubicacion_id: ubicacionId,
      });
    },
    local,
  );
}

export interface DatosRetiro {
  insumo: Insumo;
  lote: Lote;
  cantidad: number;
  /** Presente when the destination is an analysis; null for a práctica. */
  analisisId?: string | null;
  /** `analisisId` as the API sees it, plus the label the store keeps. */
  destino: string;
  practica: boolean;
  ubicacion: string;
}

/** UCE-LAB-02 (S2): un único lote, sugerido FEFO; umbrales se informan luego. */
export async function registrarRetiro(d: DatosRetiro): Promise<void> {
  const local = () => {
    const antes = calc(d.insumo).stock;
    setInv((s) => ({
      ...s,
      insumos: s.insumos.map((i) =>
        i.id === d.insumo.id
          ? { ...i, lotes: i.lotes.map((l) => (l.id === d.lote.id ? { ...l, actual: l.actual - d.cantidad } : l)) }
          : i,
      ),
      movs: [
        {
          id: `M-${Date.now() % 10000}`,
          insumoId: d.insumo.id,
          ...nowStamp(),
          tipo: 'Retiro',
          cantidad: d.cantidad,
          alloc: [{ codigo: d.lote.codigo, cant: d.cantidad }],
          destino: d.destino,
          usuario: currentUser(),
          devuelto: 0,
        },
        ...s.movs,
      ],
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'RETIRO',
      entidad: 'MovimientoInsumo',
      entidadId: d.insumo.id,
      resumen: `Retiro de ${u(d.cantidad, d.insumo.unidad)} de ${d.insumo.nombre} — ${d.destino}`,
      cambios: [
        { campo: 'stock', antes: u(antes, d.insumo.unidad), despues: u(antes - d.cantidad, d.insumo.unidad) },
        { campo: 'lote', antes: '—', despues: `${d.lote.codigo}: ${d.cantidad}` },
      ],
    });
  };
  // El lote solo existe en el demo: no hay nada que deducir en el servidor.
  if (!esReal(d.insumo)) {
    local();
    return;
  }
  await escribir(
    async () => {
      const ubicacionId = await asegurarUbicacion(d.ubicacion);
      await createMovimiento(loadToken(), {
        tipo_movimiento: 'retiro',
        lote_id: d.lote.id,
        cantidad: d.cantidad,
        ...(d.practica ? { practica_educativa: true } : { analisis_id: d.analisisId ?? undefined }),
        ubicacion_id: ubicacionId,
      });
    },
    local,
  );
}

export interface DatosDevolucion {
  insumo: Insumo;
  retiro: Mov;
  cantidad: number;
  ubicacion: string;
  /** «Vencido — no utilizable» se deriva en lectura (A1/D2b). */
  vencido: boolean;
}

/** UCE-LAB-09 (S7): reversión total o parcial del retiro original. */
export async function registrarDevolucion(d: DatosDevolucion): Promise<void> {
  const local = () => {
    const lote = d.retiro.alloc[0]?.codigo;
    const estado = d.vencido ? 'Vencido — no utilizable' : 'Utilizable';
    setInv((s) => ({
      ...s,
      insumos: s.insumos.map((i) =>
        i.id === d.insumo.id
          ? { ...i, lotes: i.lotes.map((l) => (l.codigo === lote ? { ...l, actual: l.actual + d.cantidad } : l)) }
          : i,
      ),
      movs: [
        {
          id: `M-${Date.now() % 10000}`,
          insumoId: d.insumo.id,
          ...nowStamp(),
          tipo: 'Devolución',
          cantidad: d.cantidad,
          alloc: [{ codigo: lote ?? '—', cant: d.cantidad }],
          destino: `Ret. ${d.retiro.id} · ${estado} · ${d.ubicacion}`,
          usuario: currentUser(),
          devuelto: 0,
        },
        ...s.movs.map((m) => (m.id === d.retiro.id ? { ...m, devuelto: m.devuelto + d.cantidad } : m)),
      ],
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'DEVOLUCION',
      entidad: 'MovimientoInsumo',
      entidadId: d.retiro.id,
      resumen: `Devolución de ${u(d.cantidad, d.insumo.unidad)} de ${d.insumo.nombre} (${estado})`,
    });
  };
  // El retiro referenciado solo existe en el demo (ids `M-####`).
  if (!backendInsumosVivo || d.retiro.id.startsWith('M-')) {
    local();
    return;
  }
  await escribir(
    async () => {
      const ubicacionId = await asegurarUbicacion(d.ubicacion);
      await createMovimiento(loadToken(), {
        tipo_movimiento: 'devolucion',
        devolucion_referencia_id: d.retiro.id,
        cantidad: d.cantidad,
        ubicacion_id: ubicacionId,
      });
    },
    local,
  );
}

export interface DatosInsumo {
  nombre: string;
  descripcion: string;
  unidad: string;
  categoria: string;
  ubicacion: string;
  umbral: number;
  dias: number;
}

/** UCE-LAB-06 (S4): alta y edición del catálogo, unicidad de nombre en servicio. */
export async function guardarInsumo(datos: DatosInsumo, original?: Insumo): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      insumos: original
        ? s.insumos.map((i) => (i.id === original.id ? { ...i, ...datos } : i))
        : [...s.insumos, { id: `N${Date.now() % 100000}`, activo: true, lotes: [], ...datos }],
    }));
    logAudit({
      modulo: 'Insumos',
      accion: original ? 'MODIFICAR' : 'CREAR',
      entidad: 'Insumo',
      entidadId: original?.id ?? datos.nombre,
      resumen: `${original ? 'Edición' : 'Alta'} de insumo ${datos.nombre}`,
    });
  };
  await escribir(
    async () => {
      const payload = {
        nombre: datos.nombre,
        descripcion: datos.descripcion || '',
        unidad_medida: datos.unidad,
        categoria_id: await asegurarCategoria(datos.categoria),
        ubicacion_id: await asegurarUbicacion(datos.ubicacion),
        umbral_minimo: datos.umbral,
        dias_alerta_vencimiento: datos.dias,
      };
      if (original && esReal(original)) {
        await updateInsumo(loadToken(), original.id, payload);
      } else if (original) {
        await updateInsumo(loadToken(), await asegurarInsumo(original), payload);
      } else {
        await createInsumo(loadToken(), payload);
      }
    },
    local,
  );
}

/** Baja lógica: conserva el histórico (UCE-LAB-06 exc. paso 6, S4.4). */
export async function cambiarEstadoInsumo(insumo: Insumo, activo: boolean): Promise<void> {
  const local = () => {
    setInv((s) => ({ ...s, insumos: s.insumos.map((x) => (x.id === insumo.id ? { ...x, activo } : x)) }));
    logAudit({
      modulo: 'Insumos',
      accion: activo ? 'MODIFICAR' : 'DESACTIVAR',
      entidad: 'Insumo',
      entidadId: insumo.id,
      resumen: `${activo ? 'Reactivación' : 'Baja lógica'} de ${insumo.nombre}`,
      cambios: [{ campo: 'estado', antes: activo ? 'Inactivo' : 'Activo', despues: activo ? 'Activo' : 'Inactivo' }],
    });
  };
  await escribir(
    async () => {
      const id = await asegurarInsumo(insumo);
      if (activo) await updateInsumo(loadToken(), id, { estado: 'activo' });
      else await deactivateInsumo(loadToken(), id);
    },
    local,
  );
}

/** UCE-LAB-08 (S6): umbral mínimo y días de anticipación, ambos mayores a cero. */
export async function guardarUmbrales(insumo: Insumo, umbral: number, dias: number): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      insumos: s.insumos.map((x) => (x.id === insumo.id ? { ...x, umbral, dias } : x)),
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'MODIFICAR',
      entidad: 'Insumo',
      entidadId: insumo.id,
      resumen: `Umbrales de ${insumo.nombre} actualizados`,
      cambios: [
        { campo: 'umbral_minimo', antes: u(insumo.umbral, insumo.unidad), despues: u(umbral, insumo.unidad) },
        { campo: 'dias_alerta_vencimiento', antes: `${insumo.dias}`, despues: `${dias}` },
      ],
    });
  };
  await escribir(
    async () => {
      await updateUmbrales(loadToken(), await asegurarInsumo(insumo), {
        umbral_minimo: umbral,
        dias_alerta_vencimiento: dias,
      });
    },
    local,
  );
}

/* ─── Catálogos (UCE-LAB-12 · RF-17) ─────────────────────── */

export async function guardarCategoria(nombre: string, descripcion: string, original?: Cat): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      categorias: original
        ? s.categorias.map((c) => (c.id === original.id ? { ...c, nombre, descripcion } : c))
        : [...s.categorias, { id: nombre, nombre, descripcion, activo: true }],
      insumos: original ? s.insumos.map((i) => (i.categoria === original.nombre ? { ...i, categoria: nombre } : i)) : s.insumos,
    }));
    logAudit({
      modulo: 'Insumos',
      accion: original ? 'MODIFICAR' : 'CREAR',
      entidad: 'CategoriaInsumo',
      entidadId: nombre,
      resumen: `${original ? 'Edición' : 'Alta'} de categoría ${nombre}`,
    });
  };
  await escribir(
    async () => {
      if (original) {
        const id = idsCategorias.get(clave(original.nombre)) ?? (await asegurarCategoria(original.nombre));
        await updateCategoriaInsumo(loadToken(), id, { nombre, descripcion: descripcion || '' });
      } else {
        await createCategoriaInsumo(loadToken(), { nombre, descripcion: descripcion || '' });
      }
    },
    local,
  );
}

/** Baja lógica conservando los insumos asociados (UCE-LAB-12 exc. paso 6). */
export async function cambiarEstadoCategoria(cat: Cat, activo: boolean): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      categorias: s.categorias.map((c) => (c.id === cat.id ? { ...c, activo } : c)),
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'MODIFICAR',
      entidad: 'CategoriaInsumo',
      entidadId: cat.id,
      resumen: `${activo ? 'Reactivación' : 'Baja lógica'} de categoría ${cat.nombre}`,
      cambios: [{ campo: 'estado', antes: activo ? 'Inactivo' : 'Activo', despues: activo ? 'Activo' : 'Inactivo' }],
    });
  };
  await escribir(
    async () => {
      const id = await asegurarCategoria(cat.nombre);
      if (activo) await updateCategoriaInsumo(loadToken(), id, { estado: 'activo' });
      else await deactivateCategoriaInsumo(loadToken(), id);
    },
    local,
  );
}

export async function guardarUbicacion(nombre: string, descripcion: string, original?: Ubi): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      ubicaciones: original
        ? s.ubicaciones.map((x) => (x.id === original.id ? { ...x, nombre, descripcion } : x))
        : [...s.ubicaciones, { id: nombre, nombre, descripcion, activo: true }],
      insumos: original ? s.insumos.map((i) => (i.ubicacion === original.nombre ? { ...i, ubicacion: nombre } : i)) : s.insumos,
    }));
    logAudit({
      modulo: 'Insumos',
      accion: original ? 'MODIFICAR' : 'CREAR',
      entidad: 'UbicacionAlmacenamiento',
      entidadId: nombre,
      resumen: `${original ? 'Edición' : 'Alta'} de ubicación ${nombre}`,
    });
  };
  await escribir(
    async () => {
      if (original) {
        const id = idsUbicaciones.get(clave(original.nombre)) ?? (await asegurarUbicacion(original.nombre));
        await updateUbicacion(loadToken(), id, { nombre, descripcion: descripcion || '' });
      } else {
        await createUbicacion(loadToken(), { nombre, descripcion: descripcion || '' });
      }
    },
    local,
  );
}

export async function cambiarEstadoUbicacion(ubi: Ubi, activo: boolean): Promise<void> {
  const local = () => {
    setInv((s) => ({
      ...s,
      ubicaciones: s.ubicaciones.map((x) => (x.id === ubi.id ? { ...x, activo } : x)),
    }));
    logAudit({
      modulo: 'Insumos',
      accion: 'MODIFICAR',
      entidad: 'UbicacionAlmacenamiento',
      entidadId: ubi.id,
      resumen: `${activo ? 'Reactivación' : 'Baja lógica'} de ubicación ${ubi.nombre}`,
      cambios: [{ campo: 'estado', antes: activo ? 'Inactivo' : 'Activo', despues: activo ? 'Activo' : 'Inactivo' }],
    });
  };
  await escribir(
    async () => {
      const id = await asegurarUbicacion(ubi.nombre);
      if (activo) await updateUbicacion(loadToken(), id, { estado: 'activo' });
      else await deactivateUbicacion(loadToken(), id);
    },
    local,
  );
}

/* ─── Alertas (UCE-LAB-17 · RF-09) ───────────────────────── */

export interface Alerta {
  tipo: 'stock' | 'vencimiento';
  insumoId: string;
  insumo: string;
  unidad: string;
  stock: number;
  umbral: number;
  loteId: string | null;
  lote: string | null;
  /** `dd/mm/yyyy`. */
  vence: string | null;
  dias: number | null;
  motivo: string;
  detalle: string;
  tone: Tone;
}

const HOY_ISO = arToIso(fmtDate(HOY));

function mapearAlerta(a: AlertaApi): Alerta {
  const vence = a.fecha_vencimiento ? isoToAr(a.fecha_vencimiento) : null;
  const dias = a.fecha_vencimiento ? diasHasta(vence ?? '') : null;
  const agotado = a.tipo === 'stock' && a.stock_actual === 0;
  // S10.1: el vencimiento «dentro de dias_alerta_vencimiento» incluye el ya
  // ocurrido (días negativos); un lote vencido alerta con más razón (D2b).
  const vencido = a.tipo === 'vencimiento' && !!vence && arToIso(vence) < HOY_ISO;
  return {
    tipo: a.tipo,
    insumoId: a.insumo_id,
    insumo: a.insumo_nombre,
    unidad: a.unidad_medida,
    stock: Number(a.stock_actual),
    umbral: Number(a.umbral_minimo),
    loteId: a.lote_id,
    lote: a.numero_lote,
    vence,
    dias,
    motivo: a.tipo === 'stock' ? (agotado ? 'Agotado' : 'Bajo mínimo') : vencido ? 'Vencido' : 'Por vencer',
    detalle:
      a.tipo === 'stock'
        ? `${num(a.stock_actual)} / mín. ${num(a.umbral_minimo)} ${a.unidad_medida}`
        : vencido
          ? `vencido hace ${Math.abs(dias ?? 0)} días`
          : `vence en ${dias} días`,
    tone: (a.tipo === 'stock' && agotado) || vencido ? 'red' : 'amber',
  };
}

/** Same rule as S10.1, derived locally so the demo dataset still alerts. */
function alertasLocales(): Alerta[] {
  const out: Alerta[] = [];
  for (const i of invStore.get().insumos.filter((x) => x.activo)) {
    const c = calc(i);
    if (c.agotado || c.bajo) {
      out.push({
        tipo: 'stock',
        insumoId: i.id,
        insumo: i.nombre,
        unidad: i.unidad,
        stock: c.stock,
        umbral: i.umbral,
        loteId: null,
        lote: null,
        vence: null,
        dias: null,
        motivo: c.agotado ? 'Agotado' : 'Bajo mínimo',
        detalle: `${num(c.stock)} / mín. ${num(i.umbral)} ${i.unidad}`,
        tone: c.agotado ? 'red' : 'amber',
      });
    }
    for (const l of c.conStock) {
      if (l.vence && diasHasta(l.vence) <= i.dias) {
        const vencido = loteVencido(l);
        out.push({
          tipo: 'vencimiento',
          insumoId: i.id,
          insumo: i.nombre,
          unidad: i.unidad,
          stock: c.stock,
          umbral: i.umbral,
          loteId: l.id,
          lote: l.codigo,
          vence: l.vence,
          dias: diasHasta(l.vence),
          motivo: vencido ? 'Vencido' : 'Por vencer',
          detalle: vencido ? `vencido hace ${Math.abs(diasHasta(l.vence ?? ''))} días` : `vence en ${diasHasta(l.vence)} días`,
          tone: vencido ? 'red' : 'amber',
        });
      }
    }
  }
  return ordenarAlertas(out);
}

function ordenarAlertas(list: Alerta[]): Alerta[] {
  const severidad = (a: Alerta) => (a.tipo === 'stock' ? (a.stock === 0 ? 0 : 1) : 2);
  return [...list].sort((a, b) => severidad(a) - severidad(b) || (a.dias ?? 0) - (b.dias ?? 0) || a.insumo.localeCompare(b.insumo));
}

/**
 * Alertas de stock y vencimiento (S10). Sin backend disponible se derivan del
 * dataset demo con la misma regla, así la tarjeta del panel nunca queda vacía
 * por construcción.
 */
export async function cargarAlertas(limit = 20): Promise<Alerta[]> {
  try {
    const pagina = await listAlertas(loadToken(), { limit });
    return ordenarAlertas(pagina.items.map(mapearAlerta));
  } catch {
    return alertasLocales().slice(0, limit);
  }
}

/* ─── Selector de análisis (S2.6: `GET /analisis` ya implementado) ── */

export async function cargarAnalisisDestino(): Promise<AnalisisDestino[]> {
  try {
    const pagina = await listAnalisis(loadToken(), { limit: 100 });
    if (pagina.items.length === 0) return ANALISIS_SEL;
    return pagina.items.map((a) => ({
      id: a.id,
      tipo: a.tipo_analisis_nombre,
      paciente: `${a.paciente_apellido}, ${a.paciente_nombre}`,
      dni: a.paciente_dni,
    }));
  } catch {
    return ANALISIS_SEL;
  }
}

/* ─── Exportación de trazabilidad (UCE-LAB-07 paso 5, A9) ── */

/**
 * CSV del resultado visible. Con backend usa `/movimientos-inventario/exportar`
 * (BOM UTF-8 y `;`, convención del repo); sin backend arma el CSV localmente
 * desde las filas filtradas del store. No persiste ningún reporte (A9).
 */
export async function exportarTrazabilidad(filters: {
  insumoId?: string;
  tipo?: Mov['tipo'];
  desde?: string;
  hasta?: string;
  filas: Mov[];
}): Promise<void> {
  if (!backendInsumosVivo) {
    descargarCsvLocal(filters.filas);
    return;
  }
  try {
    const blob = await exportarMovimientos(loadToken(), {
      insumo_id: filters.insumoId,
      tipo_movimiento: filters.tipo ? (filters.tipo === 'Ingreso' ? 'ingreso' : filters.tipo === 'Retiro' ? 'retiro' : 'devolucion') : undefined,
      fecha_desde: filters.desde || undefined,
      fecha_hasta: filters.hasta || undefined,
    });
    descargarBlob(blob, `movimientos_${filters.desde ?? 'inicio'}_${filters.hasta ?? 'hoy'}.csv`);
  } catch (e) {
    if (endpointAusente(e)) {
      descargarCsvLocal(filters.filas);
      return;
    }
    throw e;
  }
}

function descargarCsvLocal(filas: Mov[]): void {
  const rows = [
    ['Fecha', 'Hora', 'Tipo', 'Cantidad', 'Lote', 'Destino/origen', 'Usuario'],
    ...filas.map((m) => [m.fecha, m.hora, m.tipo, String(m.cantidad), m.alloc.map((a) => a.codigo).join(', '), m.destino, m.usuario]),
  ];
  const csv = rows.map((r) => r.map((c) => `"${c.replace(/"/g, '""')}"`).join(';')).join('\n');
  descargarBlob(new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' }), `movimientos_hoy.csv`);
}

function descargarBlob(blob: Blob, nombre: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = nombre;
  a.click();
  URL.revokeObjectURL(url);
}
