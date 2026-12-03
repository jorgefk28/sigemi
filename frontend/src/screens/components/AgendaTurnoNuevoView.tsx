import { useCallback, useEffect, useMemo, useState } from 'react';
import { Banner, Btn, Field, inputCls, PageShell, Panel } from './ui';
import { toast, ToastHost } from '../sigemi/core';
import { navPorPagina, type AgendaNav } from './agendaNav';
import { GrillaSeleccion, useDisponibilidad } from './AgendaGrilla';
import { listTiposAnalisis, type TipoAnalisis } from '../../api/catalogos';
import { listPacientes, type Paciente as ApiPaciente } from '../../api/pacientes';
import type { FranjaDisponibilidad } from '../../api/agenda';
import { HOY_ISO } from '../../data/agendaDemo';
import { crearTurnoManual } from '../../data/agenda';
import { mensajeDeError } from '../../data/pacientes';
import { ApiError } from '../../api/http';
import { loadToken } from '../../session/sessionStore';

/**
 * REC-U02 · Agendar turno manual (P3 + grilla P7 en modo selección, A16).
 *
 * Respaldo: UCE-REC-20 pasos 2-12. La disponibilidad la calcula el backend
 * (nota compartida, A15); la pantalla sólo marca los bloques libres como
 * seleccionables. No se piden profesional, espacio ni indicación médica
 * (nivel 2 decisión 5 y A20).
 */

const MENSAJE_FRANJA_OCUPADA = 'El horario seleccionado ya no está disponible';

