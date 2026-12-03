import { useEffect, useMemo, useState } from "react";
import { Modal, Field, Btn, Banner, Table, tr, td, tdMono, inputCls } from "../components/ui";
import { Drawer, Radio, toast, HOY, fmtDate, arToIso, isoToAr, num } from "./core";
import { mensajeDeError } from "../../data/pacientes";
import {
  ANALISIS_SEL,
  calc,
  cargarAnalisisDestino,
  fefo,
  invStore,
  loteVencido,
  registrarDevolucion,
  registrarIngreso,
  registrarRetiro,
  guardarInsumo,
  guardarUmbrales,
  u,
  type AnalisisDestino,
  type Insumo,
} from "../../data/insumos";
import { FalloApi, ModalFooter, Qty } from "./inventarioShared";
import { ApiError } from "../../api/http";

type Fallo = { mensaje: string; campo?: string } | null;

/** Traduce el rechazo del backend a `{mensaje, campo}` para el formulario. */
function falloDe(e: unknown): Fallo {
  if (e instanceof ApiError) return { mensaje: e.message, campo: e.campo };
  return { mensaje: mensajeDeError(e) };
}

/* ─── LAB-U04 · Formulario de insumo (UCE-LAB-06 paso 4) ─── */

export function InsumoForm({ insumo, onClose }: { insumo?: Insumo; onClose: () => void }) {
  const { categorias, ubicaciones, insumos, movs } = invStore.use();
  const [f, setF] = useState({
    nombre: insumo?.nombre ?? "",
    categoria: insumo?.categoria ?? "",
    unidad: insumo?.unidad ?? "g",
    ubicacion: insumo?.ubicacion ?? "",
    umbral: String(insumo?.umbral ?? 1),
    dias: String(insumo?.dias ?? 30),
    descripcion: insumo?.descripcion ?? "",
  });
  const [tried, setTried] = useState(false);
  const [fallo, setFallo] = useState<Fallo>(null);
  const [enviando, setEnviando] = useState(false);
  const dup = insumos.some((x) => x.id !== insumo?.id && x.nombre.trim().toLowerCase() === f.nombre.trim().toLowerCase());
  // «La coherencia de los datos» (paso 5): con lotes o movimientos la unidad
  // deja de editarse para no dejar cantidades históricas en otra magnitud.
  const conMovs = !!insumo && (insumo.lotes.length > 0 || movs.some((m) => m.insumoId === insumo.id));
  const errNombre = !f.nombre.trim()
    ? "Ingrese el nombre."
    : fallo?.campo === "nombre"
      ? fallo.mensaje
      : dup
        ? "Ya existe un insumo con ese nombre."
        : "";
  const err = {
    nombre: errNombre,
    categoria: !f.categoria ? "Seleccione la categoría." : "",
    ubicacion: !f.ubicacion ? "Seleccione la ubicación." : "",
  };
  const e = (k: keyof typeof err) => (tried ? err[k] || undefined : undefined);
  const save = async () => {
    setTried(true);
    setFallo(null);
    if (err.nombre || err.categoria || err.ubicacion) return;
    setEnviando(true);
    try {
      await guardarInsumo(
        {
          nombre: f.nombre.trim(),
          descripcion: f.descripcion,
          unidad: f.unidad,
          categoria: f.categoria,
          ubicacion: f.ubicacion,
          umbral: Number(f.umbral) || 1,
          dias: Number(f.dias) || 30,
        },
        insumo,
      );
      toast(insumo ? "Insumo actualizado" : "Insumo creado");
      onClose();
    } catch (error) {
      setFallo(falloDe(error));
    } finally {
      setEnviando(false);
    }
  };
  return (
    <Modal
      title={insumo ? `Editar insumo — ${insumo.nombre}` : "Nuevo insumo"}
      onClose={onClose}
      width={720}
      footer={<ModalFooter onCancel={onClose} onOk={save} label={enviando ? "Guardando…" : "Guardar"} />}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FalloApi fallo={fallo} />
        <div className="sm:col-span-2"><Field label="Nombre" required error={e("nombre")}><input className={inputCls} value={f.nombre} onChange={(x) => setF({ ...f, nombre: x.target.value })} /></Field></div>
        <Field label="Categoría" required error={e("categoria")}>
          <select className={inputCls} value={f.categoria} onChange={(x) => setF({ ...f, categoria: x.target.value })}>
            <option value="">Seleccionar…</option>
            {categorias.filter((c) => c.activo || c.nombre === insumo?.categoria).map((c) => <option key={c.id}>{c.nombre}</option>)}
          </select>
        </Field>
        <Field label="Unidad de medida" required hint={conMovs ? "No se puede cambiar: el insumo tiene movimientos." : undefined}>
          <select className={inputCls} disabled={conMovs} value={f.unidad} onChange={(x) => setF({ ...f, unidad: x.target.value })}>
            {["g", "ml", "unidades"].map((x) => <option key={x}>{x}</option>)}
          </select>
        </Field>
        <Field label="Ubicación habitual" required error={e("ubicacion")}>
          <select className={inputCls} value={f.ubicacion} onChange={(x) => setF({ ...f, ubicacion: x.target.value })}>
            <option value="">Seleccionar…</option>
            {ubicaciones.filter((c) => c.activo || c.nombre === insumo?.ubicacion).map((c) => <option key={c.id}>{c.nombre}</option>)}
          </select>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Umbral mínimo" hint={`en ${f.unidad} · por defecto 1`}>
            <input className={`${inputCls} text-right font-mono`} value={f.umbral} onChange={(x) => setF({ ...f, umbral: x.target.value.replace(/\D/g, "") })} />
          </Field>
          <Field label="Días alerta" hint="por defecto 30">
            <input className={`${inputCls} text-right font-mono`} value={f.dias} onChange={(x) => setF({ ...f, dias: x.target.value.replace(/\D/g, "") })} />
          </Field>
        </div>
        <div className="sm:col-span-2"><Field label="Descripción"><textarea className={`${inputCls} !h-16 py-2`} value={f.descripcion} onChange={(x) => setF({ ...f, descripcion: x.target.value })} /></Field></div>
      </div>
    </Modal>
  );
}

