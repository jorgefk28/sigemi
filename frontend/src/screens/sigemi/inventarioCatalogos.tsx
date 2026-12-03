import { useState } from "react";
import { PageShell, Panel, Btn, Pill, Modal, Table, tr, td, tdMono, inputCls, Field } from "../components/ui";
import { NoAccess, Pager, useRol, toast } from "./core";
import { cambiarEstadoCategoria, cambiarEstadoInsumo, cambiarEstadoUbicacion, guardarCategoria, guardarUbicacion, invStore, u, calc, type Cat, type Insumo, type Ubi } from "../../data/insumos";
import { mensajeDeError } from "../../data/pacientes";
import { FalloApi, ModalFooter } from "./inventarioShared";
import { ApiError } from "../../api/http";

type Nav = (p: string, params?: Record<string, unknown>) => void;

/* ─── LAB-U03 · Catálogo de insumos (UCE-LAB-06) ─────────── */

export function CatalogoInsumos({
  onNavigate,
  onBack,
  onEditar,
  onCategorias,
  onUbicaciones,
}: {
  onNavigate: Nav;
  onBack: () => void;
  onEditar: (insumo?: Insumo) => void;
  onCategorias: () => void;
  onUbicaciones: () => void;
}) {
  const rol = useRol();
  const { insumos } = invStore.use();
  const [page, setPage] = useState(1);
  const [baja, setBaja] = useState<Insumo | null>(null);
  const PAGE = 10;
  if (rol !== "Administrador")
    return <PageShell activePage="Insumos y Stock" onNavigate={onNavigate} section="Insumos y Stock" title="Catálogo de insumos"><NoAccess onNavigate={onNavigate} /></PageShell>;
  return (
    <PageShell
      activePage="Insumos y Stock"
      onNavigate={onNavigate}
      section="Insumos y Stock"
      title="Catálogo de insumos"
      actions={<><Btn onClick={onBack}>← Volver</Btn><Btn onClick={onCategorias}>Categorías</Btn><Btn onClick={onUbicaciones}>Ubicaciones</Btn><Btn variant="primary" onClick={() => onEditar()}>+ Nuevo insumo</Btn></>}
    >
      <div className="flex flex-col gap-3">
        <Panel flush>
          <Table head={["Nombre", "Unidad", "Categoría", "Ubicación", "Estado", ""]}>
            {insumos.slice((page - 1) * PAGE, page * PAGE).map((i) => (
              <tr key={i.id} className={`${tr} h-11`}>
                <td className={`${td} font-semibold`}>{i.nombre}</td>
                <td className={td}>{i.unidad}</td>
                <td className={td}>{i.categoria}</td>
                <td className={td}>{i.ubicacion}</td>
                <td className={td}>{i.activo ? <Pill tone="green">✓ Activo</Pill> : <Pill tone="gray">○ Inactivo</Pill>}</td>
                <td className={`${td} text-right`}>
                  <div className="flex justify-end gap-1.5">
                    <Btn className="!h-7 !px-2.5" onClick={() => onEditar(i)}>✏ Editar</Btn>
                    {i.activo
                      ? <Btn variant="danger" className="!h-7 !px-2.5" onClick={() => setBaja(i)}>⏻ Desactivar</Btn>
                      : <Btn className="!h-7 !px-2.5" onClick={() => cambiarEstadoInsumo(i, true).then(() => toast(`${i.nombre} reactivado`))}>Reactivar</Btn>}
                  </div>
                </td>
              </tr>
            ))}
          </Table>
          <Pager page={page} total={insumos.length} size={PAGE} onPage={setPage} noun="insumos" />
        </Panel>
        <div className="text-[12px] text-text-muted">ℹ La baja es lógica: los insumos desactivados no admiten movimientos, pero su histórico se conserva. Gestione también las <button className="cursor-pointer border-none bg-transparent p-0 font-semibold text-accent hover:underline" onClick={onCategorias}>categorías</button> y las <button className="cursor-pointer border-none bg-transparent p-0 font-semibold text-accent hover:underline" onClick={onUbicaciones}>ubicaciones</button>.</div>
      </div>
      {baja && <ConfirmarBajaInsumo insumo={baja} onClose={() => setBaja(null)} />}
    </PageShell>
  );
}

