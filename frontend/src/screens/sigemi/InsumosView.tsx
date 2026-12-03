import { useEffect, useMemo, useState } from "react";
import { PageShell, Panel, Btn, Banner, Pill, Table, tr, td, tdMono, inputCls, SegTabs } from "../components/ui";
import { useRol, toast, useCarga, EstadoSwitch, Skeleton, ErrorState, EmptyBox, Info, Check, selCls, KpiCard, Pager } from "./core";
import { hidratarInventario, invStore, calc, cambiarEstadoInsumo, estadoLote, loteVencido, venceTs, diasHasta, u, type Insumo } from "../../data/insumos";
import { InsumoForm, Ingreso, Retiro, Devolucion, Umbrales } from "./inventarioForms";
import { CatalogoInsumos, CatalogosSimples, ConfirmarBajaInsumo } from "./inventarioCatalogos";
import { TrazabilidadMovimientos } from "./inventarioTrazabilidad";
import { AlertasInventario } from "./inventarioAlertas";
import { MobileBar, StockBadges } from "./inventarioShared";

/* Re-exportado para `ResiduosView` (fase 2), que lo importa de este módulo. */
export { ANALISIS_SEL } from "../../data/insumos";

/* ─── Contenedor del módulo ─────────────────────────────── */
type Nav = (p: string, params?: Record<string, unknown>) => void;
type Vista =
  | { k: "inv" }
  | { k: "det"; id: string }
  | { k: "cat" }
  | { k: "cats" }
  | { k: "ubis" }
  | { k: "movs"; insumoId?: string }
  | { k: "alertas" };
type Over = null
  | { k: "ing"; id?: string }
  | { k: "ret"; id?: string }
  | { k: "dev"; id: string }
  | { k: "umb"; id: string }
  | { k: "form"; id?: string }
  | { k: "formIng"; id?: string };

export default function InsumosView({ onNavigate, params }: { onNavigate: Nav; params?: Record<string, unknown> }) {
  const [vista, setVista] = useState<Vista>(() => (params?.soloAlertas ? { k: "alertas" } : { k: "inv" }));
  const [over, setOver] = useState<Over>(null);
  const rol = useRol();
  const admin = rol === "Administrador";

  // Puente A-17: filas reales del backend por encima del dataset demo; si el
  // router LAB todavía no está desplegado, el dataset demo queda intacto.
  useEffect(() => {
    hidratarInventario().catch(() => undefined);
  }, []);

  return (
    <>
      {vista.k === "inv" && <Inventario admin={admin} onNavigate={onNavigate} onVer={(id) => setVista({ k: "det", id })} onOver={setOver} onIr={(k) => setVista({ k })} />}
      {vista.k === "det" && <Detalle id={vista.id} admin={admin} onNavigate={onNavigate} onBack={() => setVista({ k: "inv" })} onOver={setOver} onIr={(k, insumoId) => setVista(k === "movs" ? { k: "movs", insumoId } : { k: "cat" })} />}
      {vista.k === "cat" && <CatalogoInsumos onNavigate={onNavigate} onBack={() => setVista({ k: "inv" })} onEditar={(insumo) => setOver(insumo ? { k: "form", id: insumo.id } : { k: "form" })} onCategorias={() => setVista({ k: "cats" })} onUbicaciones={() => setVista({ k: "ubis" })} />}
      {vista.k === "cats" && <CatalogosSimples kind="categorias" onNavigate={onNavigate} onBack={() => setVista({ k: "cat" })} />}
      {vista.k === "ubis" && <CatalogosSimples kind="ubicaciones" onNavigate={onNavigate} onBack={() => setVista({ k: "cat" })} />}
      {vista.k === "movs" && <TrazabilidadMovimientos onNavigate={onNavigate} onBack={() => setVista({ k: "inv" })} insumoId={vista.insumoId} />}
      {vista.k === "alertas" && <AlertasInventario onNavigate={onNavigate} onBack={() => setVista({ k: "inv" })} onVerInsumo={(id) => setVista({ k: "det", id })} />}
      {over?.k === "ing" && admin && <Ingreso preId={over.id} onClose={() => setOver(null)} onDone={(id) => { setOver(null); setVista({ k: "det", id }); }} onCrearInsumo={() => setOver({ k: "formIng", id: over.id })} />}
      {over?.k === "ret" && <Retiro preId={over.id} onClose={() => setOver(null)} onDone={(id) => { setOver(null); setVista({ k: "det", id }); }} />}
      {over?.k === "dev" && <Devolucion preId={over.id} onClose={() => setOver(null)} />}
      {over?.k === "umb" && admin && <Umbrales id={over.id} onClose={() => setOver(null)} />}
      {(over?.k === "form" || over?.k === "formIng") && <InsumoFormWrapper over={over} insumos={invStore.use().insumos} onClose={() => setOver(over.k === "formIng" ? { k: "ing", id: over.id } : null)} />}
    </>
  );
}

