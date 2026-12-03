import { useMemo, useState } from "react";
import { PageShell, Panel, Btn, Banner, Pill, Table, tr, td, tdMono, inputCls, Field, type Tone as ToneUi } from "../components/ui";
import { EmptyBox, Pager, Skeleton, ErrorState, EstadoSwitch, useCarga, num, parseDate, toast } from "./core";
import { exportarTrazabilidad, invStore, u, type Mov } from "../../data/insumos";
import { mensajeDeError } from "../../data/pacientes";

type Nav = (p: string, params?: Record<string, unknown>) => void;

const TIPO_TONE: Record<Mov["tipo"], ToneUi> = { Ingreso: "green", Retiro: "red", "Devolución": "blue" };

/**
 * LAB-U09 · Trazabilidad de movimientos (UCE-LAB-07, S5).
 *
 * Tabla cronológica filtrable por insumo, tipo, usuario y rango de fechas,
 * con exportación CSV del resultado visible (paso 5, asunción A9: el export
 * no persiste ningún reporte).
 */
export function TrazabilidadMovimientos({
  onNavigate,
  onBack,
  insumoId,
}: {
  onNavigate: Nav;
  onBack: () => void;
  /** Filtro con el que LAB-U02 enlaza esta pantalla (S3.4). */
  insumoId?: string;
}) {
  const { movs, insumos } = invStore.use();
  const { estado, setEstado, reintentar } = useCarga();
  const [fIns, setFIns] = useState(insumoId ?? "");
  const [fTipo, setFTipo] = useState<"" | Mov["tipo"]>("");
  const [fUsuario, setFUsuario] = useState("");
  const [desde, setDesde] = useState("");
  const [hasta, setHasta] = useState("");
  const [page, setPage] = useState(1);
  const [exportando, setExportando] = useState(false);
  const SIZE = 15;

  const rangoInv = !!desde && !!hasta && desde > hasta;
  const data = estado === "Vacío" ? [] : movs;
  const filtered = useMemo(() => {
    const fuente = estado === "Vacío" ? [] : movs;
    return fuente
      .filter((m) => {
        if (fIns && m.insumoId !== fIns) return false;
        if (fTipo && m.tipo !== fTipo) return false;
        if (fUsuario && m.usuario !== fUsuario) return false;
        if (desde && parseDate(m.fecha).getTime() < new Date(`${desde}T00:00`).getTime()) return false;
        if (hasta && parseDate(m.fecha).getTime() > new Date(`${hasta}T23:59`).getTime()) return false;
        return true;
      })
      .sort((a, b) => parseDate(b.fecha).getTime() - parseDate(a.fecha).getTime() || b.hora.localeCompare(a.hora));
  }, [movs, estado, fIns, fTipo, fUsuario, desde, hasta]);

  const usuarios = useMemo(() => [...new Set(movs.map((m) => m.usuario))].sort(), [movs]);
  const hayFiltros = !!(fIns || fTipo || fUsuario || desde || hasta);
  const unidad = (id: string) => insumos.find((i) => i.id === id)?.unidad ?? "";

  const exportar = async () => {
    setExportando(true);
    try {
      await exportarTrazabilidad({
        insumoId: fIns || undefined,
        tipo: fTipo || undefined,
        desde: desde || undefined,
        hasta: hasta || undefined,
        filas: filtered,
      });
      toast(`Se exportaron ${num(filtered.length)} movimientos.`);
    } catch (e) {
      toast(mensajeDeError(e), "red");
    } finally {
      setExportando(false);
    }
  };

  return (
    <PageShell
      activePage="Insumos y Stock"
      onNavigate={onNavigate}
      section="Insumos y Stock"
      title="Trazabilidad de movimientos"
      actions={<><Btn onClick={onBack}>← Volver</Btn><EstadoSwitch value={estado} onChange={setEstado} /><Btn variant="primary" disabled={filtered.length === 0 || exportando || rangoInv} onClick={exportar}>{exportando ? "Generando archivo…" : "⬇ Exportar CSV"}</Btn></>}
    >
      <div className="flex flex-col gap-4">
        {estado === "Cargando" ? <Skeleton rows={8} /> : estado === "Error" ? <ErrorState text="No se pudo cargar la trazabilidad." onRetry={reintentar} /> : (
          <Panel flush>
            <div className="flex flex-wrap items-end gap-2 border-b border-border-light px-4 py-3">
              <Field label="Desde"><input type="date" className={`${inputCls} w-[150px]`} value={desde} onChange={(e) => { setDesde(e.target.value); setPage(1); }} /></Field>
              <Field label="Hasta"><input type="date" className={`${inputCls} w-[150px]`} value={hasta} onChange={(e) => { setHasta(e.target.value); setPage(1); }} /></Field>
              <select className="h-8 rounded border border-border bg-surface px-2 text-[12.5px] text-text-primary outline-none focus:border-accent" value={fIns} onChange={(e) => { setFIns(e.target.value); setPage(1); }}>
                <option value="">Insumo: todos</option>
                {insumos.map((i) => <option key={i.id} value={i.id}>{i.nombre}</option>)}
              </select>
              <select className="h-8 rounded border border-border bg-surface px-2 text-[12.5px] text-text-primary outline-none focus:border-accent" value={fTipo} onChange={(e) => { setFTipo(e.target.value as "" | Mov["tipo"]); setPage(1); }}>
                <option value="">Tipo: todos</option>
                <option>Ingreso</option><option>Retiro</option><option>Devolución</option>
              </select>
              <select className="h-8 rounded border border-border bg-surface px-2 text-[12.5px] text-text-primary outline-none focus:border-accent" value={fUsuario} onChange={(e) => { setFUsuario(e.target.value); setPage(1); }}>
                <option value="">Usuario: todos</option>
                {usuarios.map((x) => <option key={x}>{x}</option>)}
              </select>
              <div className="flex-1" />
              <Btn variant="ghost" disabled={!hayFiltros} onClick={() => { setFIns(insumoId ?? ""); setFTipo(""); setFUsuario(""); setDesde(""); setHasta(""); setPage(1); }}>Limpiar filtros</Btn>
            </div>
            {rangoInv && <div className="px-4 pt-3"><Banner tone="red">La fecha desde no puede ser posterior a la hasta.</Banner></div>}
            {filtered.length === 0 ? (
              <EmptyBox
                icon="⇅"
                title={data.length === 0 ? "No hay movimientos registrados" : "No se encontraron movimientos con los criterios ingresados"}
                text={data.length === 0 ? "Los ingresos, retiros y devoluciones del inventario aparecerán aquí." : undefined}
                action={hayFiltros ? <Btn onClick={() => { setFIns(insumoId ?? ""); setFTipo(""); setFUsuario(""); setDesde(""); setHasta(""); setPage(1); }}>Limpiar filtros</Btn> : undefined}
              />
            ) : (
              <>
                <Table head={["Fecha/hora", "Tipo", "Insumo", <span className="block text-right">Cantidad</span>, "Lote", "Destino / origen", "Usuario"]}>
                  {filtered.slice((page - 1) * SIZE, page * SIZE).map((m) => (
                    <tr key={m.id} className={`${tr} h-11`}>
                      <td className={tdMono}>{m.fecha} {m.hora}</td>
                      <td className={td}><Pill tone={TIPO_TONE[m.tipo]}>{m.tipo === "Ingreso" ? "↑" : m.tipo === "Retiro" ? "↓" : "↺"} {m.tipo}</Pill></td>
                      <td className={td}>{insumos.find((i) => i.id === m.insumoId)?.nombre ?? "—"}</td>
                      <td className={`${tdMono} text-right`}>
                        {m.tipo === "Retiro" ? "−" : "+"}{u(m.cantidad, unidad(m.insumoId))}
                        {m.tipo === "Retiro" && m.devuelto > 0 && <div className="text-[10.5px] text-terminado-text">devuelto {u(m.devuelto, unidad(m.insumoId))}</div>}
                      </td>
                      <td className={tdMono}>{m.alloc.map((a) => a.codigo).join(", ")}</td>
                      <td className={td}>{m.destino}</td>
                      <td className={`${td} text-text-secondary`}>{m.usuario}</td>
                    </tr>
                  ))}
                </Table>
                <Pager page={page} total={filtered.length} size={SIZE} onPage={setPage} noun="movimientos" />
              </>
            )}
          </Panel>
        )}
      </div>
    </PageShell>
  );
}
