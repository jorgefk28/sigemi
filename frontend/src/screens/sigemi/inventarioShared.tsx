import type { ReactNode } from "react";
import { Btn, Pill, inputCls, type Tone } from "../components/ui";
import { num } from "./core";
import type { Calc, Insumo } from "../../data/insumos";

/* ─── Piezas compartidas del módulo de inventario ────────── */

/** Cantidad numérica con la unidad a la derecha. */
export function Qty({ value, onChange, unit }: { value: string; onChange: (v: string) => void; unit: string }) {
  return (
    <div className="relative">
      <input
        className={`${inputCls} pr-20 text-right font-mono`}
        inputMode="numeric"
        value={value}
        onChange={(e) => onChange(e.target.value.replace(/\D/g, ""))}
      />
      <span className="absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] text-text-muted">{unit}</span>
    </div>
  );
}

export function ModalFooter({ onCancel, onOk, label, danger }: { onCancel: () => void; onOk: () => void; label: string; danger?: boolean }) {
  return (
    <div className="flex w-full justify-between">
      <Btn onClick={onCancel}>Cancelar</Btn>
      {danger ? (
        <button className="h-8 cursor-pointer rounded border-none bg-[#dc2626] px-3.5 text-[12.5px] font-semibold text-white hover:bg-[#b91c1c]" onClick={onOk}>{label}</button>
      ) : (
        <Btn variant="primary" onClick={onOk}>{label}</Btn>
      )}
    </div>
  );
}

/* Barra fija inferior con las acciones principales, solo en móvil */
export function MobileBar({ children }: { children: ReactNode }) {
  return (
    <div className="fixed inset-x-0 bottom-0 z-40 flex gap-2 border-t border-border-light bg-surface px-3 pt-2.5 pb-[max(10px,env(safe-area-inset-bottom))] shadow-[0_-6px_20px_rgba(0,0,0,0.08)] md:hidden [&>*]:flex-1 [&_button]:h-11 [&_button]:w-full [&_button]:justify-center [&_button]:text-[13.5px]">
      {children}
    </div>
  );
}

/** Badges de estado del insumo (§5.8: derivados por fechas y cantidades). */
export function StockBadges({ i, c }: { i: Insumo; c: Calc }) {
  if (!i.activo) return <Pill tone="gray">○ Inactivo</Pill>;
  const b: [Tone, string][] = [];
  if (c.sinLotes) b.push(["amber", "⚠ Revisar"]);
  if (c.agotado && !c.sinLotes) b.push(["red", "✕ Agotado"]);
  if (c.bajo) b.push(["amber", "▼ Bajo umbral"]);
  if (c.vencido) b.push(["red", "✕ Vencido"]);
  if (c.vence) b.push(["orange", "◷ Próximo a vencer"]);
  if (!b.length) b.push(["green", "✓ Normal"]);
  return (
    <div className="flex flex-wrap gap-1">
      {b.map(([t, l]) => <Pill key={l} tone={t}>{l}</Pill>)}
    </div>
  );
}

/** Mensaje de error de una escritura, con el campo si el backend lo indicó. */
export function FalloApi({ fallo }: { fallo: { mensaje: string; campo?: string } | null }) {
  if (!fallo) return null;
  return (
    <div role="alert" className="rounded border border-[#fca5a5] bg-[#fef2f2] px-3 py-2 text-[12.5px] text-[#991b1b]">
      {fallo.mensaje}
      {fallo.campo && <span className="block text-[11px] text-[#b91c1c]">Campo: {fallo.campo}</span>}
    </div>
  );
}

/** Ayuda para presentar los umbrales con unidad. */
export const um = (n: number, un: string) => `${num(n)} ${un}`;
