import { useCallback, useEffect, useMemo, useState } from 'react';
import { Banner, Btn, Field, inputCls, Modal, PageShell, Panel } from './ui';
import { Seg } from './formKit';
import { Check, HOY, Skeleton, toast, ToastHost, useSesion } from '../sigemi/core';
import { navPorPagina, type AgendaNav } from './agendaNav';
import {
  AvisoTurnosActivos,
  AgendaGrilla,
  EstadoTurnoPill,
  construirCeldasDia,
  type VistaAgenda,
} from './AgendaGrilla';
import type { BloqueoAgenda, EstadoTurno, TurnoAgenda } from '../../api/agenda';
import {
  agregarDias,
  bloqueosStore,
  configStore,
  esActivo,
  etiquetaDia,
  fechaAr,
  fechaDe,
  finDeMes,
  HOY_ISO,
  horaDe,
  inicioDeMes,
  inicioDeSemana,
  periodosStore,
  tiposBloqueoStore,
  turnosStore,
} from '../../data/agendaDemo';
import {
  bloquearDiaFranja,
  cancelar as cancelarTurno,
  cargarAgenda,
  desbloquear as desbloquearBloqueo,
  registrarAsistencia,
  turnosActivosEnRango,
} from '../../data/agenda';
import { mensajeDeError } from '../../data/pacientes';

/**
 * REC-U01 · Gestión de Agenda (P7).
 *
 * Respaldo: UCE-REC-06 pasos 1-4, UCE-REC-08 pasos 1-8, UCE-REC-27 pasos 1-8,
 * UCE-REC-15 (diálogo de asistencia), UCE-REC-20/21/22 puntos de entrada;
 * postcondición UC-REC-30. Especificación aprobada en `## Screens`
 * («Paso 3 (cerrado)») de `odd/tasks/04-recepcion-turnos.md`.
 *
 * Frontend role gating is presentation only (R2): the backend keeps enforcing
 * `require_roles`; the admin-only actions (bloquear, desbloquear,
 * configuración) are hidden from a bioquímico.
 */

type Dialogo =
  | { kind: 'asistencia'; turno: TurnoAgenda }
  | { kind: 'cancelar'; turno: TurnoAgenda }
  | { kind: 'bloquear' }
  | { kind: 'desbloquear'; bloqueo: BloqueoAgenda };

const ESTADOS_UI: Record<EstadoTurno, string> = {
  confirmado: 'Confirmado',
  pendiente: 'Pendiente',
  cancelado: 'Cancelado',
  atendido: 'Atendido',
  no_asistio: 'No asistió',
};

const MENOS_DE_24H = 24 * 60 * 60 * 1000;

/** REC-21 exc paso 2: cancelling close to the slot needs an extra confirm. */
const inminente = (fechaHora: string): boolean =>
  new Date(fechaHora).getTime() - HOY.getTime() < MENOS_DE_24H;