/* ─── LAB-U05 · Umbrales de alerta (UCE-LAB-08) ─────────── */

export function Umbrales({ id, onClose }: { id: string; onClose: () => void }) {
  const i = invStore.use().insumos.find((x) => x.id === id)!;
  const [min, setMin] = useState(String(i.umbral));
  const [dias, setDias] = useState(String(i.dias));
  const [tried, setTried] = useState(false);
  const [fallo, setFallo] = useState<Fallo>(null);
  const [enviando, setEnviando] = useState(false);
  const err = {
    min: !(Number(min) > 0) ? "Debe ser un número mayor a 0." : fallo?.campo === "umbral_minimo" ? fallo.mensaje : "",
    dias: !(Number(dias) > 0 && Number(dias) <= 365) ? "Ingrese entre 1 y 365 días." : fallo?.campo === "dias_alerta_vencimiento" ? fallo.mensaje : "",
  };
  const save = async () => {
    setTried(true);
    setFallo(null);
    if (err.min || err.dias) return;
    setEnviando(true);
    try {
      await guardarUmbrales(i, Number(min), Number(dias));
      toast("Umbrales actualizados. Las alertas se recalcularon.");
      onClose();
    } catch (error) {
      setFallo(falloDe(error));
    } finally {
      setEnviando(false);
    }
  };
  return (
    <Modal title={`Configurar umbrales — ${i.nombre}`} onClose={onClose} width={720} footer={<ModalFooter onCancel={onClose} onOk={save} label={enviando ? "Guardando…" : "Guardar cambios"} />}>
      <div className="flex flex-col gap-4">
        <FalloApi fallo={fallo} />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Stock mínimo de alerta" required error={tried ? err.min || undefined : undefined}><Qty value={min} onChange={setMin} unit={i.unidad} /></Field>
          <Field label="Días de anticipación de vencimiento" required error={tried ? err.dias || undefined : undefined}><Qty value={dias} onChange={setDias} unit="días" /></Field>
        </div>
        <Banner tone="blue">ℹ Valores por defecto: 1 unidad y 30 días.<br />ℹ El Panel de Control mostrará alertas cuando el stock esté por debajo del mínimo o un lote esté por vencer.</Banner>
      </div>
    </Modal>
  );
}

/* ─── LAB-U06 · Registrar ingreso (UCE-LAB-01) ──────────── */

