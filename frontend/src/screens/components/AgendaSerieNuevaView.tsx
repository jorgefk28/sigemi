import { useCallback, useEffect, useState } from 'react';
import { Banner, Btn, Field, inputCls, PageShell, Panel } from './ui';
import { toast, ToastHost } from '../sigemi/core';
import { navPorPagina, type AgendaNav } from './agendaNav';
import { GrillaSeleccion, useDisponibilidad, type EstadoDisponibilidad } from './AgendaGrilla';
import { listTiposAnalisis, type TipoAnalisis } from '../../api/catalogos';
import { listPacientes, type Paciente as ApiPaciente } from '../../api/pacientes';
import type { FranjaDisponibilidad } from '../../api/agenda';
import { getPlanSerie } from '../../api/agenda';
import { crearSerie } from '../../data/agenda';
import { HOY_ISO } from '../../data/agendaDemo';
import { mensajeDeError } from '../../data/pacientes';
import { loadToken } from '../../session/sessionStore';

/**
 * REC-U03 · Agendar serie de turnos (P3 con grupo repetible + grilla en modo
 * selección, A16).
 *
 * Respaldo: UCE-REC-24 pasos 1-8. La periodicidad del estudio la conoce el
 * backend (paso 4): la pantalla pide el plan (`GET /agenda/plan-serie`,
 * contrato propuesto), muestra la fecha sugerida de cada toma y el usuario
 * elige la franja de cada una con la fórmula compartida (A15). La serie es
 * transaccional: se registra completa o no se registra (exc paso 6).
 */

interface Toma {
  fecha: string;
  franja: FranjaDisponibilidad | null;
}