export function AgendaGestionView({ nav }: { nav: AgendaNav }) {
  const sesion = useSesion();
  const esAdmin = sesion.roles.includes('Administrador');
  const config = configStore.use();
  const turnos = turnosStore.use();
  const bloqueos = bloqueosStore.use();
  const periodos = periodosStore.use();

  const [anchor, setAnchor] = useState(HOY_ISO);
  const [vista, setVista] = useState<VistaAgenda>('Día');
  const [dni, setDni] = useState('');
  const [dniAplicado, setDniAplicado] = useState('');
  const [estado, setEstado] = useState<'' | EstadoTurno>('');
  const [cargando, setCargando] = useState(true);
  const [turnoSel, setTurnoSel] = useState<TurnoAgenda | null>(null);
  const [dialogo, setDialogo] = useState<Dialogo | null>(null);

  const ventana = useMemo(() => {
    if (vista === 'Día') {
      return { desde: anchor, hasta: anchor };
    }
    if (vista === 'Semana') {
      const lunes = inicioDeSemana(anchor);
      return { desde: lunes, hasta: agregarDias(lunes, 6) };
    }
    return { desde: inicioDeMes(anchor), hasta: finDeMes(anchor) };
  }, [vista, anchor]);

  const recargar = useCallback(() => {
    setCargando(true);
    cargarAgenda({ ...ventana, dni: dniAplicado || undefined, estado: estado || undefined })
      // A-16: a missing or failing endpoint leaves the demo rows on screen.
      .catch(() => undefined)
      .finally(() => setCargando(false));
  }, [ventana, dniAplicado, estado]);

  useEffect(() => {
    recargar();
  }, [recargar]);

  const visibles = useMemo(
    () =>
      turnos.filter((t) => {
        const fecha = fechaDe(t.fecha_hora);
        if (fecha < ventana.desde || fecha > ventana.hasta) {
          return false;
        }
        if (dniAplicado && t.paciente_dni.replace(/\./g, '') !== dniAplicado.replace(/\./g, '')) {
          return false;
        }
        if (estado && t.estado !== estado) {
          return false;
        }
        return true;
      }),
    [turnos, ventana, dniAplicado, estado],
  );

  const dias = useMemo(() => {
    const fechas: string[] = [];
    if (vista === 'Día') {
      fechas.push(anchor);
    } else if (vista === 'Semana') {
      for (let i = 0; i < 7; i += 1) {
        fechas.push(agregarDias(inicioDeSemana(anchor), i));
      }
    } else {
      for (let f = inicioDeMes(anchor); f <= finDeMes(anchor); f = agregarDias(f, 1)) {
        fechas.push(f);
      }
    }
    return fechas.map((fecha) => ({
      fecha,
      celdas: construirCeldasDia(config, fecha, visibles, bloqueos, periodos),
    }));
  }, [vista, anchor, config, visibles, bloqueos, periodos]);

  const acciones = (
    <>
      <Btn variant="primary" onClick={() => nav({ pantalla: 'turno-nuevo' })}>+ Nuevo Turno</Btn>
      <Btn onClick={() => nav({ pantalla: 'serie-nueva' })}>+ Nuevo Turno Seriado</Btn>
      {esAdmin && (
        <>
          <Btn onClick={() => setDialogo({ kind: 'bloquear' })}>Bloquear Día/Franja</Btn>
          <Btn onClick={() => nav({ pantalla: 'configuracion' })}>Configuración</Btn>
        </>
      )}
    </>
  );

  return (
    <PageShell
      activePage="Agenda y Turnos"
      onNavigate={navPorPagina(nav)}
      section="Principal"
      title="Gestión de Agenda"
      actions={acciones}
    >
      <div className="mx-auto flex max-w-[1200px] flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border-light bg-surface px-4 py-3">
          <div className="flex items-center gap-2">
            <Btn onClick={() => setAnchor(mover(anchor, vista, -1))} aria-label="Período anterior">◀</Btn>
            <span className="min-w-[190px] text-center text-[14px] font-bold text-text-primary">
              {etiquetaDia(anchor)}
            </span>
            <Btn onClick={() => setAnchor(mover(anchor, vista, 1))} aria-label="Período siguiente">▶</Btn>
            <Btn onClick={() => setAnchor(HOY_ISO)}>Hoy</Btn>
          </div>
          <Seg value={vista} options={['Día', 'Semana', 'Mes']} onChange={setVista} />
        </div>

        <form
          className="flex flex-wrap items-end gap-3 rounded-md border border-border-light bg-surface p-4"
          onSubmit={(e) => {
            e.preventDefault();
            setDniAplicado(dni.trim());
          }}
        >
          <div className="w-56">
            <Field label="DNI del paciente" hint="Coincidencia exacta y normalizada">
              <input value={dni} onChange={(e) => setDni(e.target.value)} placeholder="27384901" className={inputCls} />
            </Field>
          </div>
          <div className="w-44">
            <Field label="Estado del turno">
              <select value={estado} onChange={(e) => setEstado(e.target.value as '' | EstadoTurno)} className={inputCls}>
                <option value="">Todos</option>
                {(Object.keys(ESTADOS_UI) as EstadoTurno[]).map((k) => (
                  <option key={k} value={k}>{ESTADOS_UI[k]}</option>
                ))}
              </select>
            </Field>
          </div>
          <div className="flex gap-2 pb-[18px]">
            <Btn type="submit" variant="primary">Buscar</Btn>
            <Btn
              type="button"
              onClick={() => {
                setDni('');
                setDniAplicado('');
                setEstado('');
              }}
            >
              Limpiar
            </Btn>
          </div>
        </form>

        <div className={`grid gap-4 ${turnoSel ? 'lg:grid-cols-[1fr_320px]' : ''}`}>
          <Panel
            title={vista === 'Día' ? 'Programación del día' : vista === 'Semana' ? 'Programación semanal' : 'Calendario mensual'}
            meta={`${visibles.length} turno${visibles.length === 1 ? '' : 's'} en la ventana`}
            flush
          >
            <div className="p-4">
              {cargando && visibles.length === 0 ? (
                <Skeleton rows={7} />
              ) : (
                <AgendaGrilla
                  vista={vista}
                  dias={dias}
                  maxPorFranja={config.max_turnos_por_franja}
                  esAdmin={esAdmin}
                  turnoIdSeleccionado={turnoSel?.id}
                  onTurnoClick={setTurnoSel}
                  onBloqueoClick={(bloqueo) => setDialogo({ kind: 'desbloquear', bloqueo })}
                  onDiaClick={(fecha) => {
                    setAnchor(fecha);
                    setVista('Día');
                  }}
                />
              )}
            </div>
          </Panel>

          {turnoSel && (
            <Panel title="Detalle del turno">
              <div className="flex flex-col gap-3 text-[12.5px]">
                <div>
                  <div className="text-[15px] font-bold text-text-primary">
                    {turnoSel.paciente_apellido}, {turnoSel.paciente_nombre}
                  </div>
                  <div className="font-mono text-[11.5px] text-text-secondary">DNI {turnoSel.paciente_dni}</div>
                </div>
                <div className="flex flex-col gap-1.5">
                  <Dato label="Fecha y hora">
                    {fechaAr(fechaDe(turnoSel.fecha_hora))} · {horaDe(turnoSel.fecha_hora)}
                  </Dato>
                  <Dato label="Estado"><EstadoTurnoPill estado={turnoSel.estado} /></Dato>
                  {turnoSel.tipo_analisis_nombre && <Dato label="Tipo de análisis">{turnoSel.tipo_analisis_nombre}</Dato>}
                  <Dato label="Reprogramaciones">{turnoSel.reprogramaciones}</Dato>
                  {turnoSel.motivo_inasistencia && <Dato label="Motivo de inasistencia">{turnoSel.motivo_inasistencia}</Dato>}
                </div>
                <div className="mt-2 flex flex-col gap-2 border-t border-border-light pt-3">
                  {turnoSel.estado === 'confirmado' && fechaDe(turnoSel.fecha_hora) === HOY_ISO && (
                    <Btn variant="primary" onClick={() => setDialogo({ kind: 'asistencia', turno: turnoSel })}>
                      Registrar Asistencia
                    </Btn>
                  )}
                  {esActivo(turnoSel) && (
                    <>
                      <Btn variant="danger" onClick={() => setDialogo({ kind: 'cancelar', turno: turnoSel })}>
                        Cancelar Turno
                      </Btn>
                      <Btn onClick={() => nav({ pantalla: 'reprogramar', turnoId: turnoSel.id })}>
                        Reprogramar
                      </Btn>
                    </>
                  )}
                  {!esActivo(turnoSel) && (
                    <span className="text-[11.5px] text-text-muted">
                      El turno ya fue resuelto ({ESTADOS_UI[turnoSel.estado].toLowerCase()}).
                    </span>
                  )}
                </div>
              </div>
            </Panel>
          )}
        </div>
      </div>

      {dialogo?.kind === 'asistencia' && (
        <DialogoAsistencia turno={dialogo.turno} nav={nav} cerrar={() => setDialogo(null)} alRegistrar={recargar} />
      )}
      {dialogo?.kind === 'cancelar' && (
        <DialogoCancelar turno={dialogo.turno} cerrar={() => setDialogo(null)} alCancelar={recargar} />
      )}
      {dialogo?.kind === 'bloquear' && (
        <DialogoBloquear nav={nav} fechaInicial={anchor} cerrar={() => setDialogo(null)} alBloquear={recargar} />
      )}
      {dialogo?.kind === 'desbloquear' && (
        <DialogoDesbloquear bloqueo={dialogo.bloqueo} cerrar={() => setDialogo(null)} alDesbloquear={recargar} />
      )}
      <ToastHost />
    </PageShell>
  );
}

