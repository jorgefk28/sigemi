import { useCallback, useEffect, useState } from 'react';
import { Banner, Btn, Empty, Pill } from './ui';
import { ErrorState, Skeleton } from '../sigemi/core';
import { getDisponibilidad, type BloqueoAgenda, type ConfiguracionAgenda, type FranjaDisponibilidad, type PeriodoInhabilitado, type TurnoAgenda } from '../../api/agenda';
import {
  aMinutos,
  construirFranjas,
  cubreFecha,
  cubreHora,
  deMinutos,
  ETIQUETA_ESTADO,
  fechaDe,
  fechaAr,
  horaDe,
  TONO_ESTADO,
} from '../../data/agendaDemo';
import { loadToken } from '../../session/sessionStore';
import type { AgendaNav } from './agendaNav';

/**
 * P7 — temporal grid (`odd/design/screen-design-plan.md` §3).
 *
 * Two modes, one pattern (A16): `gestion` renders the occupied and free
 * blocks with their actions (REC-U01); `seleccion` renders the availability
 * the backend computed (A15) as clickable blocks (REC-U02/U03/U04).
 */

export type VistaAgenda = 'Día' | 'Semana' | 'Mes';

/* ─── Celdas derivadas de la configuración y las filas ───── */

export interface CeldaDia {
  fecha: string;
  horaInicio: string;
  horaFin: string;
  turnos: TurnoAgenda[];
  bloqueo?: BloqueoAgenda;
  periodo?: PeriodoInhabilitado;
  /** Present only on blocks no configured franja covers. */
  fueraDeFranja?: boolean;
}

/**
 * Blocks of one day: configured franjas plus ad-hoc rows for turnos that no
 * franja covers (the configuration may have changed since they were booked).
 * Bloqueos and periodos overlay the blocks they cover.
 */
export function construirCeldasDia(
  config: ConfiguracionAgenda,
  fecha: string,
  turnos: TurnoAgenda[],
  bloqueos: BloqueoAgenda[],
  periodos: PeriodoInhabilitado[],
): CeldaDia[] {
  const delDia = turnos.filter((t) => fechaDe(t.fecha_hora) === fecha);
  const enFranja = new Set<string>();
  const celdas: CeldaDia[] = [];

  for (const franja of construirFranjas(config, fecha)) {
    const desde = aMinutos(franja.horaInicio);
    const hasta = aMinutos(franja.horaFin);
    const turnosFranja = delDia.filter((t) => {
      const ocupado = fechaDe(t.fecha_hora) === fecha && aMinutos(horaDe(t.fecha_hora)) >= desde && aMinutos(horaDe(t.fecha_hora)) < hasta;
      if (ocupado) {
        enFranja.add(t.id);
      }
      return ocupado;
    });
    celdas.push({
      fecha,
      horaInicio: franja.horaInicio,
      horaFin: franja.horaFin,
      turnos: turnosFranja,
      bloqueo: bloqueos.find((b) => b.estado === 'activo' && cubreFecha(b, fecha) && cubreHora(b, franja.horaInicio)),
      periodo: periodos.find((p) => p.estado === 'activo' && cubreFecha(p, fecha) && cubreHora(p, franja.horaInicio)),
    });
  }

  for (const turno of delDia) {
    if (!enFranja.has(turno.id)) {
      const inicio = aMinutos(horaDe(turno.fecha_hora));
      celdas.push({
        fecha,
        horaInicio: horaDe(turno.fecha_hora),
        horaFin: deMinutos(inicio + config.duracion_turno),
        turnos: [turno],
        fueraDeFranja: true,
      });
    }
  }
  return celdas.sort((a, b) => aMinutos(a.horaInicio) - aMinutos(b.horaInicio));
}

/* ─── Pill de estado ─────────────────────────────────────── */

export function EstadoTurnoPill({ estado }: { estado: TurnoAgenda['estado'] }) {
  return <Pill tone={TONO_ESTADO[estado]}>{ETIQUETA_ESTADO[estado]}</Pill>;
}

/* ─── Modo gestión: la grilla de REC-U01 ─────────────────── */

export function AgendaGrilla({
  vista,
  dias,
  maxPorFranja,
  esAdmin,
  turnoIdSeleccionado,
  onTurnoClick,
  onBloqueoClick,
  onDiaClick,
}: {
  vista: VistaAgenda;
  /** One entry per visible day, ordered. */
  dias: { fecha: string; celdas: CeldaDia[] }[];
  maxPorFranja: number;
  esAdmin: boolean;
  turnoIdSeleccionado?: string;
  onTurnoClick: (turno: TurnoAgenda) => void;
  onBloqueoClick: (bloqueo: BloqueoAgenda) => void;
  onDiaClick: (fecha: string) => void;
}) {
  if (dias.every((d) => d.celdas.length === 0)) {
    return <Empty title="No hay turnos en este período" />;
  }
  if (vista === 'Día') {
    return <GrillaDia dia={dias[0]} {...{ maxPorFranja, esAdmin, turnoIdSeleccionado, onTurnoClick, onBloqueoClick }} />;
  }
  if (vista === 'Semana') {
    return <GrillaSemana dias={dias} onDiaClick={onDiaClick} />;
  }
  return <GrillaMes dias={dias} onDiaClick={onDiaClick} />;
}

