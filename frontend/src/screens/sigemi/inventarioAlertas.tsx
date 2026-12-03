import { useEffect, useState } from "react";
import { PageShell, Panel, Btn, Pill, Table, tr, td, tdMono } from "../components/ui";
import { EmptyBox, KpiCard, Skeleton, num } from "./core";
import { cargarAlertas, u, type Alerta } from "../../data/insumos";

type Nav = (p: string, params?: Record<string, unknown>) => void;

/**
 * LAB-U12 · Alertas de stock y vencimiento (UCE-LAB-17, S10 · RF-09).
 *
 * Lista las alertas que `GET /insumos/alertas` devuelve (o las derivadas del
 * dataset demo cuando el backend no contesta). Seleccionar una alerta navega al
 * detalle del insumo (pasos 4-5); el vacío es textual (excepción paso 2).
 */
export function AlertasInventario({
  onNavigate,
  onBack,
  onVerInsumo,
}: {
  onNavigate: Nav;
  onBack: () => void;
  onVerInsumo: (id: string) => void;
}) {
  const [alertas, setAlertas] = useState<Alerta[] | null>(null);
  const [fTipo, setFTipo] = useState<"" | Alerta["tipo"]>("");

  useEffect(() => {
    let vigente = true;
    cargarAlertas()
      .then((lista) => { if (vigente) setAlertas(lista); })
      .catch(() => { if (vigente) setAlertas([]); });
    return () => { vigente = false; };
  }, []);

  const filtradas = (alertas ?? []).filter((a) => !fTipo || a.tipo === fTipo);
  const kBajo = (alertas ?? []).filter((a) => a.tipo === "stock" && a.stock > 0).length;
  const kAgotado = (alertas ?? []).filter((a) => a.tipo === "stock" && a.stock === 0).length;
  const kVence = (alertas ?? []).filter((a) => a.tipo === "vencimiento").length;

  return (
    <PageShell
      activePage="Insumos y Stock"
      onNavigate={onNavigate}
      section="Insumos y Stock"
      title="Alertas de stock y vencimiento"
      actions={<>
        <Btn onClick={onBack}>← Volver</Btn>
        <select className="h-8 rounded border border-border bg-surface px-2 text-[12.5px] text-text-primary outline-none focus:border-accent" value={fTipo} onChange={(e) => setFTipo(e.target.value as "" | Alerta["tipo"])}>
          <option value="">Tipo: todas</option>
          <option value="stock">Stock</option>
          <option value="vencimiento">Vencimiento</option>
        </select>
      </>}
    >
      <div className="flex flex-col gap-3 md:gap-4">
        <div className="grid grid-cols-3 gap-2 md:gap-3">
          <KpiCard label="Bajo mínimo" value={kBajo} sub="▼ sin agotar" tone="amber" active={fTipo === "stock"} onClick={() => setFTipo(fTipo === "stock" ? "" : "stock")} />
          <KpiCard label="Agotados" value={kAgotado} sub="✕ sin stock" tone="red" active={fTipo === "stock"} onClick={() => setFTipo(fTipo === "stock" ? "" : "stock")} />
          <KpiCard label="Por vencer" value={kVence} sub="◷ lotes en pre-vencimiento" tone="orange" active={fTipo === "vencimiento"} onClick={() => setFTipo(fTipo === "vencimiento" ? "" : "vencimiento")} />
        </div>
        <Panel flush>
          {alertas === null ? (
            <Skeleton rows={5} />
          ) : filtradas.length === 0 ? (
            <EmptyBox
              icon="✓"
              title="No hay alertas de stock o vencimiento"
              text={alertas.length > 0 && fTipo ? "No hay alertas del tipo seleccionado." : "Todo el stock está por encima del umbral y sin vencimientos próximos (RF-09)."}
              action={fTipo ? <Btn onClick={() => setFTipo("")}>Ver todas las alertas</Btn> : undefined}
            />
          ) : (
            <>
              <ul className="m-0 list-none divide-y divide-border-light p-0 md:hidden">
                {filtradas.map((a) => (
                  <li key={`${a.tipo}-${a.insumoId}-${a.lote ?? a.umbral}`} className="flex cursor-pointer flex-col gap-1 px-4 py-3 active:bg-bg" onClick={() => onVerInsumo(a.insumoId)}>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[14px] font-semibold text-text-primary">{a.insumo}</span>
                      <Pill tone={a.tone}>{a.motivo}</Pill>
                    </div>
                    <div className="flex items-end justify-between gap-3 text-[12px] text-text-secondary">
                      <span>{a.tipo === "vencimiento" ? <>Lote <span className="font-mono">{a.lote}</span> · vence <span className="font-mono">{a.vence}</span></> : <>Stock actual <span className="font-mono">{u(a.stock, a.unidad)}</span></>}</span>
                      <span>Ver detalle →</span>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="hidden md:block">
                <Table head={["Insumo", "Alerta", <span className="block text-right">Stock actual</span>, "Lote", "Vence", ""]}>
                  {filtradas.map((a) => (
                    <tr key={`${a.tipo}-${a.insumoId}-${a.lote ?? a.umbral}`} className={`${tr} h-11 cursor-pointer`} onClick={() => onVerInsumo(a.insumoId)}>
                      <td className={`${td} font-semibold`}>{a.insumo}</td>
                      <td className={td}><Pill tone={a.tone}>{a.motivo}</Pill></td>
                      <td className={`${tdMono} text-right`}>{u(a.stock, a.unidad)} <span className="text-[10.5px] font-normal text-text-muted">/ mín. {num(a.umbral)}</span></td>
                      <td className={tdMono}>{a.lote ?? "—"}</td>
                      <td className={tdMono}>{a.vence ?? "—"}</td>
                      <td className={`${td} text-right text-accent`}>Ver detalle →</td>
                    </tr>
                  ))}
                </Table>
              </div>
              <div className="border-t border-border-light px-4 py-2.5 text-[12px] text-text-secondary">
                {filtradas.length} alerta{filtradas.length === 1 ? "" : "s"} · umbrales por insumo configurables en el detalle (UC–LAB-08)
              </div>
            </>
          )}
        </Panel>
      </div>
    </PageShell>
  );
}