/** Confirmación de baja lógica, compartida por LAB-U03 y LAB-U02. */
export function ConfirmarBajaInsumo({ insumo, onClose }: { insumo: Insumo; onClose: () => void }) {
  const c = calc(insumo);
  const [enviando, setEnviando] = useState(false);
  const desactivar = async () => {
    setEnviando(true);
    try {
      await cambiarEstadoInsumo(insumo, false);
      toast(`${insumo.nombre} desactivado`, "gray");
      onClose();
    } catch (e) {
      toast(mensajeDeError(e), "red");
    } finally {
      setEnviando(false);
    }
  };  return (
    <Modal title="Desactivar insumo" onClose={onClose} footer={<ModalFooter danger onCancel={onClose} onOk={desactivar} label={enviando ? "Desactivando…" : "Desactivar"} />}>
      <div className="flex flex-col gap-3 text-[13px]">
        <p className="m-0">¿Desactivar <strong>{insumo.nombre}</strong>?</p>
        {c.stock > 0 && <BannerStock insumo={insumo} stock={c.stock} />}
        <p className="m-0 text-text-secondary">No admitirá ingresos, retiros ni devoluciones. Sus movimientos históricos se conservan (baja lógica, UCE-LAB-06).</p>
      </div>
    </Modal>
  );
}

function BannerStock({ insumo, stock }: { insumo: Insumo; stock: number }) {
  return (
    <div className="rounded border border-[#fde68a] bg-[#fffbeb] px-3 py-2 text-[12.5px] text-[#92400e]">
      ⚠ El insumo tiene {u(stock, insumo.unidad)} en stock. Quedará inmovilizado hasta su reactivación.
    </div>
  );
}

/* ─── LAB-U10 / LAB-U11 · Categorías y ubicaciones (UCE-LAB-12 · RF-17) ── */

type KindCat = "categoría" | "ubicación";

export function CatalogosSimples({
  kind,
  onNavigate,
  onBack,
}: {
  kind: "categorias" | "ubicaciones";
  onNavigate: Nav;
  onBack: () => void;
}) {
  const rol = useRol();
  const s = invStore.use();
  const esCat = kind === "categorias";
  const label: KindCat = esCat ? "categoría" : "ubicación";
  const titulo = esCat ? "Categorías de insumos" : "Ubicaciones de almacenamiento";
  const lista: (Cat | Ubi)[] = esCat ? s.categorias : s.ubicaciones;
  const [form, setForm] = useState<{ item?: Cat | Ubi } | null>(null);
  const [fallo, setFallo] = useState<{ mensaje: string; campo?: string } | null>(null);
  if (rol !== "Administrador")
    return <PageShell activePage="Insumos y Stock" onNavigate={onNavigate} section="Insumos y Stock" title={titulo}><NoAccess onNavigate={onNavigate} /></PageShell>;

  const toggle = async (item: Cat | Ubi, activo: boolean) => {
    try {
      if (esCat) await cambiarEstadoCategoria(item as Cat, activo);
      else await cambiarEstadoUbicacion(item as Ubi, activo);
      toast(
        `"${item.nombre}" ${activo ? "reactivada" : "desactivada"}. ${activo ? "" : esCat ? "Los insumos asociados se conservan." : "Las referencias históricas se conservan."}`,
        activo ? "green" : "gray",
      );
    } catch (e) {
      toast(mensajeDeError(e), "red");
    }
  };

  return (
    <PageShell
      activePage="Insumos y Stock"
      onNavigate={onNavigate}
      section="Insumos y Stock"
      title={titulo}
      actions={<><Btn onClick={onBack}>← Volver</Btn><Btn variant="primary" onClick={() => { setFallo(null); setForm({}); }}>+ Nueva {label}</Btn></>}
    >
      <div className="flex flex-col gap-3">
        <Panel flush>
          <Table head={["Nombre", "Descripción", <span className="block text-right">Insumos</span>, "Estado", ""]}>
            {lista.map((c) => {
              const count = s.insumos.filter((i) => (esCat ? i.categoria : i.ubicacion) === c.nombre).length;
              return (
                <tr key={c.id} className={`${tr} h-11`}>
                  <td className={`${td} font-semibold`}>{c.nombre}</td>
                  <td className={`${td} text-text-secondary`}>{c.descripcion || "—"}</td>
                  <td className={`${tdMono} text-right`}>{count}</td>
                  <td className={td}>{c.activo ? <Pill tone="green">✓ Activa</Pill> : <Pill tone="gray">○ Inactiva</Pill>}</td>
                  <td className={`${td} text-right`}>
                    <div className="flex justify-end gap-1.5">
                      <Btn className="!h-7 !px-2.5" onClick={() => { setFallo(null); setForm({ item: c }); }}>✏ Editar</Btn>
                      <Btn variant={c.activo ? "danger" : "secondary"} className="!h-7 !px-2.5" onClick={() => toggle(c, !c.activo)}>{c.activo ? "⏻ Desactivar" : "Reactivar"}</Btn>
                    </div>
                  </td>
                </tr>
              );
            })}
          </Table>
        </Panel>
        <div className="text-[12px] text-text-muted">ℹ La baja es lógica{esCat ? " (UCE-LAB-12): la categoría deja de ofrecerse en nuevos insumos y los existentes se conservan" : ": la ubicación deja de ofrecerse y el histórico se conserva"}.</div>
      </div>
      {form && (
        <FormSimple
          kind={label}
          esCat={esCat}
          item={form.item}
          fallo={fallo}
          onClose={() => setForm(null)}
        />
      )}
    </PageShell>
  );
}