export function AgendaTurnoNuevoView({ nav }: { nav: AgendaNav }) {
  const [dni, setDni] = useState('');
  const [paciente, setPaciente] = useState<ApiPaciente | null>(null);
  const [buscando, setBuscando] = useState(false);
  const [errorDni, setErrorDni] = useState('');
  const [noEncontrado, setNoEncontrado] = useState(false);

  const [fecha, setFecha] = useState(HOY_ISO);
  const disponibilidad = useDisponibilidad(fecha);
  const [franja, setFranja] = useState<FranjaDisponibilidad | null>(null);

  const [tipos, setTipos] = useState<TipoAnalisis[] | null>(null);
  const [errorTipos, setErrorTipos] = useState(false);
  const [tipoId, setTipoId] = useState('');
  const [errorTipo, setErrorTipo] = useState('');

  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState('');
  const [franjaOcupada, setFranjaOcupada] = useState(false);

  const cargarTipos = useCallback(() => {
    setErrorTipos(false);
    listTiposAnalisis(loadToken())
      .then((pagina) => setTipos(pagina.items))
      .catch(() => setErrorTipos(true));
  }, []);

  useEffect(() => {
    cargarTipos();
  }, [cargarTipos]);

  const sinTipos = tipos !== null && tipos.length === 0;

  const buscarPaciente = useCallback(() => {
    const limpio = dni.replace(/[.\s]/g, '');
    if (!/^\d{7,8}$/.test(limpio)) {
      setErrorDni('El DNI debe tener 7 u 8 dígitos numéricos.');
      return;
    }
    setErrorDni('');
    setNoEncontrado(false);
    setBuscando(true);
    // REC-20 pasos 3-4: exact, normalised DNI resolution.
    listPacientes(loadToken(), { dni: limpio, limit: 1 })
      .then((pagina) => {
        setPaciente(pagina.items[0] ?? null);
        setNoEncontrado(pagina.items.length === 0);
      })
      .catch((e: unknown) => {
        setPaciente(null);
        setErrorDni(mensajeDeError(e));
      })
      .finally(() => setBuscando(false));
  }, [dni]);

  const puedeConfirmar = paciente !== null && franja !== null && tipoId !== '';

  const confirmar = useMemo(
    () => (): void => {
      if (!puedeConfirmar || !paciente || !franja || guardando) {
        return;
      }
      setGuardando(true);
      setError('');
      setFranjaOcupada(false);
      crearTurnoManual({
        paciente_id: paciente.id,
        fecha_hora: `${franja.fecha}T${franja.hora_inicio}`,
        tipo_analisis_id: tipoId,
      })
        .then(() => {
          // REC-20 paso 12: «Turno registrado exitosamente» y vuelta a la grilla.
          toast('Turno registrado exitosamente.');
          nav({ pantalla: 'gestion' });
        })
        .catch((e: unknown) => {
          setGuardando(false);
          if (e instanceof ApiError && e.campo === 'tipo_analisis_id') {
            setErrorTipo(e.message);
            return;
          }
          if (e instanceof ApiError && e.campo === 'fecha_hora') {
            setFranjaOcupada(true);
            setError(e.message);
            // REC-20 exc paso 6: the grid refreshes so a new slot can be picked.
            disponibilidad.reintentar();
            setFranja(null);
            return;
          }
          setError(mensajeDeError(e));
        });
    },
    [puedeConfirmar, paciente, franja, tipoId, guardando, nav, disponibilidad],
  );

  return (
    <PageShell
      activePage="Agenda y Turnos"
      onNavigate={navPorPagina(nav)}
      section="Principal"
      title="Agendar Turno"
      actions={<Btn onClick={() => nav({ pantalla: 'gestion' })}>✕ Volver a la agenda</Btn>}
    >
      <div className="mx-auto flex max-w-[860px] flex-col gap-4">
        {franjaOcupada && (
          <Banner tone="red">
            {error || MENSAJE_FRANJA_OCUPADA} Elegí una nueva franja de la grilla actualizada.
          </Banner>
        )}
        {!franjaOcupada && error && <Banner tone="red">{error}</Banner>}

        {/* Zona 1 · Paciente */}
        <Panel title="1 · Paciente" meta="Búsqueda por DNI, coincidencia exacta">
          <div className="flex flex-col gap-3">
            <form
              className="flex items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                buscarPaciente();
              }}
            >
              <div className="w-56">
                <Field label="DNI" required error={errorDni} hint="Sin puntos, 7 u 8 dígitos">
                  <input
                    value={dni}
                    onChange={(e) => {
                      setDni(e.target.value);
                      setNoEncontrado(false);
                    }}
                    placeholder="27384901"
                    className={`${inputCls} ${errorDni ? '!border-[#ef4444]' : ''}`}
                  />
                </Field>
              </div>
              <Btn type="submit" variant="primary" disabled={buscando}>
                {buscando ? 'Buscando…' : 'Buscar paciente'}
              </Btn>
            </form>
            {paciente && (
              <div className="rounded border border-border-light bg-bg px-4 py-3 text-[12.5px]">
                <span className="font-semibold text-text-primary">
                  {paciente.apellido}, {paciente.nombre}
                </span>{' '}
                <span className="font-mono text-text-secondary">DNI {paciente.dni}</span>{' '}
                <span className="text-text-muted">· {paciente.estado === 'activo' ? 'Activo' : 'Inactivo'}</span>
                <Btn variant="ghost" className="ml-2" onClick={() => { setPaciente(null); setDni(''); }}>
                  Cambiar
                </Btn>
              </div>
            )}
            {noEncontrado && (
              <Banner tone="amber">
                <div className="flex flex-col gap-2">
                  <span>Paciente no encontrado. Podés registrarlo y volver a esta pantalla.</span>
                  <Btn onClick={() => nav({ pantalla: 'paciente-alta', dni: dni.replace(/[.\s]/g, '') })}>
                    Registrar Paciente
                  </Btn>
                </div>
              </Banner>
            )}
          </div>
        </Panel>

        {/* Zona 2 · Disponibilidad */}
        <Panel title="2 · Disponibilidad" meta="Calculada por el backend (A15)">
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

        {/* Zona 3 · Datos del turno */}
        <Panel title="3 · Datos del turno" flush={false}>
          <div className="flex flex-col gap-3">
            <div className="w-72">
              <Field label="Tipo de análisis" required error={errorTipo}>
                {errorTipos ? (
                  <Banner tone="red" action={<Btn onClick={cargarTipos}>Reintentar</Btn>}>
                    No se pudieron cargar los tipos de análisis.
                  </Banner>
                ) : tipos === null ? (
                  <span className="text-[12px] text-text-muted">Cargando catálogo…</span>
                ) : sinTipos ? (
                  <Banner tone="amber">
                    <div className="flex flex-col gap-2">
                      <span>No hay tipos de análisis cargados.</span>
                      <Btn onClick={() => nav({ pantalla: 'pagina', page: 'Catálogos Clínicos' })}>
                        Ir a Catálogos Clínicos
                      </Btn>
                    </div>
                  </Banner>
                ) : (
                  <select
                    value={tipoId}
                    onChange={(e) => {
                      setTipoId(e.target.value);
                      setErrorTipo('');
                    }}
                    className={`${inputCls} ${errorTipo ? '!border-[#ef4444]' : ''}`}
                  >
                    <option value="">Seleccione…</option>
                    {tipos.map((t) => (
                      <option key={t.id} value={t.id}>{t.nombre}</option>
                    ))}
                  </select>
                )}
              </Field>
            </div>
            {franja && (
              <p className="m-0 text-[12.5px] text-text-secondary">
                Franja seleccionada: <span className="font-mono">{franja.hora_inicio}–{franja.hora_fin}</span>
              </p>
            )}
          </div>
        </Panel>

        <div className="flex items-center justify-end gap-2">
          <Btn onClick={() => nav({ pantalla: 'gestion' })}>Cancelar</Btn>
          <Btn variant="primary" disabled={!puedeConfirmar || guardando} onClick={confirmar}>
            {guardando ? 'Guardando…' : 'Confirmar Turno'}
          </Btn>
        </div>
      </div>
      <ToastHost />
    </PageShell>
  );
}