export function Ingreso({ preId, onClose, onDone, onCrearInsumo }: { preId?: string; onClose: () => void; onDone: (id: string) => void; onCrearInsumo: () => void }) {
  const { insumos, ubicaciones } = invStore.use();
  const [f, setF] = useState({ id: preId ?? "", lote: "", vence: "", cant: "", ubi: insumos.find((i) => i.id === preId)?.ubicacion ?? "" });
  const [tried, setTried] = useState(false);
  const [fallo, setFallo] = useState<Fallo>(null);
  const [enviando, setEnviando] = useState(false);
  const sel = insumos.find((i) => i.id === f.id);
  const hoyIso = arToIso(fmtDate(HOY));
  const existente = sel?.lotes.find((l) => l.codigo.toLowerCase() === f.lote.trim().toLowerCase());
  const sumaLote = !!existente && !!f.vence && arToIso(existente.vence) === f.vence;
  const err = {
    id: !f.id ? "Seleccione un insumo." : "",
    lote: !f.lote.trim()
      ? "Ingrese el número de lote."
      : existente && !sumaLote
        ? "Ya existe un lote con ese número para este insumo con otro vencimiento."
        : fallo?.campo === "numero_lote"
          ? fallo.mensaje
          : "",
    vence: !f.vence ? "Ingrese la fecha de vencimiento." : f.vence <= hoyIso ? "El vencimiento debe ser posterior a la fecha de ingreso." : "",
    cant: !(Number(f.cant) > 0) ? "La cantidad debe ser mayor a 0." : fallo?.campo === "cantidad" ? fallo.mensaje : "",
    ubi: !f.ubi ? "Seleccione la ubicación." : "",
  };
  const e = (k: keyof typeof err) => (tried ? err[k] || undefined : undefined);
  const submit = async () => {
    setTried(true);
    setFallo(null);
    if (Object.values(err).some(Boolean) || !sel) return;
    setEnviando(true);
    try {
      await registrarIngreso({
        insumo: sel,
        numeroLote: f.lote.trim(),
        vence: isoToAr(f.vence),
        cantidad: Number(f.cant),
        ubicacion: f.ubi,
      });
      toast(`Ingreso registrado: +${u(Number(f.cant), sel.unidad)} de ${sel.nombre}`);
      onDone(sel.id);
    } catch (error) {
      setFallo(falloDe(error));
    } finally {
      setEnviando(false);
    }
  };
  return (
    <Drawer
      title="Registrar ingreso de insumo"
      subtitle="UC–LAB-01 · Cada ingreso crea un lote"
      onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" disabled={enviando} onClick={submit}>{enviando ? "Registrando…" : "Registrar ingreso →"}</Btn></>}
    >
      <div className="flex flex-col gap-4">
        <FalloApi fallo={fallo} />
        <Field label="Insumo" required error={e("id")} hint={sel ? `→ ${sel.nombre} — ${sel.categoria} — ${sel.unidad}` : "Solo se listan insumos activos."}>
          <select className={inputCls} value={f.id} onChange={(ev) => { const i = insumos.find((x) => x.id === ev.target.value); if (i) setF({ ...f, id: i.id, ubi: i.ubicacion }); else if (ev.target.value === "__nuevo__") onCrearInsumo(); }}>
            <option value="">Buscar / seleccionar…</option>
            {insumos.filter((i) => i.activo).map((i) => <option key={i.id} value={i.id}>{i.nombre}</option>)}
            <option value="__nuevo__">＋ Crear insumo nuevo…</option>
          </select>
        </Field>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="N° de lote" required error={e("lote")}><input className={inputCls} value={f.lote} onChange={(ev) => setF({ ...f, lote: ev.target.value })} placeholder="Ej.: AS-2410" /></Field>
          <Field label="Fecha de vencimiento" required error={e("vence")} hint="La fecha de ingreso se registra automáticamente (hoy).">
            <input type="date" className={inputCls} value={f.vence} onChange={(ev) => setF({ ...f, vence: ev.target.value })} />
          </Field>
          <Field label="Cantidad" required error={e("cant")}><Qty value={f.cant} onChange={(v) => setF({ ...f, cant: v })} unit={sel?.unidad ?? "—"} /></Field>
          <Field label="Ubicación de almacenamiento" required error={e("ubi")}>
            <select className={inputCls} value={f.ubi} onChange={(ev) => setF({ ...f, ubi: ev.target.value })}>
              <option value="">Seleccionar…</option>
              {ubicaciones.filter((x) => x.activo).map((x) => <option key={x.id}>{x.nombre}</option>)}
            </select>
          </Field>
        </div>
        {sumaLote && (
          <Banner tone="blue">ℹ El lote {f.lote.trim()} ya existe con el mismo vencimiento: la cantidad se sumará al lote existente.</Banner>
        )}
        {sel && Number(f.cant) > 0 && !err.cant && (
          <Banner tone="blue">ℹ El stock del insumo se incrementará al confirmar: {u(calc(sel).stock, sel.unidad)} → {u(calc(sel).stock + Number(f.cant), sel.unidad)}</Banner>
        )}
      </div>
    </Drawer>
  );
}