function FormSimple({
  kind,
  esCat,
  item,
  fallo,
  onClose,
}: {
  kind: KindCat;
  esCat: boolean;
  item?: Cat | Ubi;
  fallo: { mensaje: string; campo?: string } | null;
  onClose: () => void;
}) {
  const s = invStore.use();
  const [nombre, setNombre] = useState(item?.nombre ?? "");
  const [extra, setExtra] = useState(item?.descripcion ?? "");
  const [tried, setTried] = useState(false);
  const [enviando, setEnviando] = useState(false);
  const [errorApi, setErrorApi] = useState<{ mensaje: string; campo?: string } | null>(null);
  const lista = esCat ? s.categorias : s.ubicaciones;
  const dup = lista.some((x) => x.id !== item?.id && x.nombre.trim().toLowerCase() === nombre.trim().toLowerCase());
  const err = !nombre.trim()
    ? "Ingrese el nombre."
    : errorApi?.campo === "nombre"
      ? errorApi.mensaje
      : dup
        ? `Ya existe ${kind === "categoría" ? "una categoría" : "una ubicación"} con ese nombre.`
        : "";
  const save = async () => {
    setTried(true);
    setErrorApi(null);
    if (err) return;
    setEnviando(true);
    try {
      if (esCat) await guardarCategoria(nombre.trim(), extra.trim(), item as Cat | undefined);
      else await guardarUbicacion(nombre.trim(), extra.trim(), item as Ubi | undefined);
      toast("Cambios guardados");
      onClose();
    } catch (e) {
      setErrorApi(e instanceof ApiError ? { mensaje: e.message, campo: e.campo } : { mensaje: mensajeDeError(e) });
    } finally {
      setEnviando(false);
    }
  };
  return (
    <Modal
      title={`${item ? "Editar" : "Nueva"} ${kind}`}
      onClose={onClose}
      width={720}
      footer={<ModalFooter onCancel={onClose} onOk={save} label={enviando ? "Guardando…" : "Guardar"} />}
    >
      <div className="flex flex-col gap-4">
        {(fallo || errorApi) && <FalloApi fallo={errorApi ?? fallo} />}
        <Field label="Nombre" required error={tried ? err || undefined : undefined}>
          <input className={inputCls} value={nombre} onChange={(e) => setNombre(e.target.value)} />
        </Field>
        <Field label="Descripción" hint={esCat ? undefined : "Ej.: Estante, heladera (2-8 °C)…"}>
          <input className={inputCls} value={extra} onChange={(e) => setExtra(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}