/** LAB-U04 abierta desde el catálogo/detalle o desde el ingreso (exc. paso 3). */
function InsumoFormWrapper({ over, insumos, onClose }: { over: { k: "form" | "formIng"; id?: string }; insumos: Insumo[]; onClose: () => void }) {
  const insumo = over.id ? insumos.find((i) => i.id === over.id) : undefined;
  return <InsumoForm insumo={insumo} onClose={onClose} />;
}

/* ─── LAB-U01 · Inventario (UCE-LAB-05) ─────────────────── */
function Inventario({ admin, onNavigate, onVer, onOver, onIr }: {
  admin: boolean;
  onNavigate: Nav;
  onVer: (id: string) => void;
  onOver: (o: Over) => void;
  onIr: (k: "cat" | "movs" | "alertas") => void;
}) {
  const { insumos, categorias } = invStore.use();
  const carga = useCarga();
  const [q, setQ] = useState("");
  const [fCat, setFCat] = useState("");
  const [fEst, setFEst] = useState("");
  const [soloAlertas, setSoloAlertas] = useState(false);
  const [page, setPage] = useState(1);
  const PAGE = 10;
  const rows = useMemo(() => {
    const sev = (c: ReturnType<typeof calc>) => (c.agotado ? 0 : c.bajo ? 1 : c.vence || c.vencido ? 2 : 3);
    return insumos
      .map((i) => ({ i, c: calc(i) }))
      .filter(({ i, c }) => {
        if (q && !i.nombre.toLowerCase().includes(q.toLowerCase())) return false;
        if (fCat && i.categoria !== fCat) return false;
        if (fEst === "Activos" && !i.activo) return false;
        if (fEst === "Inactivos" && i.activo) return false;
        // Filtro combinado de alerta (A7, S10.1): bajo umbral, agotado o vencimiento
        // dentro de la ventana (incluye el lote ya vencido).
        if (soloAlertas && (!i.activo || !(c.bajo || c.agotado || c.vence || c.vencido))) return false;
        return true;
      })
      .sort((a, b) => Number(!a.i.activo) - Number(!b.i.activo) || sev(a.c) - sev(b.c) || a.i.nombre.localeCompare(b.i.nombre));
  }, [insumos, q, fCat, fEst, soloAlertas]);
  const activos = insumos.filter((i) => i.activo).map((i) => ({ i, c: calc(i) }));
  const kBajo = activos.filter((x) => x.c.bajo || x.c.agotado).length;
  const kVence = activos.reduce((a, x) => a + x.i.lotes.filter((l) => l.actual > 0 && !loteVencido(l) && l.vence && diasHasta(l.vence) <= x.i.dias).length, 0);
  const kVencidos = activos.reduce((a, x) => a + x.i.lotes.filter((l) => l.actual > 0 && loteVencido(l)).length, 0);
  const hasFilters = !!(q || fCat || fEst || soloAlertas);
  const clear = () => { setQ(""); setFCat(""); setFEst(""); setSoloAlertas(false); setPage(1); };
  const empty = carga.estado === "Vacío";
  const pageRows = rows.slice((page - 1) * PAGE, page * PAGE);
  return (
    <PageShell activePage="Insumos y Stock" onNavigate={onNavigate} section="Insumos" title="Insumos y Stock" actions={
      <>
        <EstadoSwitch value={carga.estado} onChange={carga.setEstado} />
        <Btn onClick={() => onIr("alertas")}>🔔 Alertas</Btn>
        <Btn onClick={() => onIr("movs")}>⇅ Movimientos</Btn>
        {admin && <Btn onClick={() => onIr("cat")}>⚙ Catálogos</Btn>}
        {admin && <span className="hidden md:contents"><Btn variant="primary" onClick={() => onOver({ k: "ing" })}>+ Ingreso</Btn></span>}
      </>
    }>
      {carga.estado === "Cargando" ? <Skeleton kpis={4} rows={8} /> : carga.estado === "Error" ? <ErrorState text="No se pudo cargar el inventario." onRetry={carga.reintentar} /> : (
        <div className="flex flex-col gap-3 pb-20 md:gap-4 md:pb-0">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 md:gap-3">
            <KpiCard label="Insumos activos" value={empty ? 0 : activos.length} sub="en el catálogo" tone="blue" />
            <KpiCard label="Bajo umbral" value={empty ? 0 : kBajo} sub="▼ incluye agotados · ver alertas" tone="amber" onClick={() => { setFEst(""); setSoloAlertas(true); setPage(1); }} active={soloAlertas} />
            <KpiCard label="Por vencer" value={empty ? 0 : kVence} sub="◷ lotes en pre-vencimiento" tone="orange" onClick={() => { setSoloAlertas(false); onIr("alertas"); }} />
            <KpiCard label="Vencidos" value={empty ? 0 : kVencidos} sub="✕ lotes no disponibles" tone="red" />
          </div>
          <Panel flush>
            <div className="flex flex-wrap items-center gap-2 border-b border-border-light px-4 py-3">
              <input className={`${inputCls} md:!w-[240px]`} type="search" placeholder="Buscar insumo…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
              <select className={`${selCls} min-w-0 flex-1 basis-[45%] md:flex-none md:basis-auto`} value={fCat} onChange={(e) => { setFCat(e.target.value); setPage(1); }}><option value="">Categoría: todas</option>{categorias.map((c) => <option key={c.id}>{c.nombre}</option>)}</select>
              <select className={`${selCls} min-w-0 flex-1 basis-[45%] md:flex-none md:basis-auto`} value={fEst} onChange={(e) => { setFEst(e.target.value); setPage(1); }}><option value="">Estado: todos</option><option>Activos</option><option>Inactivos</option></select>
              <Check checked={soloAlertas} onChange={(v) => { setSoloAlertas(v); setPage(1); }}>Solo alertas</Check>
              <div className="hidden flex-1 md:block" />
              <Btn variant="ghost" className="ml-auto md:ml-0" disabled={!hasFilters} onClick={clear}>Limpiar filtros</Btn>
            </div>
            {empty ? (
              <EmptyBox icon="▦" title="No hay insumos registrados" text={admin ? "Registre el primer ingreso para comenzar a controlar el stock." : "Consulte con el Administrador para dar de alta los insumos."} action={admin && <Btn variant="primary" onClick={() => onOver({ k: "ing" })}>+ Ingreso</Btn>} />
            ) : rows.length === 0 ? (
              <EmptyBox icon="🔍" title="No se encontraron insumos" text="Ningún insumo coincide con los criterios ingresados." action={<Btn onClick={clear}>Limpiar filtros</Btn>} />
            ) : (
              <>
                <ul className="m-0 list-none divide-y divide-border-light p-0 md:hidden">
                  {pageRows.map(({ i, c }) => {
                    const motivo = !i.activo ? "Inactivo" : c.sinLotes ? "Sin lotes" : c.disponible === 0 ? "Sin stock" : "";
                    return (
                      <li key={i.id} onClick={() => onVer(i.id)} className={`flex cursor-pointer flex-col gap-2 px-4 py-3 active:bg-bg ${!i.activo ? "opacity-60" : ""}`}>
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <div className="text-[14px] font-semibold text-text-primary">{i.nombre}</div>
                            <div className="text-[12px] text-text-secondary">{i.categoria} · {i.ubicacion}</div>
                          </div>
                          <div className="shrink-0 text-right">
                            <div className={`font-mono text-[16px] font-semibold ${c.agotado ? "text-cancelado-text" : c.bajo ? "text-enproceso-text" : "text-text-primary"}`}>{u(c.stock, i.unidad)}</div>
                            <div className="text-[11px] text-text-muted">mín. {u(i.umbral, i.unidad)}</div>
                          </div>
                        </div>
                        <StockBadges i={i} c={c} />
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-[12px] text-text-secondary">Próx. venc.: <span className="font-mono text-text-primary">{c.sinLotes ? "Sin lotes" : c.prox ? c.prox.vence : "—"}</span></span>
                          <span onClick={(e) => e.stopPropagation()}>
                            <Btn className="!h-9 !px-3" disabled={!!motivo} title={motivo} onClick={() => onOver({ k: "ret", id: i.id })}>{motivo || "↓ Retirar"}</Btn>
                          </span>
                        </div>
                      </li>
                    );
                  })}
                </ul>
                <div className="hidden md:block">
                  <Table head={["Insumo", "Categoría", <span className="block text-right">Stock</span>, <span className="block text-right">Umbral</span>, "Estado", "Próx. vencimiento", "Ubicación", ""]}>
                    {pageRows.map(({ i, c }) => {
                      const motivo = !i.activo ? "El insumo está inactivo y no admite movimientos" : c.sinLotes ? "No hay lotes disponibles" : c.disponible === 0 ? "Stock insuficiente" : "";
                      return (
                        <tr key={i.id} className={`${tr} h-12 cursor-pointer ${!i.activo ? "opacity-60" : ""}`} onClick={() => onVer(i.id)}>
                          <td className={`${td} font-semibold`}>{i.nombre}</td>
                          <td className={`${td} text-text-secondary`}>{i.categoria}</td>
                          <td className={`${tdMono} text-right ${c.agotado ? "text-cancelado-text" : c.bajo ? "text-enproceso-text" : ""}`}>{u(c.stock, i.unidad)}</td>
                          <td className={`${tdMono} text-right text-text-secondary`}>{u(i.umbral, i.unidad)}</td>
                          <td className={td}><StockBadges i={i} c={c} /></td>
                          <td className={tdMono}>{c.sinLotes ? <span className="text-enproceso-text">Sin lotes</span> : c.prox ? c.prox.vence : "—"}</td>
                          <td className={`${td} text-text-secondary`}>{i.ubicacion}</td>
                          <td className={`${td} text-right whitespace-nowrap`} onClick={(e) => e.stopPropagation()}>
                            <div className="flex justify-end gap-1.5">
                              <Btn className="!h-7 !px-2.5" onClick={() => onVer(i.id)}>Ver</Btn>
                              <span title={motivo}><Btn className="!h-7 !px-2.5" disabled={!!motivo} onClick={() => onOver({ k: "ret", id: i.id })}>↓ Retirar</Btn></span>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </Table>
                </div>
                <Pager page={page} total={rows.length} size={PAGE} onPage={setPage} noun="insumos" />
              </>
            )}
          </Panel>
        </div>
      )}
      {carga.estado === "Con datos" && (
        <MobileBar>
          <Btn onClick={() => onOver({ k: "ret" })}>↓ Retirar insumo</Btn>
          {admin && <Btn variant="primary" onClick={() => onOver({ k: "ing" })}>↑ Ingreso</Btn>}
        </MobileBar>
      )}
    </PageShell>
  );
}

/* ─── LAB-U02 · Detalle de insumo (UCE-LAB-05 pasos 5-6) ── */
function Detalle({ id, admin, onNavigate, onBack, onOver, onIr }: {
  id: string;
  admin: boolean;
  onNavigate: Nav;
  onBack: () => void;
  onOver: (o: Over) => void;
  onIr: (k: "cat" | "movs", insumoId?: string) => void;
}) {
  const { insumos, movs } = invStore.use();
  const i = insumos.find((x) => x.id === id);
  const [tab, setTab] = useState<"Lotes" | "Movimientos" | "Ficha">("Lotes");
  const [baja, setBaja] = useState(false);
  if (!i) {
    return (
      <PageShell activePage="Insumos y Stock" onNavigate={onNavigate} section="Insumos y Stock" title="Detalle de insumo" actions={<Btn onClick={onBack}>← Volver</Btn>}>
        <EmptyBox icon="▦" title="El insumo ya no está disponible" text="El registro fue eliminado o ya no se encuentra en el catálogo." action={<Btn onClick={onBack}>← Volver al inventario</Btn>} />
      </PageShell>
    );
  }
  const c = calc(i);
  const ms = movs.filter((m) => m.insumoId === id);
  const hayRetiros = ms.some((m) => m.tipo === "Retiro" && m.cantidad - m.devuelto > 0);
  const bloqueo = !i.activo ? "El insumo está inactivo y no admite movimientos." : "";
  return (
    <PageShell activePage="Insumos y Stock" onNavigate={onNavigate} section="Insumos y Stock" title={i.nombre} actions={
      <>
        <Btn onClick={onBack}>← Volver</Btn>
        <span className="hidden md:contents">
          <span title={bloqueo || (c.disponible === 0 ? "Stock insuficiente" : "")}><Btn disabled={!!bloqueo || c.disponible === 0} onClick={() => onOver({ k: "ret", id })}>↓ Retirar</Btn></span>
          <span title={bloqueo || (!hayRetiros ? "No hay retiros con saldo para devolver" : "")}><Btn disabled={!!bloqueo || !hayRetiros} onClick={() => onOver({ k: "dev", id })}>↺ Devolución</Btn></span>
        </span>
        {admin && <Btn onClick={() => onOver({ k: "form", id })}>✏ Editar</Btn>}
        {admin && <span className="hidden md:contents"><span title={bloqueo}><Btn variant="primary" disabled={!!bloqueo} onClick={() => onOver({ k: "ing", id })}>↑ Registrar ingreso</Btn></span></span>}
      </>
    }>
      <div className="flex flex-col gap-3 pb-20 md:gap-4 md:pb-0">
        {!i.activo && <Banner tone="gray">El insumo está inactivo y no admite movimientos. Su historial se conserva.</Banner>}
        {c.vencido && i.activo && <Banner tone="red">Hay lotes vencidos con stock. No están disponibles para retiro (se conservan para trazabilidad).</Banner>}
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[1.4fr_1fr] md:gap-4">
          <Panel title="Resumen">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Info label="Categoría">{i.categoria}</Info>
              <Info label="Unidad de medida">{i.unidad}</Info>
              <Info label="Ubicación">{i.ubicacion}</Info>
              <Info label="Estado">{i.activo ? <Pill tone="green">✓ Activo</Pill> : <Pill tone="gray">○ Inactivo</Pill>}</Info>
            </div>
          </Panel>
          <Panel title="Alerta" meta={admin ? <Btn variant="ghost" onClick={() => onOver({ k: "umb", id })}>Editar umbral</Btn> : <span>Umbral configurado por el Administrador</span>}>
            <div className="flex flex-col gap-3">
              <StockBadges i={i} c={c} />
              <div className="grid grid-cols-2 gap-3">
                <Info label="Stock actual"><span className="font-mono text-[18px]">{u(c.stock, i.unidad)}</span></Info>
                <Info label="Umbral mínimo"><span className="font-mono text-[18px]">{u(i.umbral, i.unidad)}</span></Info>
              </div>
              <div className="text-[12px] text-text-secondary">Próximo vencimiento: <strong className="text-text-primary">{c.prox?.vence ?? "—"}</strong> · {i.lotes.filter((l) => l.actual > 0).length} lotes con stock · alerta {i.dias} días antes</div>
            </div>
          </Panel>
        </div>
        <Panel flush>
          <SegTabs value={tab} options={["Lotes", "Movimientos", "Ficha"]} onChange={setTab} />
          {tab === "Lotes" && (i.lotes.length === 0 ? (
            <EmptyBox icon="▦" title="Este insumo no tiene lotes" text="Inconsistencia de datos: registre un ingreso para habilitar retiros." action={admin && i.activo && <Btn variant="primary" onClick={() => onOver({ k: "ing", id })}>Registrar ingreso</Btn>} />
          ) : (
            <>
              <ul className="m-0 list-none divide-y divide-border-light p-0 md:hidden">
                {[...i.lotes].sort((a, b) => venceTs(a) - venceTs(b)).map((l) => {
                  const e = estadoLote(l, i.dias);
                  return (
                    <li key={l.id} className="flex flex-col gap-1.5 px-4 py-3">
                      <div className="flex items-center justify-between gap-3">
                        <span className="font-mono text-[13px] font-semibold">{l.codigo}</span>
                        <Pill tone={e.tone}>{e.label}</Pill>
                      </div>
                      <div className="flex items-end justify-between gap-3 text-[12px] text-text-secondary">
                        <span>Vence <span className="font-mono text-text-primary">{l.vence || "—"}</span> · ingresó <span className="font-mono">{l.ingreso}</span></span>
                        <span className="font-mono text-[14px] font-semibold text-text-primary">{u(l.actual, i.unidad)}<span className="text-[11px] font-normal text-text-muted"> / {l.inicial}</span></span>
                      </div>
                    </li>
                  );
                })}
              </ul>
              <div className="hidden md:block">
                <Table head={["Lote", "Ingreso", "Vence", <span className="block text-right">Inicial</span>, <span className="block text-right">Actual</span>, "Estado"]}>
                  {[...i.lotes].sort((a, b) => venceTs(a) - venceTs(b)).map((l) => {
                    const e = estadoLote(l, i.dias);
                    return (
                      <tr key={l.id} className={`${tr} h-11`}>
                        <td className={tdMono}>{l.codigo}</td>
                        <td className={tdMono}>{l.ingreso}</td>
                        <td className={tdMono}>{l.vence || "Sin vencimiento"}</td>
                        <td className={`${tdMono} text-right`}>{u(l.inicial, i.unidad)}</td>
                        <td className={`${tdMono} text-right font-semibold`}>{u(l.actual, i.unidad)}</td>
                        <td className={td}><Pill tone={e.tone}>{e.label}</Pill></td>
                      </tr>
                    );
                  })}
                </Table>
              </div>
              <div className="flex flex-col gap-1 border-t border-border-light px-4 py-2.5 text-[12px] text-text-secondary sm:flex-row sm:justify-between">
                <span>Mostrando {i.lotes.length} lotes</span>
                <span>Total en lotes: <strong className="font-mono text-text-primary">{u(c.stock, i.unidad)}</strong> · Disponible para retiro: <strong className="font-mono text-text-primary">{u(c.disponible, i.unidad)}</strong></span>
              </div>
            </>
          ))}
          {tab === "Movimientos" && (ms.length === 0 ? (
            <EmptyBox icon="⇅" title="Sin movimientos registrados" text="Los ingresos, retiros y devoluciones de este insumo aparecerán aquí." />
          ) : (
            <>
              <ul className="m-0 list-none divide-y divide-border-light p-0 md:hidden">
                {ms.map((m) => (
                  <li key={m.id} className="flex flex-col gap-1 px-4 py-3">
                    <div className="flex items-center justify-between gap-3">
                      <Pill tone={m.tipo === "Ingreso" ? "green" : m.tipo === "Retiro" ? "red" : "blue"}>{m.tipo === "Ingreso" ? "↑" : m.tipo === "Retiro" ? "↓" : "↺"} {m.tipo}</Pill>
                      <span className="font-mono text-[14px] font-semibold">{m.tipo === "Retiro" ? "−" : "+"}{u(m.cantidad, i.unidad)}</span>
                    </div>
                    <div className="text-[12.5px] text-text-primary">{m.destino}</div>
                    <div className="flex flex-wrap justify-between gap-x-3 text-[11.5px] text-text-secondary">
                      <span className="font-mono">{m.fecha} {m.hora} · {m.alloc.map((a) => a.codigo).join(", ")}</span>
                      <span>{m.usuario}</span>
                    </div>
                    {m.devuelto > 0 && <div className="text-[11px] text-terminado-text">devuelto {u(m.devuelto, i.unidad)}</div>}
                  </li>
                ))}
              </ul>
              <div className="hidden md:block">
                <Table head={["Fecha/hora", "Tipo", <span className="block text-right">Cantidad</span>, "Lote(s)", "Destino / origen", "Usuario"]}>
                  {ms.map((m) => (
                    <tr key={m.id} className={`${tr} h-11`}>
                      <td className={tdMono}>{m.fecha} {m.hora}</td>
                      <td className={td}><Pill tone={m.tipo === "Ingreso" ? "green" : m.tipo === "Retiro" ? "red" : "blue"}>{m.tipo === "Ingreso" ? "↑" : m.tipo === "Retiro" ? "↓" : "↺"} {m.tipo}</Pill></td>
                      <td className={`${tdMono} text-right`}>
                        {m.tipo === "Retiro" ? "−" : "+"}{u(m.cantidad, i.unidad)}
                        {m.devuelto > 0 && <div className="text-[10.5px] text-terminado-text">devuelto {u(m.devuelto, i.unidad)}</div>}
                      </td>
                      <td className={tdMono}>{m.alloc.map((a) => a.codigo).join(", ")}</td>
                      <td className={td}>{m.destino}</td>
                      <td className={`${td} text-text-secondary`}>{m.usuario}</td>
                    </tr>
                  ))}
                </Table>
              </div>
              <div className="border-t border-border-light px-4 py-2.5 text-right">
                <Btn variant="ghost" onClick={() => onIr("movs", id)}>Ver trazabilidad completa →</Btn>
              </div>
            </>
          ))}
          {tab === "Ficha" && (
            <div className="grid grid-cols-1 gap-4 p-4 sm:grid-cols-2 md:grid-cols-3 md:gap-5 md:p-5">
              <Info label="Nombre">{i.nombre}</Info>
              <Info label="Categoría">{i.categoria}</Info>
              <Info label="Unidad">{i.unidad}</Info>
              <Info label="Ubicación habitual">{i.ubicacion}</Info>
              <Info label="Stock mínimo de alerta">{u(i.umbral, i.unidad)}</Info>
              <Info label="Días de alerta de vencimiento">{i.dias} días</Info>
              <div className="col-span-full"><Info label="Descripción">{i.descripcion || "—"}</Info></div>
              {admin && (
                <div className="col-span-full flex flex-wrap gap-2 border-t border-border-light pt-4">
                  <Btn onClick={() => onOver({ k: "form", id })}>✏ Editar ficha</Btn>
                  <Btn variant="ghost" onClick={() => onOver({ k: "umb", id })}>⚙ Configurar umbrales</Btn>
                  {i.activo ? <Btn variant="danger" onClick={() => setBaja(true)}>⏻ Desactivar insumo</Btn> : <Btn onClick={() => reactivar(i)}>Reactivar insumo</Btn>}
                  <Btn variant="ghost" onClick={() => onIr("cat")}>Ir a Catálogos →</Btn>
                </div>
              )}
            </div>
          )}
        </Panel>
      </div>
      <MobileBar>
        <Btn variant="primary" disabled={!!bloqueo || c.disponible === 0} onClick={() => onOver({ k: "ret", id })}>↓ Retirar</Btn>
        <Btn disabled={!!bloqueo || !hayRetiros} onClick={() => onOver({ k: "dev", id })}>↺ Devolver</Btn>
        {admin && <Btn disabled={!!bloqueo} onClick={() => onOver({ k: "ing", id })}>↑ Ingreso</Btn>}
      </MobileBar>
      {baja && <ConfirmarBajaInsumo insumo={i} onClose={() => setBaja(false)} />}
    </PageShell>
  );
}

/** Reactivación desde la ficha (baja lógica inversa, UCE-LAB-06 postcondición). */
function reactivar(i: Insumo) {
  cambiarEstadoInsumo(i, true)
    .then(() => toast(`${i.nombre} reactivado`, "green"))
    .catch(() => toast("No se pudo reactivar el insumo", "red"));
}