/* ─── LAB-U07 · Registrar retiro (UCE-LAB-02, FEFO, A3) ─── */

export function Retiro({ preId, onClose, onDone }: { preId?: string; onClose: () => void; onDone: (id: string) => void }) {
  const { insumos, ubicaciones } = invStore.use();
  const pre = insumos.find((i) => i.id === preId);
  const [f, setF] = useState({
    id: preId ?? "",
    // Desde una ficha, el lote sugerido por FEFO queda preseleccionado (RF-18).
    loteId: pre ? (fefo(pre.lotes)[0]?.id ?? "") : "",
    cant: "",
    destino: "Análisis" as "Análisis" | "Práctica",
    analisis: "",
    ubi: pre?.ubicacion ?? "",
  });
  const [tried, setTried] = useState(false);
  const [fallo, setFallo] = useState<Fallo>(null);
  const [enviando, setEnviando] = useState(false);
  const [analisis, setAnalisis] = useState<AnalisisDestino[]>(ANALISIS_SEL);
  useEffect(() => {
    cargarAnalisisDestino().then(setAnalisis).catch(() => undefined);
  }, []);
  const sel = insumos.find((i) => i.id === f.id);
  const c = sel ? calc(sel) : null;
  // D2b: un lote vencido no es seleccionable para retiro. A3: un único lote.
  const lotes = useMemo(() => (sel ? fefo(sel.lotes) : []), [sel]);
  const lote = lotes.find((l) => l.id === f.loteId) ?? null;
  const cant = Number(f.cant) || 0;
  const an = analisis.find((a) => a.id === f.analisis);
  const err = {
    id: !f.id ? "Seleccione un insumo." : "",
    lote: !f.loteId ? "Seleccione el lote." : "",
    cant: !(cant > 0)
      ? "La cantidad debe ser mayor a 0."
      : lote && cant > lote.actual
        ? `La cantidad supera el stock del lote seleccionado (${u(lote.actual, sel!.unidad)}).`
        : fallo?.campo === "cantidad"
          ? fallo.mensaje
          : "",
    dest: f.destino === "Análisis" ? (!f.analisis ? "Seleccione el análisis asociado." : "") : "",
    ubi: !f.ubi ? "Seleccione la ubicación de origen." : "",
  };
  const e = (k: keyof typeof err) => (tried || (k === "cant" && cant > 0) ? err[k] || undefined : undefined);
  const submit = async () => {
    setTried(true);
    setFallo(null);
    if (Object.values(err).some(Boolean) || !sel || !lote || !c) return;
    setEnviando(true);
    const destino = f.destino === "Análisis" ? (an ? `${an.id} — ${an.tipo}` : f.analisis) : "Práctica educativa";
    try {
      await registrarRetiro({
        insumo: sel,
        lote,
        cantidad: cant,
        analisisId: f.destino === "Análisis" ? f.analisis : null,
        destino,
        practica: f.destino === "Práctica",
        ubicacion: f.ubi,
      });
      toast(`Retiro registrado: −${u(cant, sel.unidad)} de ${sel.nombre}`);
      const nuevo = (c?.stock ?? 0) - cant;
      if (nuevo <= sel.umbral) {
        toast(`${sel.nombre} quedó ${nuevo === 0 ? "agotado" : "bajo el umbral"} (${u(nuevo, sel.unidad)})`, "amber");
      }
      onDone(sel.id);
    } catch (error) {
      setFallo(falloDe(error));
    } finally {
      setEnviando(false);
    }
  };
  return (
    <Drawer
      title="Registrar retiro de insumo"
      subtitle="UC–LAB-02 · Consumo trazable por análisis o práctica"
      onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" disabled={enviando} onClick={submit}>{enviando ? "Registrando…" : "Registrar retiro →"}</Btn></>}
    >
      <div className="flex flex-col gap-4">
        <FalloApi fallo={fallo} />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-[1fr_200px]">
          <Field label="Insumo" required error={e("id")}>
            <select className={inputCls} value={f.id} onChange={(ev) => { const i = insumos.find((x) => x.id === ev.target.value); const l = i ? fefo(i.lotes)[0] : undefined; setF({ ...f, id: ev.target.value, loteId: l?.id ?? "", ubi: i?.ubicacion ?? f.ubi }); }}>
              <option value="">Seleccionar…</option>
              {insumos.filter((i) => i.activo && calc(i).disponible > 0).map((i) => <option key={i.id} value={i.id}>{i.nombre} — {u(calc(i).disponible, i.unidad)} disponibles</option>)}
            </select>
          </Field>
          <Field label="Cantidad" required error={e("cant")} hint={lote ? `Máx. ${u(lote.actual, sel!.unidad)} en el lote` : undefined}>
            <Qty value={f.cant} onChange={(v) => setF({ ...f, cant: v })} unit={sel?.unidad ?? "—"} />
          </Field>
        </div>
        <Field label="Lote" required error={e("lote")} hint="Sugerido por FEFO: el vencimiento más próximo primero. Los lotes vencidos no están disponibles.">
          <select className={inputCls} value={f.loteId} onChange={(ev) => setF({ ...f, loteId: ev.target.value })}>
            <option value="">Seleccionar…</option>
            {lotes.map((l, idx) => <option key={l.id} value={l.id}>{idx === 0 ? "✓ sugerido · " : ""}{l.codigo} — vence {l.vence || "sin vencimiento"} — {num(l.actual)} {sel?.unidad}</option>)}
          </select>
        </Field>
        <Field label="Ubicación de origen" required error={e("ubi")}>
          <select className={inputCls} value={f.ubi} onChange={(ev) => setF({ ...f, ubi: ev.target.value })}>
            <option value="">Seleccionar…</option>
            {ubicaciones.filter((x) => x.activo || x.nombre === sel?.ubicacion).map((x) => <option key={x.id}>{x.nombre}</option>)}
          </select>
        </Field>
        <Field label="Destino" required>
          <div className="flex flex-wrap gap-x-5 gap-y-2 pt-1">
            <Radio checked={f.destino === "Análisis"} onChange={() => setF({ ...f, destino: "Análisis" })}>Análisis micológico</Radio>
            <Radio checked={f.destino === "Práctica"} onChange={() => setF({ ...f, destino: "Práctica" })}>Práctica educativa</Radio>
          </div>
        </Field>
        {f.destino === "Análisis" ? (
          <Field label="Análisis asociado" required error={e("dest")} hint={an ? `→ Paciente: ${an.paciente}` : undefined}>
            <select className={inputCls} value={f.analisis} onChange={(ev) => setF({ ...f, analisis: ev.target.value })}>
              <option value="">🔍 Buscar análisis…</option>
              {analisis.map((a) => <option key={a.id} value={a.id}>{a.id} — {a.tipo} — {a.paciente}</option>)}
            </select>
          </Field>
        ) : (
          <Banner tone="blue">ℹ El retiro queda asociado a una práctica educativa (destino registrado como «Práctica educativa»).</Banner>
        )}
        {sel && c && lote && cant > 0 && !err.cant && c.stock - cant <= sel.umbral && (
          <Banner tone="amber">⚠ Tras este retiro el stock quedará en {u(c.stock - cant, sel.unidad)}, por debajo del umbral ({u(sel.umbral, sel.unidad)}). Se generará una alerta en el Panel de Control.</Banner>
        )}
      </div>
    </Drawer>
  );
}