function GrillaDia({
  dia,
  maxPorFranja,
  esAdmin,
  turnoIdSeleccionado,
  onTurnoClick,
  onBloqueoClick,
}: {
  dia: { fecha: string; celdas: CeldaDia[] };
  maxPorFranja: number;
  esAdmin: boolean;
  turnoIdSeleccionado?: string;
  onTurnoClick: (turno: TurnoAgenda) => void;
  onBloqueoClick: (bloqueo: BloqueoAgenda) => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      {dia.celdas.map((celda) => {
        if (celda.periodo) {
          return (
            <div
              key={`${celda.horaInicio}-periodo`}
              className="flex items-center justify-between gap-3 rounded border border-border bg-[#e5e7eb] px-4 py-2.5 text-[12.5px] text-text-primary"
              data-testid={`celda-${celda.horaInicio}`}
            >
              <span className="font-mono text-[12px] text-text-secondary">{celda.horaInicio}–{celda.horaFin}</span>
              <span className="font-semibold tracking-[0.04em] uppercase">Inhabilitada — {celda.periodo.motivo}</span>
            </div>
          );
        }
        if (celda.bloqueo) {
          return (
            <div
              key={`${celda.horaInicio}-bloqueo`}
              className="flex items-center justify-between gap-3 rounded border border-[#fca5a5] bg-cancelado-bg px-4 py-2.5 text-[12.5px] text-cancelado-text"
              data-testid={`celda-${celda.horaInicio}`}
            >
              <span className="font-mono text-[12px]">{celda.horaInicio}–{celda.horaFin}</span>
              <span className="font-semibold tracking-[0.04em] uppercase">No disponible — {celda.bloqueo.motivo}</span>
              {esAdmin && (
                <Btn variant="danger" onClick={() => onBloqueoClick(celda.bloqueo!)}>
                  Desbloquear
                </Btn>
              )}
            </div>
          );
        }
        const libres = Math.max(0, maxPorFranja - celda.turnos.length);
        return (
          <div
            key={celda.horaInicio}
            className="flex flex-wrap items-center gap-3 rounded border border-border-light bg-surface px-4 py-2.5"
            data-testid={`celda-${celda.horaInicio}`}
          >
            <span className="font-mono text-[12px] font-semibold text-text-primary">
              {celda.horaInicio}–{celda.horaFin}
            </span>
            <div className="flex flex-1 flex-wrap items-center gap-2">
              {celda.turnos.map((turno) => (
                <button
                  key={turno.id}
                  onClick={() => onTurnoClick(turno)}
                  className={`flex cursor-pointer flex-col items-start gap-1 rounded border px-3 py-2 text-left ${
                    turnoIdSeleccionado === turno.id
                      ? 'border-accent bg-[#eff6ff]'
                      : 'border-border-light bg-bg hover:border-border'
                  }`}
                  aria-pressed={turnoIdSeleccionado === turno.id}
                >
                  <span className="text-[12.5px] font-semibold text-text-primary">
                    {turno.paciente_apellido}, {turno.paciente_nombre}
                  </span>
                  <span className="font-mono text-[11px] text-text-muted">DNI {turno.paciente_dni}</span>
                  <span className="flex items-center gap-1.5">
                    <EstadoTurnoPill estado={turno.estado} />
                    {turno.reprogramaciones > 0 && (
                      <span className="text-[11px] text-text-muted">↻ {turno.reprogramaciones}</span>
                    )}
                  </span>
                  {turno.tipo_analisis_nombre && (
                    <span className="text-[11.5px] text-text-secondary">{turno.tipo_analisis_nombre}</span>
                  )}
                </button>
              ))}
              {celda.turnos.length === 0 && (
                <span className="text-[12px] text-text-muted">Libre</span>
              )}
              {libres > 0 && celda.turnos.length > 0 && (
                <span className="text-[11px] text-text-muted">+{libres} {libres === 1 ? 'cupos libres' : 'cupos libres'}</span>
              )}
            </div>
            {celda.fueraDeFranja && (
              <span className="text-[10.5px] font-semibold tracking-[0.05em] text-amber-700 uppercase">Fuera de franja</span>
            )}
          </div>
        );
      })}
    </div>
  );
}

