import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Banner, Btn, Empty, Field, inputCls, Modal, PageShell, Panel, Pill, SegTabs, Table, td, tdMono, tr } from './ui';
import { CheckGrid } from './formKit';
import { toast, ToastHost, useSesion } from '../sigemi/core';
import { navPorPagina, type AgendaNav } from './agendaNav';
import type {
  BloqueoAgenda,
  DisponibilidadProfesional,
  EspacioAtencion,
  GrupoEspacio,
  PeriodoInhabilitado,
  TipoBloqueo,
  TurnoAgenda,
} from '../../api/agenda';
import type { ConfiguracionAgendaUpdate } from '../../api/agenda';
import {
  ausenciasStore,
  bloqueosStore,
  configStore,
  DIAS_HABILES,
  disponibilidadesStore,
  espaciosStore,
  etiquetaDia,
  fechaAr,
  gruposStore,
  periodosStore,
  profesionalesStore,
  tiposBloqueoStore,
  turnosStore,
} from '../../data/agendaDemo';
import {
  bajaAusencia,
  bajaBloqueoEspacio,
  bajaDisponibilidad,
  bajaEspacio,
  bajaGrupo,
  bajaTipoBloqueo,
  guardarAusencia,
  guardarBloqueoEspacio,
  guardarConfiguracion,
  guardarDisponibilidad,
  guardarEspacio,
  guardarGrupo,
  guardarPeriodo,
  guardarTipoBloqueo,
  hidratarAgendaProfesional,
  hidratarBloqueos,
  hidratarConfiguracion,
  hidratarEspacios,
  hidratarGrupos,
  hidratarPeriodos,
  hidratarProfesionales,
  hidratarTiposBloqueo,
  seSolapan,
  turnosActivosEnRango,
} from '../../data/agenda';
import { mensajeDeError } from '../../data/pacientes';
import { ApiError } from '../../api/http';

/**
 * REC-U10 · Configuración de Agenda (P3 núcleo + pestañas que componen P1+P3
 * y una P6, decisión A14).
 *
 * Respaldo: UCE-REC-07 pasos 1-9 y UCE-REC-30 pasos 1-9. Sólo Administrador
 * (precondiciones de ambas UCE). Dueño de escritura por entidad (A13):
 * `configuracion_agenda`, `periodo_inhabilitado`, `bloqueo_agenda` por
 * espacio/grupo, `espacio_atencion`, `grupo_espacio`, `tipo_bloqueo`,
 * `disponibilidad_profesional` y `ausencia_profesional` viven acá; el bloqueo
 * de día/franja sin espacio vive en REC-U01.
 *
 * A19: registrar una ausencia recalcula la disponibilidad (postcondición
 * REC-30) pero la pantalla no ofrece reagendación — `reprogramacion_aplicada`
 * no tiene escritor (hueco G12 residuo, reportado).
 */

const TABS = ['General', 'Espacios', 'Tipos de bloqueo', 'Periodos inhabilitados', 'Bloqueos', 'Profesionales'] as const;
type Tab = (typeof TABS)[number];

const ETIQUETA_DIA: Record<string, string> = Object.fromEntries(DIAS_HABILES.map((d) => [d.codigo, d.etiqueta]));
const etiquetaRecurrencia: Record<string, string> = { ninguna: 'Ninguna', semanal: 'Semanal', anual: 'Anual' };
const etiquetaTipoEspacio: Record<string, string> = { consultorio: 'Consultorio', box_toma_muestra: 'Box de toma de muestras' };

export function AgendaConfiguracionView({ nav }: { nav: AgendaNav }) {
  const sesion = useSesion();
  const esAdmin = sesion.roles.includes('Administrador');
  const [tab, setTab] = useState<Tab>('General');

  return (
    <PageShell
      activePage="Agenda y Turnos"
      onNavigate={navPorPagina(nav)}
      section="Principal"
      title="Configuración de Agenda"
      actions={<Btn onClick={() => nav({ pantalla: 'gestion' })}>✕ Volver a la agenda</Btn>}
    >
      {!esAdmin ? (
        <Empty title="No tiene permisos para acceder a esta sección">
          <span className="text-[12px] text-text-secondary">
            La configuración de la agenda es exclusiva del Administrador (UCE-REC-07 y REC-30).
          </span>
          <Btn variant="primary" className="mt-2" onClick={() => nav({ pantalla: 'gestion' })}>
            Volver a la agenda
          </Btn>
        </Empty>
      ) : (
        <div className="mx-auto flex max-w-[1100px] flex-col gap-4">
          <SegTabs value={tab} options={[...TABS]} onChange={setTab} />
          {tab === 'General' && <TabGeneral />}
          {tab === 'Espacios' && <TabEspacios />}
          {tab === 'Tipos de bloqueo' && <TabTiposBloqueo />}
          {tab === 'Periodos inhabilitados' && <TabPeriodos />}
          {tab === 'Bloqueos' && <TabBloqueos />}
          {tab === 'Profesionales' && <TabProfesionales />}
        </div>
      )}
      <ToastHost />
    </PageShell>
  );
}

/* ─── Modal genérico por specs de campo ───────────────────── */

type CampoTipo = 'texto' | 'numero' | 'fecha' | 'hora' | 'textarea' | 'select';

interface CampoSpec {
  key: string;
  label: string;
  tipo: CampoTipo;
  requerido?: boolean;
  opciones?: { value: string; label: string }[];
  hint?: string;
}