/* ─── LAB-U08 · Registrar devolución (UCE-LAB-09) ───────── */

export function Devolucion({ preId, onClose }: { preId: string; onClose: () => void }) {
  const { insumos, movs, ubicaciones } = invStore.use();
  const [id, setId] = useState(preId);
  const sel = insumos.find((i) => i.id === id)!;
  const retiros = movs.filter((m) => m.insumoId === id && m.tipo === "Retiro" && m.cantidad - m.devuelto > 0);
  const [rid, setRid] = useState(retiros[0]?.id ?? "");
  const ret = retiros.find((r) => r.id === rid);
  const max = ret ? ret.cantidad - ret.devuelto : 0;
  const [cant, setCant] = useState("");
  const [estado, setEstado] = useState<"Utilizable" | "Vencido">("Utilizable");
  const [ubi, setUbi] = useState(sel?.ubicacion ?? "");
  const [tried, setTried] = useState(false);
  const [fallo, setFallo] = useState<Fallo>(null);
  const [enviando, setEnviando] = useState(false);
  const n = Number(cant) || 0;
  const loteOrig = sel?.lotes.find((l) => l.codigo === ret?.alloc[0]?.codigo);
  const loteVenc = loteOrig ? loteVencido(loteOrig) : false;
  const err = {
    rid: !ret ? "Seleccione el retiro original." : "",
    cant: !(n > 0) ? "La cantidad debe ser mayor a 0." : n > max ? `No puede superar lo retirado pendiente (${u(max, sel!.unidad)}).` : fallo?.campo === "cantidad" ? fallo.mensaje : "",
    ubi: !ubi ? "Seleccione la ubicación." : "",
  };
  const e = (k: keyof typeof err) => (tried || (k === "cant" && n > 0) ? err[k] || undefined : undefined);
  const submit = async () => {
    setTried(true);
    setFallo(null);
    if (err.rid || err.cant || err.ubi || !ret || !sel) return;
    setEnviando(true);
    try {
      await registrarDevolucion({
        insumo: sel,
        retiro: ret,
        cantidad: n,
        ubicacion: ubi,
        vencido: loteVenc || estado === "Vencido",
      });
      toast(`Devolución registrada: ${u(n, sel.unidad)} de ${sel.nombre}`, "blue");
      onClose();
    } catch (error) {
      setFallo(falloDe(error));
    } finally {
      setEnviando(false);
    }
  };
  if (!sel) return null;
  return (
    <Drawer
      title="Registrar devolución"
      subtitle="UC–LAB-09 · Reversión total o parcial de un retiro"
      onClose={onClose}
      footer={<><Btn onClick={onClose}>Cancelar</Btn><Btn variant="primary" disabled={enviando} onClick={submit}>{enviando ? "Registrando…" : "Registrar devolución →"}</Btn></>}
    >
      <div className="flex flex-col gap-4">
        <FalloApi fallo={fallo} />
        <Field label="Insumo" required>
          <select className={inputCls} value={id} onChange={(ev) => { setId(ev.target.value); setRid(""); }}>
            {insumos.filter((i) => i.activo).map((i) => <option key={i.id} value={i.id}>{i.nombre}</option>)}
          </select>
        </Field>
        <Field label="Retiro original" required error={e("rid")}>
          {retiros.length === 0 ? (
            <Banner tone="gray">No hay retiros con saldo pendiente de devolución para este insumo.</Banner>
          ) : (
            <div className="overflow-hidden rounded border border-border-light">
              <Table head={["", "Fecha", <span className="block text-right">Cantidad</span>, "Destino", <span className="block text-right">Pendiente</span>]}>
                {retiros.map((r) => (
                  <tr key={r.id} className={`${tr} cursor-pointer ${rid === r.id ? "bg-[#eff6ff]" : ""}`} onClick={() => setRid(r.id)}>
                    <td className={`${td} w-8`}><input type="radio" checked={rid === r.id} readOnly className="accent-accent" /></td>
                    <td className={tdMono}>{r.fecha}</td>
                    <td className={`${tdMono} text-right`}>{u(r.cantidad, sel.unidad)}</td>
                    <td className={td}>{r.destino}</td>
                    <td className={`${tdMono} text-right`}>{u(r.cantidad - r.devuelto, sel.unidad)}</td>
                  </tr>
                ))}
              </Table>
            </div>
          )}
        </Field>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Field label="Cantidad a devolver" required error={e("cant")} hint={ret ? `Máx. ${u(max, sel.unidad)}` : undefined}><Qty value={cant} onChange={setCant} unit={sel.unidad} /></Field>
          <Field label="Ubicación" required error={e("ubi")}>
            <select className={inputCls} value={ubi} onChange={(ev) => setUbi(ev.target.value)}>
              {ubicaciones.filter((x) => x.activo || x.nombre === sel.ubicacion).map((x) => <option key={x.id}>{x.nombre}</option>)}
            </select>
          </Field>
        </div>
        <Field label="Estado del insumo" required>
          <div className="flex flex-wrap gap-x-5 gap-y-2 pt-1">
            <Radio checked={estado === "Utilizable" && !loteVenc} onChange={() => setEstado("Utilizable")} >Utilizable</Radio>
            <Radio checked={estado === "Vencido" || loteVenc} onChange={() => setEstado("Vencido")}>Vencido</Radio>
          </div>
        </Field>
        <Banner tone="amber">⚠ {loteVenc ? `El lote ${loteOrig?.codigo} está vencido: ` : "Si el lote está vencido, "}la devolución se registra como «Vencido — no utilizable» y no queda disponible para retiro.</Banner>
      </div>
    </Drawer>
  );
}