function GrillaSemana({
  dias,
  onDiaClick,
}: {
  dias: { fecha: string; celdas: CeldaDia[] }[];
  onDiaClick: (fecha: string) => void;
}) {
  const horas = [...new Set(dias.flatMap((d) => d.celdas.map((c) => c.horaInicio)))].sort();
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12px]">
        <thead>
          <tr className="bg-[#f9fafb]">
            <th className="border-b border-border px-2 py-2 text-left text-[10.5px] font-semibold tracking-[0.06em] text-text-secondary uppercase">Franja</th>
            {dias.map((d) => (
              <th key={d.fecha} className="border-b border-border px-2 py-2 text-left text-[10.5px] font-semibold tracking-[0.06em] text-text-secondary uppercase">
                {fechaAr(d.fecha)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {horas.map((hora) => (
            <tr key={hora} className="border-b border-border-light">
              <td className="px-2 py-2 font-mono text-[11.5px] text-text-secondary">{hora}</td>
              {dias.map((d) => {
                const celda = d.celdas.find((c) => c.horaInicio === hora);
                if (!celda) {
                  return <td key={d.fecha} className="px-2 py-2 text-text-muted">—</td>;
                }
                if (celda.periodo) {
                  return <td key={d.fecha} className="bg-[#e5e7eb] px-2 py-2 text-[10.5px] font-semibold text-text-secondary uppercase">Inhabilitada</td>;
                }
                if (celda.bloqueo) {
                  return <td key={d.fecha} className="bg-cancelado-bg px-2 py-2 text-[10.5px] font-semibold text-cancelado-text uppercase">No disponible</td>;
                }
                return (
                  <td key={d.fecha} className="px-2 py-2">
                    <button
                      onClick={() => onDiaClick(d.fecha)}
                      className="cursor-pointer rounded border border-transparent bg-transparent px-1.5 py-1 text-left hover:border-border"
                      title={`Ver ${fechaAr(d.fecha)} ${hora}`}
                    >
                      {celda.turnos.length > 0 ? (
                        <span className="inline-flex items-center gap-1">
                          <span className="font-mono font-semibold text-text-primary">{celda.turnos.length}</span>
                          <span className="text-text-secondary">turno{celda.turnos.length > 1 ? 's' : ''}</span>
                        </span>
                      ) : (
                        <span className="text-text-muted">Libre</span>
                      )}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function GrillaMes({
  dias,
  onDiaClick,
}: {
  dias: { fecha: string; celdas: CeldaDia[] }[];
  onDiaClick: (fecha: string) => void;
}) {
  const primer = dias[0];
  const [y, m] = primer.fecha.split('-').map(Number);
  const primerDia = new Date(y, m - 1, 1);
  const huecos = primerDia.getDay() === 0 ? 6 : primerDia.getDay() - 1;
  return (
    <div className="grid grid-cols-7 gap-1.5">
      {Array.from({ length: huecos }, (_, i) => (
        <div key={`hueco-${i}`} />
      ))}
      {dias.map((d) => {
        const activos = d.celdas.reduce((n, c) => n + c.turnos.filter((t) => t.estado === 'confirmado' || t.estado === 'pendiente').length, 0);
        const bloqueada = d.celdas.some((c) => c.bloqueo);
        const inhabilitada = d.celdas.some((c) => c.periodo);
        return (
          <button
            key={d.fecha}
            onClick={() => onDiaClick(d.fecha)}
            className={`flex min-h-[72px] cursor-pointer flex-col gap-1 rounded border p-2 text-left ${
              inhabilitada
                ? 'border-border bg-[#e5e7eb] text-text-secondary'
                : bloqueada
                  ? 'border-[#fca5a5] bg-cancelado-bg text-cancelado-text'
                  : 'border-border-light bg-surface hover:border-border'
            }`}
          >
            <span className="font-mono text-[12px] font-semibold text-text-primary">{Number(d.fecha.slice(8))}</span>
            {activos > 0 && <span className="text-[11px] text-text-secondary">{activos} turno{activos > 1 ? 's' : ''}</span>}
            {bloqueada && <span className="text-[10px] font-semibold uppercase">Bloqueado</span>}
            {inhabilitada && <span className="text-[10px] font-semibold uppercase">Inhabilitado</span>}
          </button>
        );
      })}
    </div>
  );
}

/* ─── Modo selección: la disponibilidad del backend (A15/A16) ── */

export interface EstadoDisponibilidad {
  franjas: FranjaDisponibilidad[] | null;
  cargando: boolean;
  error: boolean;
  reintentar: () => void;
}

/**
 * Availability of one date, straight from the backend (A15). No date picked
 * yet → `franjas` is `null` and nothing is requested.
 */
export function useDisponibilidad(fecha: string, profesionalId?: string | null): EstadoDisponibilidad {
  const [franjas, setFranjas] = useState<FranjaDisponibilidad[] | null>(null);
  const [cargando, setCargando] = useState(false);
  const [error, setError] = useState(false);

  const cargar = useCallback(() => {
    if (!fecha) {
      setFranjas(null);
      setCargando(false);
      setError(false);
      return;
    }
    setCargando(true);
    setError(false);
    getDisponibilidad(loadToken(), { desde: fecha, hasta: fecha, profesional_id: profesionalId ?? undefined })
      .then((pagina) => {
        setFranjas(pagina.items);
        setCargando(false);
      })
      .catch(() => {
        // A15: the formula is never recomputed on the client. A missing or
        // failing endpoint shows the transport state, not a fabricated grid.
        setCargando(false);
        setError(true);
      });
  }, [fecha, profesionalId]);

  useEffect(() => {
    cargar();
  }, [cargar]);

  return { franjas, cargando, error, reintentar: cargar };
}

export function GrillaSeleccion({
  disponibilidad,
  fecha,
  franjaSeleccionada,
  onSeleccion,
}: {
  disponibilidad: EstadoDisponibilidad;
  /** `YYYY-MM-DD`; empty means no date picked. */
  fecha: string;
  franjaSeleccionada?: string;
  onSeleccion: (franja: FranjaDisponibilidad) => void;
}) {
  if (!fecha) {
    return <Empty title="Elegí una fecha para ver la disponibilidad" />;
  }
  if (disponibilidad.cargando) {
    return <Skeleton rows={6} />;
  }
  if (disponibilidad.error) {
    return (
      <ErrorState text="No se pudo cargar la disponibilidad" onRetry={disponibilidad.reintentar} />
    );
  }
  const franjas = disponibilidad.franjas ?? [];
  if (franjas.length === 0) {
    return <Empty title="Sin disponibilidad para esta fecha" />;
  }
  return (
    <div className="flex flex-col gap-1.5" role="listbox" aria-label="Franjas disponibles">
      {franjas.map((franja) => {
        const clave = `${franja.fecha}T${franja.hora_inicio}`;
        const seleccionada = franjaSeleccionada === clave;
        const libre = franja.cupos > 0;
        return (
          <button
            key={clave}
            type="button"
            role="option"
            aria-selected={seleccionada}
            disabled={!libre}
            onClick={() => onSeleccion(franja)}
            className={`flex cursor-pointer items-center justify-between gap-3 rounded border px-4 py-2.5 text-left text-[12.5px] disabled:cursor-not-allowed disabled:opacity-40 ${
              seleccionada ? 'border-accent bg-[#eff6ff]' : 'border-border-light bg-surface hover:border-border'
            }`}
          >
            <span className="font-mono text-[12px] font-semibold text-text-primary">
              {franja.hora_inicio}–{franja.hora_fin}
            </span>
            <span className={libre ? 'text-text-secondary' : 'font-semibold text-cancelado-text uppercase'}>
              {libre ? `${franja.cupos} ${franja.cupos === 1 ? 'cupo libre' : 'cupos libres'}` : 'Ocupado'}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/* ─── Aviso de bloqueo con turnos activos (A17) ───────────── */

export function AvisoTurnosActivos({
  turnos,
  onCancelar,
  nav,
}: {
  turnos: TurnoAgenda[];
  onCancelar: (turno: TurnoAgenda) => void;
  nav: AgendaNav;
}) {
  if (turnos.length === 0) {
    return null;
  }
  return (
    <Banner tone="red">
      <div className="flex flex-col gap-2">
        <span>
          Hay <strong>{turnos.length} turno{turnos.length > 1 ? 's' : ''} activo{turnos.length > 1 ? 's' : ''}</strong> en el
          rango. Resolvé cada uno (cancelarlo o reprogramarlo) antes de aplicar el bloqueo.
        </span>
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
          {turnos.map((turno) => (
            <li key={turno.id} className="flex flex-wrap items-center gap-2 text-[12px]">
              <span className="font-mono">{horaDe(turno.fecha_hora)}</span>
              <span className="font-semibold">
                {turno.paciente_apellido}, {turno.paciente_nombre}
              </span>
              <span className="font-mono text-text-secondary">DNI {turno.paciente_dni}</span>
              <Btn variant="danger" onClick={() => onCancelar(turno)}>
                Cancelar turno
              </Btn>
              <Btn variant="ghost" onClick={() => nav({ pantalla: 'reprogramar', turnoId: turno.id })}>
                Reprogramar →
              </Btn>
            </li>
          ))}
        </ul>
      </div>
    </Banner>
  );
}