function FormModal({
  title,
  campos,
  inicial,
  extra,
  onGuardar,
  onCerrar,
  textoGuardar = 'Guardar',
}: {
  title: string;
  campos: CampoSpec[];
  inicial: Record<string, string>;
  /** Live banners (solapamiento, turnos activos) fed with the current values. */
  extra?: (valores: Record<string, string>) => ReactNode;
  onGuardar: (valores: Record<string, string>) => void;
  onCerrar: () => void;
  textoGuardar?: string;
}) {
  const [valores, setValores] = useState(inicial);
  const [errores, setErrores] = useState<Record<string, string>>({});
  const set = (key: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setValores((v) => ({ ...v, [key]: e.target.value }));

  const guardar = () => {
    const erroresNuevos: Record<string, string> = {};
    for (const campo of campos) {
      if (campo.requerido && valores[campo.key].trim() === '') {
        erroresNuevos[campo.key] = 'Campo obligatorio.';
      }
    }
    setErrores(erroresNuevos);
    if (Object.keys(erroresNuevos).length === 0) {
      onGuardar(valores);
    }
  };

  return (
    <Modal
      title={title}
      onClose={onCerrar}
      footer={
        <>
          <Btn onClick={onCerrar}>Cancelar</Btn>
          <Btn variant="primary" onClick={guardar}>{textoGuardar}</Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {extra?.(valores)}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {campos.map((campo) => (
            <div key={campo.key} className={campo.tipo === 'textarea' ? 'md:col-span-2' : ''}>
              <Field label={campo.label} required={campo.requerido} error={errores[campo.key]} hint={campo.hint}>
                {campo.tipo === 'select' ? (
                  <select value={valores[campo.key]} onChange={set(campo.key)} className={inputCls}>
                    <option value="">Seleccione…</option>
                    {campo.opciones?.map((o) => (
                      <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                  </select>
                ) : campo.tipo === 'textarea' ? (
                  <textarea value={valores[campo.key]} onChange={set(campo.key)} rows={2} className={`${inputCls} h-auto py-2`} />
                ) : (
                  <input
                    type={campo.tipo === 'numero' ? 'number' : campo.tipo === 'fecha' ? 'date' : campo.tipo === 'hora' ? 'time' : 'text'}
                    value={valores[campo.key]}
                    onChange={set(campo.key)}
                    className={`${inputCls} ${errores[campo.key] ? '!border-[#ef4444]' : ''}`}
                  />
                )}
              </Field>
            </div>
          ))}
        </div>
      </div>
    </Modal>
  );
}

/* ─── Pestaña General (UCE-REC-07 pasos 2-9) ──────────────── */

function TabGeneral() {
  const config = configStore.use();
  const [dias, setDias] = useState<string[]>(() => config.dias_habiles.map((c) => ETIQUETA_DIA[c]).filter(Boolean));
  const [horas, setHoras] = useState({
    horario_inicio_manana: config.horario_inicio_manana,
    horario_fin_manana: config.horario_fin_manana,
    horario_inicio_tarde: config.horario_inicio_tarde ?? '',
    horario_fin_tarde: config.horario_fin_tarde ?? '',
  });
  const [numeros, setNumeros] = useState({
    duracion_turno: String(config.duracion_turno),
    intervalo_entre_turnos: String(config.intervalo_entre_turnos),
    max_turnos_por_franja: String(config.max_turnos_por_franja),
  });
  const [errores, setErrores] = useState<Record<string, string>>({});
  const [guardando, setGuardando] = useState(false);

  useEffect(() => {
    hidratarConfiguracion().catch(() => undefined);
  }, []);

  const validar = (): ConfiguracionAgendaUpdate | null => {
    const e: Record<string, string> = {};
    const diasCodigos = dias
      .map((etiqueta) => DIAS_HABILES.find((d) => d.etiqueta === etiqueta)?.codigo)
      .filter((c): c is string => Boolean(c));
    if (diasCodigos.length === 0) {
      e.dias_habiles = 'Elegí al menos un día hábil.';
    }
    if (!horas.horario_inicio_manana || !horas.horario_fin_manana) {
      e.horario_inicio_manana = 'El horario de la mañana es obligatorio.';
    } else if (horas.horario_inicio_manana >= horas.horario_fin_manana) {
      e.horario_fin_manana = 'El inicio de la mañana no puede ser posterior o igual al fin.';
    }
    if (horas.horario_inicio_tarde && horas.horario_fin_tarde && horas.horario_inicio_tarde >= horas.horario_fin_tarde) {
      e.horario_fin_tarde = 'El inicio de la tarde no puede ser posterior o igual al fin.';
    }
    if (horas.horario_inicio_tarde && !horas.horario_fin_tarde) {
      e.horario_fin_tarde = 'Completá el fin de la tarde.';
    }
    for (const [clave, valor] of Object.entries(numeros)) {
      const n = Number(valor);
      if (!Number.isFinite(n) || n <= 0) {
        e[clave] = 'Debe ser un número positivo.';
      }
    }
    setErrores(e);
    if (Object.keys(e).length > 0) {
      return null;
    }
    return {
      dias_habiles: diasCodigos,
      horario_inicio_manana: horas.horario_inicio_manana,
      horario_fin_manana: horas.horario_fin_manana,
      horario_inicio_tarde: horas.horario_inicio_tarde || null,
      horario_fin_tarde: horas.horario_fin_tarde || null,
      duracion_turno: Number(numeros.duracion_turno),
      intervalo_entre_turnos: Number(numeros.intervalo_entre_turnos),
      max_turnos_por_franja: Number(numeros.max_turnos_por_franja),
    };
  };

  const guardar = () => {
    const datos = validar();
    if (!datos || guardando) {
      return;
    }
    setGuardando(true);
    guardarConfiguracion(datos)
      .then(() => {
        // UCE-REC-07 paso 9, textual.
        toast('Configuración guardada exitosamente.');
      })
      .catch((error: unknown) => {
        // REC-07 exc paso 7: a rejected field leaves the form unsaved, message on the field.
        const campo = error instanceof ApiError ? error.campo : undefined;
        if (campo) {
          const mensaje = error instanceof ApiError ? error.message : '';
          setErrores((prev) => ({ ...prev, [campo]: mensaje }));
          return;
        }
        toast(mensajeDeError(error), 'red');
      })
      .finally(() => setGuardando(false));
  };

  const hora = (clave: keyof typeof horas) => (
    <input
      type="time"
      value={horas[clave]}
      onChange={(e) => setHoras((h) => ({ ...h, [clave]: e.target.value }))}
      className={`${inputCls} ${errores[clave] ? '!border-[#ef4444]' : ''}`}
    />
  );

  return (
    <Panel title="Parámetros generales de la agenda" meta="Singleton `configuracion_agenda` (nivel 3)">
      <div className="flex flex-col gap-4">
        <Field label="Días hábiles" required error={errores.dias_habiles}>
          <CheckGrid items={DIAS_HABILES.map((d) => d.etiqueta)} value={dias} onChange={setDias} cols={4} />
        </Field>
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Field label="Mañana, inicio" required error={errores.horario_inicio_manana}>
            {hora('horario_inicio_manana')}
          </Field>
          <Field label="Mañana, fin" required error={errores.horario_fin_manana}>
            {hora('horario_fin_manana')}
          </Field>
          <Field label="Tarde, inicio" error={errores.horario_inicio_tarde} hint="Opcional">
            {hora('horario_inicio_tarde')}
          </Field>
          <Field label="Tarde, fin" error={errores.horario_fin_tarde} hint="Opcional">
            {hora('horario_fin_tarde')}
          </Field>
        </div>
        <div className="grid grid-cols-3 gap-4">
          <Field label="Duración del turno (min)" required error={errores.duracion_turno}>
            <input
              type="number"
              min={1}
              value={numeros.duracion_turno}
              onChange={(e) => setNumeros((n) => ({ ...n, duracion_turno: e.target.value }))}
              className={`${inputCls} ${errores.duracion_turno ? '!border-[#ef4444]' : ''}`}
            />
          </Field>
          <Field label="Intervalo entre turnos (min)" required error={errores.intervalo_entre_turnos}>
            <input
              type="number"
              min={0}
              value={numeros.intervalo_entre_turnos}
              onChange={(e) => setNumeros((n) => ({ ...n, intervalo_entre_turnos: e.target.value }))}
              className={`${inputCls} ${errores.intervalo_entre_turnos ? '!border-[#ef4444]' : ''}`}
            />
          </Field>
          <Field label="Máximo de turnos por franja" required error={errores.max_turnos_por_franja}>
            <input
              type="number"
              min={1}
              value={numeros.max_turnos_por_franja}
              onChange={(e) => setNumeros((n) => ({ ...n, max_turnos_por_franja: e.target.value }))}
              className={`${inputCls} ${errores.max_turnos_por_franja ? '!border-[#ef4444]' : ''}`}
            />
          </Field>
        </div>
        <div className="flex justify-end">
          <Btn variant="primary" disabled={guardando} onClick={guardar}>
            {guardando ? 'Guardando…' : 'Guardar Configuración'}
          </Btn>
        </div>
      </div>
    </Panel>
  );
}

/* ─── Pestaña Espacios (UCE-REC-30 paso 4) ─────────────────── */

function TabEspacios() {
  const espacios = espaciosStore.use();
  const grupos = gruposStore.use();
  const [modal, setModal] = useState<null | { kind: 'espacio'; fila: EspacioAtencion | null } | { kind: 'grupo'; fila: GrupoEspacio | null }>(null);

  useEffect(() => {
    hidratarEspacios().catch(() => undefined);
    hidratarGrupos().catch(() => undefined);
  }, []);

  const opcionesGrupos = grupos.map((g) => ({ value: g.id, label: g.nombre }));

  return (
    <div className="flex flex-col gap-4">
      <Panel
        title="Espacios de atención"
        meta="`espacio_atencion` (nivel 3)"
        flush
        footer={
          <div className="flex justify-end">
            <Btn variant="primary" onClick={() => setModal({ kind: 'espacio', fila: null })}>+ Nuevo Espacio</Btn>
          </div>
        }
      >
        {espacios.length === 0 ? (
          <Empty title="No hay espacios de atención cargados" />
        ) : (
          <Table head={['Nombre', 'Tipo', 'Capacidad', 'Grupo', 'Estado', '']}>
            {espacios.map((e) => (
              <tr key={e.id} className={tr}>
                <td className={`${td} font-semibold`}>{e.nombre}</td>
                <td className={td}>{etiquetaTipoEspacio[e.tipo_espacio] ?? e.tipo_espacio}</td>
                <td className={tdMono}>{e.capacidad_paralela}</td>
                <td className={td}>{e.grupo_espacio_nombre ?? '—'}</td>
                <td className={td}>
                  <Pill tone={e.estado === 'activo' ? 'green' : 'dark'}>{e.estado === 'activo' ? 'Activo' : 'Inactivo'}</Pill>
                </td>
                <td className={`${td} text-right whitespace-nowrap`}>
                  <Btn variant="ghost" onClick={() => setModal({ kind: 'espacio', fila: e })}>Editar</Btn>
                  {e.estado === 'activo' && (
                    <Btn
                      variant="danger"
                      onClick={() =>
                        bajaEspacio(e)
                          .then(() => toast('Espacio dado de baja.'))
                          .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                      }
                    >
                      Dar de baja
                    </Btn>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>

      <Panel
        title="Grupos de espacios"
        meta="`grupo_espacio` (nivel 3)"
        flush
        footer={
          <div className="flex justify-end">
            <Btn onClick={() => setModal({ kind: 'grupo', fila: null })}>+ Nuevo Grupo</Btn>
          </div>
        }
      >
        {grupos.length === 0 ? (
          <Empty title="No hay grupos cargados" />
        ) : (
          <Table head={['Nombre', 'Descripción', 'Estado', '']}>
            {grupos.map((g) => (
              <tr key={g.id} className={tr}>
                <td className={`${td} font-semibold`}>{g.nombre}</td>
                <td className={`${td} text-text-secondary`}>{g.descripcion ?? '—'}</td>
                <td className={td}>
                  <Pill tone={g.estado === 'activo' ? 'green' : 'dark'}>{g.estado === 'activo' ? 'Activo' : 'Inactivo'}</Pill>
                </td>
                <td className={`${td} text-right whitespace-nowrap`}>
                  <Btn variant="ghost" onClick={() => setModal({ kind: 'grupo', fila: g })}>Editar</Btn>
                  {g.estado === 'activo' && (
                    <Btn
                      variant="danger"
                      onClick={() =>
                        bajaGrupo(g)
                          .then(() => toast('Grupo dado de baja.'))
                          .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                      }
                    >
                      Dar de baja
                    </Btn>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>

      {modal?.kind === 'espacio' && (
        <FormModal
          title={modal.fila ? 'Editar espacio' : 'Nuevo espacio de atención'}
          inicial={{
            nombre: modal.fila?.nombre ?? '',
            tipo_espacio: modal.fila?.tipo_espacio ?? 'consultorio',
            capacidad_paralela: String(modal.fila?.capacidad_paralela ?? 1),
            grupo_espacio_id: modal.fila?.grupo_espacio_id ?? '',
            descripcion: modal.fila?.descripcion ?? '',
          }}
          campos={[
            { key: 'nombre', label: 'Nombre', tipo: 'texto', requerido: true },
            { key: 'tipo_espacio', label: 'Tipo de espacio', tipo: 'select', requerido: true, opciones: [
              { value: 'consultorio', label: 'Consultorio' },
              { value: 'box_toma_muestra', label: 'Box de toma de muestras' },
            ] },
            { key: 'capacidad_paralela', label: 'Capacidad paralela', tipo: 'numero', requerido: true },
            { key: 'grupo_espacio_id', label: 'Grupo', tipo: 'select', opciones: opcionesGrupos, hint: 'Opcional' },
            { key: 'descripcion', label: 'Descripción', tipo: 'textarea', hint: 'Opcional' },
          ]}
          onGuardar={(v) =>
            guardarEspacio(modal.fila, {
              nombre: v.nombre.trim(),
              tipo_espacio: v.tipo_espacio,
              capacidad_paralela: Math.max(1, Number(v.capacidad_paralela) || 1),
              grupo_espacio_id: v.grupo_espacio_id || null,
              descripcion: v.descripcion.trim() || null,
            })
              .then(() => {
                toast('Espacio guardado.');
                setModal(null);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => setModal(null)}
        />
      )}
      {modal?.kind === 'grupo' && (
        <FormModal
          title={modal.fila ? 'Editar grupo' : 'Nuevo grupo de espacios'}
          inicial={{ nombre: modal.fila?.nombre ?? '', descripcion: modal.fila?.descripcion ?? '' }}
          campos={[
            { key: 'nombre', label: 'Nombre', tipo: 'texto', requerido: true },
            { key: 'descripcion', label: 'Descripción', tipo: 'textarea', hint: 'Opcional' },
          ]}
          onGuardar={(v) =>
            guardarGrupo(modal.fila, { nombre: v.nombre.trim(), descripcion: v.descripcion.trim() || null })
              .then(() => {
                toast('Grupo guardado.');
                setModal(null);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => setModal(null)}
        />
      )}
    </div>
  );
}

/* ─── Pestaña Tipos de bloqueo (UCE-REC-30 paso 5, P6) ────── */

function TabTiposBloqueo() {
  const tipos = tiposBloqueoStore.use();
  const [modal, setModal] = useState<TipoBloqueo | null>(null);
  const [nuevo, setNuevo] = useState(false);

  useEffect(() => {
    hidratarTiposBloqueo().catch(() => undefined);
  }, []);

  return (
    <Panel
      title="Tipos de bloqueo"
      meta="Catálogo `tipo_bloqueo` · nombre único (nivel 3)"
      flush
      footer={
        <div className="flex justify-end">
          <Btn variant="primary" onClick={() => setNuevo(true)}>+ Nuevo Tipo</Btn>
        </div>
      }
    >
      {tipos.length === 0 ? (
        <Empty title="No hay tipos de bloqueo cargados" />
      ) : (
        <Table head={['Nombre', 'Descripción', 'Estado', '']}>
          {tipos.map((t) => (
            <tr key={t.id} className={tr}>
              <td className={`${td} font-semibold`}>{t.nombre}</td>
              <td className={`${td} text-text-secondary`}>{t.descripcion ?? '—'}</td>
              <td className={td}>
                <Pill tone={t.estado === 'activo' ? 'green' : 'dark'}>{t.estado === 'activo' ? 'Activo' : 'Inactivo'}</Pill>
              </td>
              <td className={`${td} text-right whitespace-nowrap`}>
                <Btn variant="ghost" onClick={() => setModal(t)}>Editar</Btn>
                {t.estado === 'activo' && (
                  <Btn
                    variant="danger"
                    onClick={() =>
                      bajaTipoBloqueo(t)
                        .then(() => toast('Tipo dado de baja.'))
                        .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                    }
                  >
                    Dar de baja
                  </Btn>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {(nuevo || modal) && (
        <FormModal
          title={modal ? `Editar «${modal.nombre}»` : 'Nuevo tipo de bloqueo'}
          inicial={{ nombre: modal?.nombre ?? '', descripcion: modal?.descripcion ?? '' }}
          campos={[
            { key: 'nombre', label: 'Nombre', tipo: 'texto', requerido: true, hint: 'Único en el catálogo' },
            { key: 'descripcion', label: 'Descripción', tipo: 'textarea', hint: 'Opcional' },
          ]}
          onGuardar={(v) =>
            guardarTipoBloqueo(modal, { nombre: v.nombre.trim(), descripcion: v.descripcion.trim() || null })
              .then(() => {
                toast('Tipo de bloqueo guardado.');
                setModal(null);
                setNuevo(false);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => {
            setModal(null);
            setNuevo(false);
          }}
        />
      )}
    </Panel>
  );
}

/* ─── Pestaña Periodos inhabilitados (UCE-REC-30 paso 6) ──── */

function TabPeriodos() {
  const periodos = periodosStore.use();
  const tipos = tiposBloqueoStore.use();
  const [modal, setModal] = useState<PeriodoInhabilitado | null>(null);
  const [nuevo, setNuevo] = useState(false);

  useEffect(() => {
    hidratarPeriodos().catch(() => undefined);
    hidratarTiposBloqueo().catch(() => undefined);
  }, []);

  const opcionesTipos = tipos.map((t) => ({ value: t.id, label: t.nombre }));
  const sinTipos = tipos.length === 0;

  return (
    <Panel
      title="Periodos inhabilitados"
      meta="`periodo_inhabilitado` · alta y edición (sin baja)"
      flush
      footer={
        <div className="flex justify-end">
          <Btn variant="primary" disabled={sinTipos} onClick={() => setNuevo(true)}>+ Nuevo Periodo</Btn>
        </div>
      }
    >
      {sinTipos && (
        <Banner tone="amber">
          No hay tipos de bloqueo cargados: creá primero uno en la pestaña «Tipos de bloqueo» (el nivel 3 exige
          `tipo_bloqueo_id`).
        </Banner>
      )}
      {periodos.length === 0 ? (
        <Empty title="No hay periodos inhabilitados cargados" />
      ) : (
        <Table head={['Tipo', 'Desde', 'Hasta', 'Horas', 'Motivo', 'Recurrencia', 'Estado', '']}>
          {periodos.map((p) => (
            <tr key={p.id} className={tr}>
              <td className={td}>{p.tipo_bloqueo_nombre ?? '—'}</td>
              <td className={tdMono}>{fechaAr(p.fecha_inicio)}</td>
              <td className={tdMono}>{fechaAr(p.fecha_fin)}</td>
              <td className={tdMono}>{p.hora_inicio && p.hora_fin ? `${p.hora_inicio}–${p.hora_fin}` : 'Día completo'}</td>
              <td className={`${td} text-text-secondary`}>{p.motivo}</td>
              <td className={td}>{etiquetaRecurrencia[p.recurrencia] ?? p.recurrencia}</td>
              <td className={td}>
                <Pill tone={p.estado === 'activo' ? 'green' : 'dark'}>{p.estado === 'activo' ? 'Activo' : 'Inactivo'}</Pill>
              </td>
              <td className={`${td} text-right whitespace-nowrap`}>
                <Btn variant="ghost" onClick={() => setModal(p)}>Editar</Btn>
              </td>
            </tr>
          ))}
        </Table>
      )}
      {(nuevo || modal) && (
        <FormModal
          title={modal ? 'Editar periodo' : 'Nuevo periodo inhabilitado'}
          inicial={{
            tipo_bloqueo_id: modal?.tipo_bloqueo_id ?? '',
            fecha_inicio: modal?.fecha_inicio ?? '',
            fecha_fin: modal?.fecha_fin ?? '',
            hora_inicio: modal?.hora_inicio ?? '',
            hora_fin: modal?.hora_fin ?? '',
            motivo: modal?.motivo ?? '',
            recurrencia: modal?.recurrencia ?? 'ninguna',
          }}
          campos={[
            { key: 'tipo_bloqueo_id', label: 'Tipo de bloqueo', tipo: 'select', requerido: true, opciones: opcionesTipos },
            { key: 'fecha_inicio', label: 'Desde', tipo: 'fecha', requerido: true },
            { key: 'fecha_fin', label: 'Hasta', tipo: 'fecha', requerido: true },
            { key: 'hora_inicio', label: 'Hora inicio', tipo: 'hora', hint: 'Opcional: vacío = día completo' },
            { key: 'hora_fin', label: 'Hora fin', tipo: 'hora', hint: 'Opcional' },
            { key: 'motivo', label: 'Motivo', tipo: 'textarea', requerido: true },
            { key: 'recurrencia', label: 'Recurrencia', tipo: 'select', requerido: true, opciones: [
              { value: 'ninguna', label: 'Ninguna' },
              { value: 'semanal', label: 'Semanal' },
              { value: 'anual', label: 'Anual' },
            ] },
          ]}
          extra={(v) => {
            if (!v.fecha_inicio) {
              return null;
            }
            const nuevo = {
              fecha_inicio: v.fecha_inicio,
              fecha_fin: v.fecha_fin || v.fecha_inicio,
              hora_inicio: v.hora_inicio || null,
              hora_fin: v.hora_fin || null,
            };
            const solapados = periodos.filter(
              (p) => p.id !== modal?.id && p.estado === 'activo' && seSolapan(nuevo, p),
            );
            if (solapados.length === 0) {
              return null;
            }
            return (
              <Banner tone="amber">
                Se solapa con {solapados.length} periodo{solapados.length > 1 ? 's' : ''} existente
                {solapados.length > 1 ? 's' : ''}: podés mantener ambos o ajustar el rango (UCE-REC-30 exc. paso 6).
              </Banner>
            );
          }}
          onGuardar={(v) =>
            guardarPeriodo(modal, {
              tipo_bloqueo_id: v.tipo_bloqueo_id,
              fecha_inicio: v.fecha_inicio,
              fecha_fin: v.fecha_fin,
              hora_inicio: v.hora_inicio || null,
              hora_fin: v.hora_fin || null,
              motivo: v.motivo.trim(),
              recurrencia: v.recurrencia as 'ninguna' | 'semanal' | 'anual',
            })
              .then(() => {
                toast('Periodo guardado.');
                setModal(null);
                setNuevo(false);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => {
            setModal(null);
            setNuevo(false);
          }}
        />
      )}
    </Panel>
  );
}

/* ─── Pestaña Bloqueos por espacio o grupo (UCE-REC-30 paso 7) ── */

function TabBloqueos() {
  const bloqueos = bloqueosStore.use();
  const tipos = tiposBloqueoStore.use();
  const espacios = espaciosStore.use();
  const grupos = gruposStore.use();
  const [modal, setModal] = useState<BloqueoAgenda | null>(null);
  const [nuevo, setNuevo] = useState(false);

  useEffect(() => {
    hidratarBloqueos().catch(() => undefined);
    hidratarTiposBloqueo().catch(() => undefined);
    hidratarEspacios().catch(() => undefined);
    hidratarGrupos().catch(() => undefined);
  }, []);

  const destino = (b: BloqueoAgenda): string =>
    b.espacio_id ? espacios.find((e) => e.id === b.espacio_id)?.nombre ?? '—'
    : b.grupo_espacio_id ? grupos.find((g) => g.id === b.grupo_espacio_id)?.nombre ?? '—'
    : 'Día/franja (REC-U01)';

  const sinTipos = tipos.length === 0;

  return (
    <Panel
      title="Bloqueos por espacio o grupo"
      meta="`bloqueo_agenda` con `espacio_id` / `grupo_espacio_id` (A13)"
      flush
      footer={
        <div className="flex justify-end">
          <Btn variant="primary" disabled={sinTipos} onClick={() => setNuevo(true)}>+ Nuevo Bloqueo</Btn>
        </div>
      }
    >
      {sinTipos && (
        <Banner tone="amber">
          No hay tipos de bloqueo cargados: creá primero uno en la pestaña «Tipos de bloqueo».
        </Banner>
      )}
      {bloqueos.length === 0 ? (
        <Empty title="No hay bloqueos por espacio o grupo cargados" />
      ) : (
        <Table head={['Tipo', 'Espacio/Grupo', 'Desde', 'Hasta', 'Horas', 'Motivo', 'Estado', '']}>
          {bloqueos.map((b) => (
            <tr key={b.id} className={tr}>
              <td className={td}>{b.tipo_bloqueo_nombre ?? '—'}</td>
              <td className={`${td} font-semibold`}>{destino(b)}</td>
              <td className={tdMono}>{fechaAr(b.fecha_inicio)}</td>
              <td className={tdMono}>{fechaAr(b.fecha_fin)}</td>
              <td className={tdMono}>{b.hora_inicio && b.hora_fin ? `${b.hora_inicio}–${b.hora_fin}` : 'Día completo'}</td>
              <td className={`${td} text-text-secondary`}>{b.motivo}</td>
              <td className={td}>
                <Pill tone={b.estado === 'activo' ? 'amber' : 'dark'}>{b.estado === 'activo' ? 'Activo' : 'Inactivo'}</Pill>
              </td>
              <td className={`${td} text-right whitespace-nowrap`}>
                <Btn variant="ghost" onClick={() => setModal(b)}>Editar</Btn>
                {b.estado === 'activo' && (
                  <Btn
                    variant="danger"
                    onClick={() =>
                      bajaBloqueoEspacio(b)
                        .then(() => toast('Bloqueo dado de baja.'))
                        .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                    }
                  >
                    Dar de baja
                  </Btn>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {(nuevo || modal) && (
        <ModalBloqueo
          fila={modal}
          onGuardar={(datos) =>
            guardarBloqueoEspacio(modal, datos)
              .then(() => {
                toast('Bloqueo guardado.');
                setModal(null);
                setNuevo(false);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => {
            setModal(null);
            setNuevo(false);
          }}
        />
      )}
    </Panel>
  );
}

/** Alta/edición de bloqueo con las advertencias A22 y solapamiento (exc paso 7). */
function ModalBloqueo({
  fila,
  onGuardar,
  onCerrar,
}: {
  fila: BloqueoAgenda | null;
  onGuardar: (datos: {
    tipo_bloqueo_id: string;
    espacio_id: string | null;
    grupo_espacio_id: string | null;
    fecha_inicio: string;
    fecha_fin: string;
    hora_inicio: string | null;
    hora_fin: string | null;
    motivo: string;
  }) => void;
  onCerrar: () => void;
}) {
  const tipos = tiposBloqueoStore.use();
  const espacios = espaciosStore.use();
  const grupos = gruposStore.use();
  const turnos = turnosStore.use();
  const existentes = bloqueosStore.use().filter((b) => b.estado === 'activo' && b.id !== fila?.id);

  const [valores, setValores] = useState({
    tipo_bloqueo_id: fila?.tipo_bloqueo_id ?? '',
    alcance: fila?.espacio_id ? 'espacio' : fila?.grupo_espacio_id ? 'grupo' : 'espacio',
    espacio_id: fila?.espacio_id ?? '',
    grupo_espacio_id: fila?.grupo_espacio_id ?? '',
    fecha_inicio: fila?.fecha_inicio ?? '',
    fecha_fin: fila?.fecha_fin ?? '',
    hora_inicio: fila?.hora_inicio ?? '',
    hora_fin: fila?.hora_fin ?? '',
    motivo: fila?.motivo ?? '',
  });
  const [errores, setErrores] = useState<Record<string, string>>({});

  const horas = valores.hora_inicio !== '' && valores.hora_fin !== '';
  const activos: TurnoAgenda[] = useMemo(
    () =>
      valores.fecha_inicio
        ? turnosActivosEnRango(turnos, valores.fecha_inicio, valores.fecha_fin || valores.fecha_inicio, horas ? valores.hora_inicio : undefined, horas ? valores.hora_fin : undefined)
        : [],
    [turnos, valores.fecha_inicio, valores.fecha_fin, horas, valores.hora_inicio, valores.hora_fin],
  );
  const solapados = existentes.filter(
    (b) =>
      seSolapan(
        { fecha_inicio: valores.fecha_inicio, fecha_fin: valores.fecha_fin || valores.fecha_inicio, hora_inicio: horas ? valores.hora_inicio : null, hora_fin: horas ? valores.hora_fin : null },
        b,
      ) && b.espacio_id === (valores.alcance === 'espacio' ? valores.espacio_id || null : null) && b.grupo_espacio_id === (valores.alcance === 'grupo' ? valores.grupo_espacio_id || null : null),
  );

  const guardar = () => {
    const e: Record<string, string> = {};
    if (!valores.tipo_bloqueo_id) e.tipo_bloqueo_id = 'Campo obligatorio.';
    if (!valores.fecha_inicio) e.fecha_inicio = 'Campo obligatorio.';
    if (!valores.motivo.trim()) e.motivo = 'Campo obligatorio.';
    if (valores.alcance === 'espacio' && !valores.espacio_id) e.espacio_id = 'Elegí el espacio.';
    if (valores.alcance === 'grupo' && !valores.grupo_espacio_id) e.grupo_espacio_id = 'Elegí el grupo.';
    if (valores.hora_inicio && !valores.hora_fin) e.hora_fin = 'Completá la hora de fin.';
    setErrores(e);
    if (Object.keys(e).length > 0) {
      return;
    }
    onGuardar({
      tipo_bloqueo_id: valores.tipo_bloqueo_id,
      espacio_id: valores.alcance === 'espacio' ? valores.espacio_id : null,
      grupo_espacio_id: valores.alcance === 'grupo' ? valores.grupo_espacio_id : null,
      fecha_inicio: valores.fecha_inicio,
      fecha_fin: valores.fecha_fin || valores.fecha_inicio,
      hora_inicio: valores.hora_inicio || null,
      hora_fin: valores.hora_fin || null,
      motivo: valores.motivo.trim(),
    });
  };

  return (
    <Modal
      title={fila ? 'Editar bloqueo' : 'Nuevo bloqueo por espacio o grupo'}
      onClose={onCerrar}
      width={560}
      footer={
        <>
          <Btn onClick={onCerrar}>Cancelar</Btn>
          <Btn variant="primary" onClick={guardar}>Guardar</Btn>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <Field label="Tipo de bloqueo" required error={errores.tipo_bloqueo_id}>
          <select
            value={valores.tipo_bloqueo_id}
            onChange={(e) => setValores((v) => ({ ...v, tipo_bloqueo_id: e.target.value }))}
            className={inputCls}
          >
            <option value="">Seleccione…</option>
            {tipos.map((t) => (
              <option key={t.id} value={t.id}>{t.nombre}</option>
            ))}
          </select>
        </Field>
        <Field label="Alcance" required>
          <select
            value={valores.alcance}
            onChange={(e) => setValores((v) => ({ ...v, alcance: e.target.value }))}
            className={inputCls}
          >
            <option value="espacio">Un espacio</option>
            <option value="grupo">Un grupo de espacios</option>
          </select>
        </Field>
        <div className="w-72">
          <Field
            label={valores.alcance === 'espacio' ? 'Espacio' : 'Grupo'}
            required
            error={errores[valores.alcance === 'espacio' ? 'espacio_id' : 'grupo_espacio_id']}
          >
            <select
              value={valores.alcance === 'espacio' ? valores.espacio_id : valores.grupo_espacio_id}
              onChange={(e) =>
                setValores((v) =>
                  v.alcance === 'espacio' ? { ...v, espacio_id: e.target.value } : { ...v, grupo_espacio_id: e.target.value },
                )
              }
              className={inputCls}
            >
              <option value="">Seleccione…</option>
              {(valores.alcance === 'espacio' ? espacios : grupos)
                .filter((x) => x.estado === 'activo')
                .map((x) => (
                  <option key={x.id} value={x.id}>{x.nombre}</option>
                ))}
            </select>
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Desde" required error={errores.fecha_inicio}>
            <input
              type="date"
              value={valores.fecha_inicio}
              onChange={(e) => setValores((v) => ({ ...v, fecha_inicio: e.target.value }))}
              className={inputCls}
            />
          </Field>
          <Field label="Hasta" hint="Igual a «Desde» = un solo día">
            <input
              type="date"
              value={valores.fecha_fin}
              onChange={(e) => setValores((v) => ({ ...v, fecha_fin: e.target.value }))}
              className={inputCls}
            />
          </Field>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <Field label="Hora inicio" error={errores.hora_fin} hint="Opcional: vacío = día completo">
            <input
              type="time"
              value={valores.hora_inicio}
              onChange={(e) => setValores((v) => ({ ...v, hora_inicio: e.target.value }))}
              className={inputCls}
            />
          </Field>
          <Field label="Hora fin" error={errores.hora_fin} hint="Opcional">
            <input
              type="time"
              value={valores.hora_fin}
              onChange={(e) => setValores((v) => ({ ...v, hora_fin: e.target.value }))}
              className={inputCls}
            />
          </Field>
        </div>
        <Field label="Motivo" required error={errores.motivo}>
          <textarea
            value={valores.motivo}
            onChange={(e) => setValores((v) => ({ ...v, motivo: e.target.value }))}
            rows={2}
            className={`${inputCls} h-auto py-2`}
          />
        </Field>
        {activos.length > 0 && (
          <Banner tone="amber">
            <div className="flex flex-col gap-1">
              <span>
                <strong>El rango tiene {activos.length} turno{activos.length > 1 ? 's' : ''} activo{activos.length > 1 ? 's' : ''}</strong>{' '}
                (supuesto A22): al confirmar, los turnos afectados quedan visibles en la agenda para resolverlos desde
                REC-U01.
              </span>
              {activos.map((t) => (
                <span key={t.id} className="text-[12px]">
                  · {etiquetaDia(t.fecha_hora.slice(0, 10))} {t.fecha_hora.slice(11, 16)} — {t.paciente_apellido}, {t.paciente_nombre}
                </span>
              ))}
            </div>
          </Banner>
        )}
        {solapados.length > 0 && (
          <Banner tone="amber">
            Se solapa con {solapados.length} bloqueo{solapados.length > 1 ? 's' : ''} existente{solapados.length > 1 ? 's' : ''} sobre
            el mismo destino (UCE-REC-30 exc. paso 7): podés mantener ambos o ajustar el rango.
          </Banner>
        )}
      </div>
    </Modal>
  );
}

/* ─── Pestaña Profesionales (UCE-REC-30 paso 8) ───────────── */

function TabProfesionales() {
  const profesionales = profesionalesStore.use();
  const [profesionalId, setProfesionalId] = useState('');
  const disponibilidades = disponibilidadesStore.use();
  const ausencias = ausenciasStore.use();
  const [modalDisp, setModalDisp] = useState<DisponibilidadProfesional | null>(null);
  const [nuevaDisp, setNuevaDisp] = useState(false);
  const [modalAus, setModalAus] = useState(false);

  useEffect(() => {
    hidratarProfesionales().catch(() => undefined);
  }, []);

  const cargarAgendaProfesional = useCallback(
    (id: string) => {
      hidratarAgendaProfesional(id).catch(() => undefined);
    },
    [],
  );

  const profesional = profesionales.find((p) => p.id === profesionalId);
  const misDisponibilidades = disponibilidades.filter((d) => d.profesional_id === profesionalId);
  const misAusencias = ausencias.filter((a) => a.profesional_id === profesionalId);

  return (
    <div className="flex flex-col gap-4">
      <Panel title="Profesional" meta="Usuarios con rol bioquímico y perfil `profesional`">
        <div className="w-80">
          <Field label="Profesional">
            <select
              value={profesionalId}
              onChange={(e) => {
                setProfesionalId(e.target.value);
                if (e.target.value) {
                  cargarAgendaProfesional(e.target.value);
                }
              }}
              className={inputCls}
            >
              <option value="">Seleccione…</option>
              {profesionales.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.apellido}, {p.nombre} · MQR {p.matricula}
                </option>
              ))}
            </select>
          </Field>
        </div>
      </Panel>

      {profesional && (
        <>
          <Panel
            title="Disponibilidad semanal"
            meta={`disponibilidad_profesional · ${profesional.apellido}, ${profesional.nombre}`}
            flush
            footer={
              <div className="flex justify-end">
                <Btn variant="primary" onClick={() => setNuevaDisp(true)}>+ Nueva disponibilidad</Btn>
              </div>
            }
          >
            {misDisponibilidades.length === 0 ? (
              <Empty title="Sin disponibilidad semanal registrada" />
            ) : (
              <Table head={['Día', 'Mañana', 'Tarde', 'Máx. por franja', 'Estado', '']}>
                {misDisponibilidades.map((d) => (
                  <tr key={d.id} className={tr}>
                    <td className={`${td} font-semibold`}>{ETIQUETA_DIA[d.dia_semana] ?? d.dia_semana}</td>
                    <td className={tdMono}>
                      {d.horario_inicio_manana && d.horario_fin_manana ? `${d.horario_inicio_manana}–${d.horario_fin_manana}` : '—'}
                    </td>
                    <td className={tdMono}>
                      {d.horario_inicio_tarde && d.horario_fin_tarde ? `${d.horario_inicio_tarde}–${d.horario_fin_tarde}` : '—'}
                    </td>
                    <td className={tdMono}>{d.max_turnos_por_franja}</td>
                    <td className={td}>
                      <Pill tone={d.estado === 'activo' ? 'green' : 'dark'}>{d.estado === 'activo' ? 'Activa' : 'Inactiva'}</Pill>
                    </td>
                    <td className={`${td} text-right whitespace-nowrap`}>
                      <Btn variant="ghost" onClick={() => setModalDisp(d)}>Editar</Btn>
                      {d.estado === 'activo' && (
                        <Btn
                          variant="danger"
                          onClick={() =>
                            bajaDisponibilidad(profesionalId, d)
                              .then(() => toast('Disponibilidad dada de baja.'))
                              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                          }
                        >
                          Dar de baja
                        </Btn>
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Panel>

          <Panel
            title="Ausencias"
            meta="ausencia_profesional · sin oferta de reagendación (A19)"
            flush
            footer={
              <div className="flex justify-end">
                <Btn onClick={() => setModalAus(true)}>+ Nueva ausencia</Btn>
              </div>
            }
          >
            {misAusencias.length === 0 ? (
              <Empty title="Sin ausencias registradas" />
            ) : (
              <Table head={['Desde', 'Hasta', 'Horas', 'Motivo', 'Estado', '']}>
                {misAusencias.map((a) => (
                  <tr key={a.id} className={tr}>
                    <td className={tdMono}>{fechaAr(a.fecha_inicio)}</td>
                    <td className={tdMono}>{fechaAr(a.fecha_fin)}</td>
                    <td className={tdMono}>{a.hora_inicio && a.hora_fin ? `${a.hora_inicio}–${a.hora_fin}` : 'Día completo'}</td>
                    <td className={`${td} text-text-secondary`}>{a.motivo}</td>
                    <td className={td}>
                      <Pill tone={a.estado === 'activo' ? 'amber' : 'dark'}>{a.estado === 'activo' ? 'Activa' : 'Inactiva'}</Pill>
                    </td>
                    <td className={`${td} text-right whitespace-nowrap`}>
                      {a.estado === 'activo' && (
                        <Btn
                          variant="danger"
                          onClick={() =>
                            bajaAusencia(profesionalId, a)
                              .then(() => toast('Ausencia dada de baja.'))
                              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
                          }
                        >
                          Dar de baja
                        </Btn>
                      )}
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </Panel>
        </>
      )}

      {(nuevaDisp || modalDisp) && (
        <FormModal
          title={modalDisp ? 'Editar disponibilidad' : 'Nueva disponibilidad semanal'}
          inicial={{
            dia_semana: modalDisp?.dia_semana ?? 'L',
            horario_inicio_manana: modalDisp?.horario_inicio_manana ?? '',
            horario_fin_manana: modalDisp?.horario_fin_manana ?? '',
            horario_inicio_tarde: modalDisp?.horario_inicio_tarde ?? '',
            horario_fin_tarde: modalDisp?.horario_fin_tarde ?? '',
            max_turnos_por_franja: String(modalDisp?.max_turnos_por_franja ?? 2),
          }}
          campos={[
            { key: 'dia_semana', label: 'Día de la semana', tipo: 'select', requerido: true, opciones: DIAS_HABILES.map((d) => ({ value: d.codigo, label: d.etiqueta })) },
            { key: 'horario_inicio_manana', label: 'Mañana, inicio', tipo: 'hora', hint: 'Opcional' },
            { key: 'horario_fin_manana', label: 'Mañana, fin', tipo: 'hora', hint: 'Opcional' },
            { key: 'horario_inicio_tarde', label: 'Tarde, inicio', tipo: 'hora', hint: 'Opcional' },
            { key: 'horario_fin_tarde', label: 'Tarde, fin', tipo: 'hora', hint: 'Opcional' },
            { key: 'max_turnos_por_franja', label: 'Máx. turnos por franja', tipo: 'numero', requerido: true },
          ]}
          onGuardar={(v) =>
            guardarDisponibilidad(profesionalId, modalDisp, {
              dia_semana: v.dia_semana,
              horario_inicio_manana: v.horario_inicio_manana || null,
              horario_fin_manana: v.horario_fin_manana || null,
              horario_inicio_tarde: v.horario_inicio_tarde || null,
              horario_fin_tarde: v.horario_fin_tarde || null,
              max_turnos_por_franja: Math.max(1, Number(v.max_turnos_por_franja) || 1),
            })
              .then(() => {
                toast('Disponibilidad guardada.');
                setModalDisp(null);
                setNuevaDisp(false);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => {
            setModalDisp(null);
            setNuevaDisp(false);
          }}
        />
      )}
      {modalAus && (
        <FormModal
          title="Nueva ausencia"
          inicial={{ fecha_inicio: '', fecha_fin: '', hora_inicio: '', hora_fin: '', motivo: '' }}
          campos={[
            { key: 'fecha_inicio', label: 'Desde', tipo: 'fecha', requerido: true },
            { key: 'fecha_fin', label: 'Hasta', tipo: 'fecha', requerido: true },
            { key: 'hora_inicio', label: 'Hora inicio', tipo: 'hora', hint: 'Opcional' },
            { key: 'hora_fin', label: 'Hora fin', tipo: 'hora', hint: 'Opcional' },
            { key: 'motivo', label: 'Motivo', tipo: 'textarea', requerido: true },
          ]}
          onGuardar={(v) =>
            guardarAusencia(profesionalId, null, {
              fecha_inicio: v.fecha_inicio,
              fecha_fin: v.fecha_fin,
              hora_inicio: v.hora_inicio || null,
              hora_fin: v.hora_fin || null,
              motivo: v.motivo.trim(),
            })
              .then(() => {
                toast('Ausencia registrada: la disponibilidad se recalcula.');
                setModalAus(false);
              })
              .catch((error: unknown) => toast(mensajeDeError(error), 'red'))
          }
          onCerrar={() => setModalAus(false)}
        />
      )}
    </div>
  );
}