export function AgendaSerieNuevaView({ nav }: { nav: AgendaNav }) {
  const [dni, setDni] = useState('');
  const [paciente, setPaciente] = useState<ApiPaciente | null>(null);
  const [buscando, setBuscando] = useState(false);
  const [errorDni, setErrorDni] = useState('');
  const [noEncontrado, setNoEncontrado] = useState(false);

  const [tipos, setTipos] = useState<TipoAnalisis[] | null>(null);
  const [errorTipos, setErrorTipos] = useState(false);
  const [tipoId, setTipoId] = useState('');

  const [cantidad, setCantidad] = useState(2);
  const [errorCantidad, setErrorCantidad] = useState('');

  const [tomas, setTomas] = useState<Toma[] | null>(null);
  const [errorPlan, setErrorPlan] = useState(false);
  const [planCargando, setPlanCargando] = useState(false);

  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState('');

  const cargarTipos = useCallback(() => {
    setErrorTipos(false);
    listTiposAnalisis(loadToken())
      .then((pagina) => setTipos(pagina.items))
      .catch(() => setErrorTipos(true));
  }, []);

  useEffect(() => {
    cargarTipos();
  }, [cargarTipos]);

  const buscarPaciente = useCallback(() => {
    const limpio = dni.replace(/[.\s]/g, '');
    if (!/^\d{7,8}$/.test(limpio)) {
      setErrorDni('El DNI debe tener 7 u 8 dígitos numéricos.');
      return;
    }
    setErrorDni('');
    setNoEncontrado(false);
    setBuscando(true);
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

  /** REC-24 paso 4: the backend suggests each toma's date from the periodicity. */
  const pedirPlan = useCallback(() => {
    if (!tipoId || cantidad < 2) {
      setTomas(null);
      return;
    }
    setPlanCargando(true);
    setErrorPlan(false);
    getPlanSerie(loadToken(), { tipo_analisis_id: tipoId, cantidad, desde: HOY_ISO })
      .then((plan) => {
        setTomas(plan.tomas.map((t) => ({ fecha: t.fecha_sugerida, franja: null })));
        setPlanCargando(false);
      })
      .catch(() => {
        setPlanCargando(false);
        setErrorPlan(true);
      });
  }, [tipoId, cantidad]);

  useEffect(() => {
    pedirPlan();
  }, [pedirPlan]);

  const completa = paciente !== null && tipoId !== '' && tomas !== null && tomas.every((t) => t.fecha !== '' && t.franja !== null);

  const confirmar = () => {
    if (!completa || !paciente || !tomas || guardando) {
      return;
    }
    setGuardando(true);
    setError('');
    // REC-24 paso 6 + exc paso 6: one transaction, no partial serie.
    crearSerie({
      paciente_id: paciente.id,
      tipo_analisis_id: tipoId,
      tomas: tomas.map((t) => ({ fecha_hora: `${t.franja!.fecha}T${t.franja!.hora_inicio}` })),
    })
      .then(() => {
        toast('Serie de turnos registrada.');
        nav({ pantalla: 'gestion' });
      })
      .catch((e: unknown) => {
        setGuardando(false);
        setError(mensajeDeError(e));
      });
  };

  const validarCantidad = (valor: number) => {
    setCantidad(valor);
    if (!Number.isFinite(valor) || valor < 2) {
      setErrorCantidad('Una serie vincula al menos 2 tomas.');
    } else {
      setErrorCantidad('');
    }
  };

  return (
    <PageShell
      activePage="Agenda y Turnos"
      onNavigate={navPorPagina(nav)}
      section="Principal"
      title="Agendar Serie de Turnos"
      actions={<Btn onClick={() => nav({ pantalla: 'gestion' })}>✕ Volver a la agenda</Btn>}
    >
      <div className="mx-auto flex max-w-[860px] flex-col gap-4">
        {error && <Banner tone="red">{error}</Banner>}

        {/* Zona 1 · Paciente y estudio */}
        <Panel title="1 · Paciente y estudio">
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
                <span className="font-mono text-text-secondary">DNI {paciente.dni}</span>
                <Btn variant="ghost" className="ml-2" onClick={() => { setPaciente(null); setDni(''); }}>
                  Cambiar
                </Btn>
              </div>
            )}
            {noEncontrado && (
              <Banner tone="amber">
                <div className="flex flex-col gap-2">
                  <span>Paciente no encontrado.</span>
                  <Btn onClick={() => nav({ pantalla: 'paciente-alta', dni: dni.replace(/[.\s]/g, '') })}>
                    Registrar Paciente
                  </Btn>
                </div>
              </Banner>
            )}
            <div className="w-72">
              <Field label="Tipo de análisis" required hint="El estudio debe requerir múltiples tomas (precondición REC-24)">
                {errorTipos ? (
                  <Banner tone="red" action={<Btn onClick={cargarTipos}>Reintentar</Btn>}>
                    No se pudieron cargar los tipos de análisis.
                  </Banner>
                ) : tipos === null ? (
                  <span className="text-[12px] text-text-muted">Cargando catálogo…</span>
                ) : tipos.length === 0 ? (
                  <Banner tone="amber">
                    <div className="flex flex-col gap-2">
                      <span>No hay tipos de análisis cargados.</span>
                      <Btn onClick={() => nav({ pantalla: 'pagina', page: 'Catálogos Clínicos' })}>
                        Ir a Catálogos Clínicos
                      </Btn>
                    </div>
                  </Banner>
                ) : (
                  <select value={tipoId} onChange={(e) => setTipoId(e.target.value)} className={inputCls}>
                    <option value="">Seleccione…</option>
                    {tipos.map((t) => (
                      <option key={t.id} value={t.id}>{t.nombre}</option>
                    ))}
                  </select>
                )}
              </Field>
            </div>
          </div>
        </Panel>

        {/* Zona 2 · Cantidad de tomas */}
        <Panel title="2 · Serie">
          <div className="w-44">
            <Field label="Cantidad de tomas" required error={errorCantidad}>
              <input
                type="number"
                min={2}
                value={cantidad}
                onChange={(e) => validarCantidad(Number(e.target.value))}
                className={`${inputCls} ${errorCantidad ? '!border-[#ef4444]' : ''}`}
              />
            </Field>
          </div>
        </Panel>

        {/* Zona 3 · Selección por toma */}
        <Panel title="3 · Selección por toma" meta="La fecha sugerida la calcula el backend (REC-24 paso 4)">
          <div className="flex flex-col gap-3">
            {!tipoId && <span className="text-[12px] text-text-muted">Elegí el tipo de análisis para planificar las tomas.</span>}
            {tipoId && planCargando && <span className="text-[12px] text-text-muted">Calculando fechas sugeridas…</span>}
            {tipoId && errorPlan && (
              <Banner tone="red" action={<Btn onClick={pedirPlan}>Reintentar</Btn>}>
                No se pudo calcular el plan de la serie.
              </Banner>
            )}
            {tomas?.map((toma, i) => (
              <TomaRow
                key={i}
                n={i + 1}
                value={toma}
                onChange={(nueva) => setTomas((lista) => lista!.map((t, j) => (j === i ? nueva : t)))}
              />
            ))}
          </div>
        </Panel>

        <div className="flex items-center justify-end gap-2">
          <Btn onClick={() => nav({ pantalla: 'gestion' })}>Cancelar</Btn>
          <Btn variant="primary" disabled={!completa || guardando} onClick={confirmar}>
            {guardando ? 'Guardando…' : 'Confirmar Serie'}
          </Btn>
        </div>
      </div>
      <ToastHost />
    </PageShell>
  );
}

function TomaRow({ n, value, onChange }: { n: number; value: Toma; onChange: (toma: Toma) => void }) {
  const disponibilidad: EstadoDisponibilidad = useDisponibilidad(value.fecha);
  return (
    <div className="rounded border border-border-light bg-bg p-4">
      <div className="mb-3 flex items-end gap-3">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-accent font-mono text-[11px] font-bold text-white">
          {n}
        </span>
        <span className="text-[13px] font-bold text-text-primary">Toma {n}</span>
        <div className="w-44">
          <Field label="Fecha">
            <input
              type="date"
              value={value.fecha}
              onChange={(e) => onChange({ fecha: e.target.value, franja: null })}
              className={inputCls}
            />
          </Field>
        </div>
      </div>
      <GrillaSeleccion
        disponibilidad={disponibilidad}
        fecha={value.fecha}
        franjaSeleccionada={value.franja ? `${value.franja.fecha}T${value.franja.hora_inicio}` : undefined}
        onSeleccion={(franja) => onChange({ ...value, franja })}
      />
    </div>
  );
}