function Dato({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-[10.5px] font-semibold tracking-[0.06em] text-text-muted uppercase">{label}</span>
      <span className="text-right text-text-primary">{children}</span>
    </div>
  );
}

function mover(anchor: string, vista: VistaAgenda, direccion: number): string {
  if (vista === 'Día') {
    return agregarDias(anchor, direccion);
  }
  if (vista === 'Semana') {
    return agregarDias(anchor, direccion * 7);
  }
  const [y, m] = anchor.split('-').map(Number);
  const mes = new Date(y, m - 1 + direccion, 1);
  return `${mes.getFullYear()}-${String(mes.getMonth() + 1).padStart(2, '0')}-01`;
}

/* ─── Diálogo de asistencia (UCE-REC-15) ──────────────────── */

function DialogoAsistencia({
  turno,
  nav,
  cerrar,
  alRegistrar,
}: {
  turno: TurnoAgenda;
  nav: AgendaNav;
  cerrar: () => void;
  alRegistrar: () => void;
}) {
  const [asistencia, setAsistencia] = useState<'' | 'Presente' | 'Ausente'>('');
  const [motivo, setMotivo] = useState('');
  const [guardando, setGuardando] = useState(false);

  // UCE-REC-15 paso 6: a patient with incomplete demographics completes the
  // record first; the attendance is not registered from this dialog.
  const registroIncompleto = turno.paciente_nivel_registro === 'temprano';
  const puedeConfirmar = asistencia !== '' && !(asistencia === 'Presente' && registroIncompleto);

  const confirmar = () => {
    if (!puedeConfirmar || guardando) {
      return;
    }
    setGuardando(true);
    registrarAsistencia(
      turno,
      asistencia === 'Presente' ? 'presente' : 'ausente',
      asistencia === 'Ausente' ? motivo.trim() || undefined : undefined,
    )
      .then(() => {
        toast(
          asistencia === 'Presente'
            ? 'Asistencia registrada: turno atendido.'
            : 'Asistencia registrada: el bloque quedó liberado.',
        );
        cerrar();
        alRegistrar();
      })
      .catch((error: unknown) => {
        setGuardando(false);
        toast(mensajeDeError(error), 'red');
      });
  };

  return (
    <Modal
      title="Registrar asistencia"
      onClose={cerrar}
      footer={
        <>
          <Btn onClick={cerrar}>Cancelar</Btn>
          <Btn variant="primary" disabled={!puedeConfirmar || guardando} onClick={confirmar}>
            {guardando ? 'Guardando…' : 'Confirmar asistencia'}
          </Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4 text-[12.5px]">
        <p className="m-0">
          {turno.paciente_apellido}, {turno.paciente_nombre} · <span className="font-mono">{horaDe(turno.fecha_hora)}</span> ·{' '}
          <span className="font-mono">DNI {turno.paciente_dni}</span>
        </p>
        <Field label="Asistencia" required>
          <Seg value={asistencia} options={['Presente', 'Ausente']} onChange={setAsistencia} />
        </Field>
        {asistencia === 'Ausente' && (
          <Field label="Motivo de inasistencia" hint="Opcional (UCE-REC-15, secuencia Ausente paso 3)">
            <textarea
              value={motivo}
              onChange={(e) => setMotivo(e.target.value)}
              rows={3}
              className={`${inputCls} h-auto py-2`}
              placeholder="Motivo con el que el paciente comunicó la ausencia, si lo hizo"
            />
          </Field>
        )}
        {asistencia === 'Presente' && registroIncompleto && (
          <Banner tone="amber">
            <div className="flex flex-col gap-2">
              <span>
                El paciente tiene <strong>datos demográficos incompletos</strong> (alta temprana). Completá el registro
                antes de continuar (UCE-REC-15 paso 6).
              </span>
              <Btn onClick={() => nav({ pantalla: 'paciente-completar', dni: turno.paciente_dni })}>
                Completar registro del paciente
              </Btn>
            </div>
          </Banner>
        )}
      </div>
    </Modal>
  );
}

/* ─── Diálogo de cancelación (UCE-REC-21) ─────────────────── */

function DialogoCancelar({
  turno,
  cerrar,
  alCancelar,
}: {
  turno: TurnoAgenda;
  cerrar: () => void;
  alCancelar: () => void;
}) {
  const urgente = inminente(turno.fecha_hora);
  const [confirmado, setConfirmado] = useState(false);
  const [guardando, setGuardando] = useState(false);

  const confirmar = () => {
    if (guardando || (urgente && !confirmado)) {
      return;
    }
    setGuardando(true);
    cancelarTurno(turno)
      .then(() => {
        toast('Turno cancelado.');
        cerrar();
        alCancelar();
      })
      .catch((error: unknown) => {
        setGuardando(false);
        toast(mensajeDeError(error), 'red');
      });
  };

  return (
    <Modal
      title="Cancelar turno"
      onClose={cerrar}
      footer={
        <>
          <Btn onClick={cerrar}>Cerrar</Btn>
          <Btn variant="danger" disabled={(urgente && !confirmado) || guardando} onClick={confirmar}>
            {guardando ? 'Cancelando…' : 'Confirmar cancelación'}
          </Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4 text-[12.5px]">
        <p className="m-0">
          Vas a cancelar el turno de <strong>{turno.paciente_apellido}, {turno.paciente_nombre}</strong> del{' '}
          {fechaAr(fechaDe(turno.fecha_hora))} a las <span className="font-mono">{horaDe(turno.fecha_hora)}</span>. Sin
          confirmación no se modifica nada (UCE-REC-21 exc. paso 5).
        </p>
        {urgente && (
          <>
            <Banner tone="amber">
              El turno es <strong>en menos de 24 horas</strong>. Una cancelación a esta altura libera un bloque que
              difícilmente se reasigne (UCE-REC-21 exc. paso 2).
            </Banner>
            <Check checked={confirmado} onChange={setConfirmado}>
              Confirmo la cancelación con menos de 24 horas de anticipación
            </Check>
          </>
        )}
      </div>
    </Modal>
  );
}

/* ─── Diálogo de bloqueo (UCE-REC-08 + A17) ───────────────── */

function DialogoBloquear({
  nav,
  fechaInicial,
  cerrar,
  alBloquear,
}: {
  nav: AgendaNav;
  fechaInicial: string;
  cerrar: () => void;
  alBloquear: () => void;
}) {
  const tiposBloqueo = tiposBloqueoStore.use();
  const turnos = turnosStore.use();
  const [tipoId, setTipoId] = useState('');
  const [alcance, setAlcance] = useState<'' | 'Día completo' | 'Franja horaria'>('Día completo');
  const [desde, setDesde] = useState(fechaInicial);
  const [hasta, setHasta] = useState(fechaInicial);
  const [horaInicio, setHoraInicio] = useState('16:00');
  const [horaFin, setHoraFin] = useState('19:00');
  const [motivo, setMotivo] = useState('');
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState('');
  const [cancelando, setCancelando] = useState<TurnoAgenda | null>(null);

  const horas = alcance === 'Franja horaria';
  const activos = useMemo(
    () => turnosActivosEnRango(turnos, desde, hasta || desde, horas ? horaInicio : undefined, horas ? horaFin : undefined),
    [turnos, desde, hasta, horas, horaInicio, horaFin],
  );

  const sinTipo = tiposBloqueo.length === 0;
  const valido =
    !sinTipo &&
    tipoId !== '' &&
    desde !== '' &&
    motivo.trim() !== '' &&
    (!horas || (horaInicio !== '' && horaFin !== ''));

  const confirmar = () => {
    if (!valido || activos.length > 0 || guardando) {
      return;
    }
    setGuardando(true);
    bloquearDiaFranja({
      tipo_bloqueo_id: tipoId,
      fecha_inicio: desde,
      fecha_fin: hasta || desde,
      hora_inicio: horas ? horaInicio : null,
      hora_fin: horas ? horaFin : null,
      motivo: motivo.trim(),
    })
      .then(() => {
        toast('Bloqueo aplicado a la agenda.');
        cerrar();
        alBloquear();
      })
      .catch((e: unknown) => {
        setGuardando(false);
        setError(mensajeDeError(e));
      });
  };

  return (
    <Modal
      title="Bloquear día/franja"
      onClose={cerrar}
      width={560}
      footer={
        <>
          <Btn onClick={cerrar}>Cancelar</Btn>
          <Btn variant="primary" disabled={!valido || activos.length > 0 || guardando} onClick={confirmar}>
            {guardando ? 'Aplicando…' : 'Confirmar Bloqueo'}
          </Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {sinTipo ? (
          <Banner tone="amber">
            <div className="flex flex-col gap-2">
              <span>
                <strong>No hay tipos de bloqueo cargados</strong>. `bloqueo_agenda.tipo_bloqueo_id` es obligatorio en el
                nivel 3: creá primero el tipo en Configuración de Agenda → Tipos de bloqueo.
              </span>
              <Btn onClick={() => nav({ pantalla: 'configuracion' })}>Ir a Configuración</Btn>
            </div>
          </Banner>
        ) : (
          <>
            <Field label="Tipo de bloqueo" required hint="Catálogo del nivel 3 (`tipo_bloqueo`)">
              <select value={tipoId} onChange={(e) => setTipoId(e.target.value)} className={inputCls}>
                <option value="">Seleccione…</option>
                {tiposBloqueo.map((t) => (
                  <option key={t.id} value={t.id}>{t.nombre}</option>
                ))}
              </select>
            </Field>
            <Field label="Alcance" required>
              <Seg value={alcance} options={['Día completo', 'Franja horaria']} onChange={setAlcance} />
            </Field>
            <div className="grid grid-cols-2 gap-4">
              <Field label="Desde" required>
                <input type="date" value={desde} onChange={(e) => setDesde(e.target.value)} className={inputCls} />
              </Field>
              <Field label="Hasta" hint="Igual a «Desde» = un solo día">
                <input type="date" value={hasta} onChange={(e) => setHasta(e.target.value)} className={inputCls} />
              </Field>
            </div>
            {horas && (
              <div className="grid grid-cols-2 gap-4">
                <Field label="Hora inicio" required>
                  <input type="time" value={horaInicio} onChange={(e) => setHoraInicio(e.target.value)} className={inputCls} />
                </Field>
                <Field label="Hora fin" required>
                  <input type="time" value={horaFin} onChange={(e) => setHoraFin(e.target.value)} className={inputCls} />
                </Field>
              </div>
            )}
            <Field label="Motivo" required>
              <textarea
                value={motivo}
                onChange={(e) => setMotivo(e.target.value)}
                rows={2}
                className={`${inputCls} h-auto py-2`}
                placeholder="Motivo del bloqueo (UCE-REC-08 paso 5)"
              />
            </Field>
            <AvisoTurnosActivos turnos={activos} onCancelar={(t) => setCancelando(t)} nav={nav} />
            {activos.length > 0 && (
              <Banner tone="red">
                «Confirmar Bloqueo» queda deshabilitado hasta resolver los turnos activos (UCE-REC-08 exc. paso 6).
              </Banner>
            )}
            {error && <Banner tone="red">{error}</Banner>}
          </>
        )}
      </div>
      {cancelando && <DialogoCancelar turno={cancelando} cerrar={() => setCancelando(null)} alCancelar={() => undefined} />}
    </Modal>
  );
}

/* ─── Diálogo de desbloqueo (UCE-REC-27) ──────────────────── */

function DialogoDesbloquear({
  bloqueo,
  cerrar,
  alDesbloquear,
}: {
  bloqueo: BloqueoAgenda;
  cerrar: () => void;
  alDesbloquear: () => void;
}) {
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState('');

  const confirmar = () => {
    if (guardando) {
      return;
    }
    setGuardando(true);
    desbloquearBloqueo(bloqueo)
      .then(() => {
        toast('Bloqueo retirado de la agenda.');
        cerrar();
        alDesbloquear();
      })
      .catch((e: unknown) => {
        setGuardando(false);
        setError(mensajeDeError(e));
      });
  };

  return (
    <Modal
      title="Desbloquear día/franja"
      onClose={cerrar}
      footer={
        <>
          <Btn onClick={cerrar}>Cancelar</Btn>
          <Btn variant="primary" disabled={guardando} onClick={confirmar}>
            {guardando ? 'Desbloqueando…' : 'Confirmar desbloqueo'}
          </Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4 text-[12.5px]">
        <p className="m-0">
          Se retirará el bloqueo de <strong>{bloqueo.motivo}</strong> del {fechaAr(bloqueo.fecha_inicio)}
          {bloqueo.fecha_fin !== bloqueo.fecha_inicio ? ` al ${fechaAr(bloqueo.fecha_fin)}` : ''}
          {bloqueo.hora_inicio && bloqueo.hora_fin ? ` (${bloqueo.hora_inicio}–${bloqueo.hora_fin})` : ' (día completo)'}.
        </p>
        {error && <Banner tone="red">{error}</Banner>}
      </div>
    </Modal>
  );
}
