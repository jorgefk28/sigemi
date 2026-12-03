import { useState } from 'react';
import { Banner, Btn, Empty, Field, inputCls, PageShell, Panel } from './ui';
import { Check, toast, ToastHost, useSesion } from '../sigemi/core';
import { navPorPagina, type AgendaNav } from './agendaNav';
import { EstadoTurnoPill, GrillaSeleccion, useDisponibilidad } from './AgendaGrilla';
import type { FranjaDisponibilidad, TurnoAgenda } from '../../api/agenda';
import { fechaAr, fechaDe, HOY_ISO, horaDe } from '../../data/agendaDemo';
import { obtenerTurno, reprogramar } from '../../data/agenda';
import { mensajeDeError } from '../../data/pacientes';
import { ApiError } from '../../api/http';

/**
 * REC-U04 · Reprogramar turno (P3 + grilla en modo selección, A16).
 *
 * Respaldo: UCE-REC-22 pasos 3-13. Sin motivo (A21). Con
 * `reprogramaciones == 2`, la confirmación final sólo la ejecuta un
 * Administrador (A18, supuesto aprobado por el owner 2026-12-03): un
 * bioquímico ve la advertencia y la acción final deshabilitada.
 */

export function AgendaReprogramarView({ turnoId, nav }: { turnoId: string; nav: AgendaNav }) {
  const [turno] = useState<TurnoAgenda | undefined>(() => obtenerTurno(turnoId));
  if (!turno) {
    return (
      <PageShell
        activePage="Agenda y Turnos"
        onNavigate={navPorPagina(nav)}
        section="Principal"
        title="Reprogramar Turno"
        actions={<Btn onClick={() => nav({ pantalla: 'gestion' })}>✕ Volver a la agenda</Btn>}
      >
        <Empty title="No se encontró el turno">
          <span className="text-[12px] text-text-secondary">
            Volvé a la agenda y seleccioná el turno que querés reprogramar.
          </span>
          <Btn variant="primary" className="mt-2" onClick={() => nav({ pantalla: 'gestion' })}>
            Volver a la agenda
          </Btn>
        </Empty>
        <ToastHost />
      </PageShell>
    );
  }
  return <ReprogramarTurno turno={turno} nav={nav} />;
}

function ReprogramarTurno({ turno, nav }: { turno: TurnoAgenda; nav: AgendaNav }) {
  const sesion = useSesion();
  const esAdmin = sesion.roles.includes('Administrador');
  const [fecha, setFecha] = useState(HOY_ISO);
  // A15: la capa profesional aplica cuando el turno tiene profesional asignado.
  const disponibilidad = useDisponibilidad(fecha, turno.profesional_id);
  const [franja, setFranja] = useState<FranjaDisponibilidad | null>(null);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState('');
  const [franjaOcupada, setFranjaOcupada] = useState(false);

  const limiteAlcanzado = turno.reprogramaciones >= 2;
  const [confirmadoAdmin, setConfirmadoAdmin] = useState(false);

  const puedeConfirmar =
    franja !== null && !(limiteAlcanzado && !esAdmin) && !(limiteAlcanzado && esAdmin && !confirmadoAdmin);

  const confirmar = () => {
    if (!puedeConfirmar || !franja || guardando) {
      return;
    }
    setGuardando(true);
    setError('');
    setFranjaOcupada(false);
    reprogramar(turno, `${franja.fecha}T${franja.hora_inicio}`)
      .then(() => {
        // REC-22 paso 13: «Turno reprogramado exitosamente» y vuelta a la grilla.
        toast('Turno reprogramado exitosamente.');
        nav({ pantalla: 'gestion' });
      })
      .catch((e: unknown) => {
        setGuardando(false);
        if (e instanceof ApiError && e.campo === 'fecha_hora') {
          // REC-22 exc paso 7: notify and ask for a new selection.
          setFranjaOcupada(true);
          setError(e.message);
          setFranja(null);
          disponibilidad.reintentar();
          return;
        }
        setError(mensajeDeError(e));
      });
  };

  return (
    <PageShell
      activePage="Agenda y Turnos"
      onNavigate={navPorPagina(nav)}
      section="Principal"
      title="Reprogramar Turno"
      actions={<Btn onClick={() => nav({ pantalla: 'gestion' })}>✕ Volver a la agenda</Btn>}
    >
      <div className="mx-auto flex max-w-[860px] flex-col gap-4">
        {franjaOcupada && (
          <Banner tone="red">
            {error || 'La franja elegida ya no está disponible.'} Elegí una nueva franja de la grilla actualizada.
          </Banner>
        )}
        {!franjaOcupada && error && <Banner tone="red">{error}</Banner>}

        {/* Turno en edición (REC-22 paso 4) */}
        <Panel title="Turno en edición">
          <div className="flex flex-col gap-3 text-[12.5px]">
            <div>
              <div className="text-[15px] font-bold text-text-primary">
                {turno.paciente_apellido}, {turno.paciente_nombre}
              </div>
              <div className="font-mono text-[11.5px] text-text-secondary">DNI {turno.paciente_dni}</div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-text-secondary">
                Fecha y hora actual:{' '}
                <strong className="font-mono text-text-primary">
                  {fechaAr(fechaDe(turno.fecha_hora))} · {horaDe(turno.fecha_hora)}
                </strong>
              </span>
              <EstadoTurnoPill estado={turno.estado} />
              <span className="text-text-secondary">
                Reprogramaciones: <strong className="font-mono text-text-primary">{turno.reprogramaciones}</strong>
              </span>
            </div>
          </div>
        </Panel>

        {limiteAlcanzado && (
          <Banner tone="amber">
            <div className="flex flex-col gap-2">
              <span>
                <strong>Límite de reprogramaciones alcanzado</strong> (UCE-REC-22 exc. paso 4): la tercera
                reprogramación exige la confirmación explícita de un Administrador (supuesto A18).
              </span>
              {esAdmin ? (
                <Check checked={confirmadoAdmin} onChange={setConfirmadoAdmin}>
                  Confirmo la reprogramación como Administrador
                </Check>
              ) : (
                <span>
                  Tu sesión ({sesion.roles.join(', ')}) no puede ejecutar esta acción: pedila a un Administrador.
                </span>
              )}
            </div>
          </Banner>
        )}

        {/* Nueva franja (REC-22 pasos 5-6) */}
        <Panel title="Nueva franja" meta="Disponibilidad calculada por el backend (A15)">
          <div className="flex flex-col gap-3">
            <div className="w-44">
              <Field label="Fecha" required>
                <input
                  type="date"
                  value={fecha}
                  onChange={(e) => {
                    setFecha(e.target.value);
                    setFranja(null);
                  }}
                  className={inputCls}
                />
              </Field>
            </div>
            <GrillaSeleccion
              disponibilidad={disponibilidad}
              fecha={fecha}
              franjaSeleccionada={franja ? `${franja.fecha}T${franja.hora_inicio}` : undefined}
              onSeleccion={setFranja}
            />
          </div>
        </Panel>

        <div className="flex items-center justify-end gap-2">
          <Btn onClick={() => nav({ pantalla: 'gestion' })}>Cancelar</Btn>
          <Btn
            variant="primary"
            disabled={!puedeConfirmar || guardando}
            title={limiteAlcanzado && !esAdmin ? 'Requiere sesión de Administrador (A18).' : ''}
            onClick={confirmar}
          >
            {guardando ? 'Guardando…' : 'Confirmar Reprogramación'}
          </Btn>
        </div>
      </div>
      <ToastHost />
    </PageShell>
  );
}
