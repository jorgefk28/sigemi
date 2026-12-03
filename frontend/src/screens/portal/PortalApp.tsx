import { useState, type FormEvent } from 'react';
import { ApiError } from '../../api/http';
import { descargarInforme, validarAcceso, type SesionPortal } from '../../api/portal';
import { Banner, Btn, Field, type Tone } from '../components/ui';

/**
 * DIAG-U07 · Portal público de resultados (feature 08, S4 — UCE-DIAG-05,
 * RF-08, RNF-03).
 *
 * The patient is anonymous (ACT-04): this screen mounts outside the
 * `AuthProvider` (decision A10) and never touches a session. RNF-03 fixes the
 * mobile-first constraints materialized below: one column, inputs of at least
 * 16 px so iOS does not zoom on focus, visible labels and a full-width primary
 * action.
 */

/** Fixed copy of the contract (S4): the only `403` that ends the flow. */
const CODIGO_UTILIZADO = 'El código ya fue utilizado.';

/** Fixed copy of the screen specification: post-download notice (paso 9). */
const AVISO_POST_DESCARGA = 'Su informe fue descargado. El código ya no es válido.';

/**
 * Input scale of the portal. Same conventions as the back-office `inputCls`
 * with the RNF-03 differences: taller touch target and 16 px type.
 */
const inputPortal =
  'h-11 w-full rounded border border-border bg-surface px-3 text-[16px] text-text-primary outline-none focus:border-accent focus:ring-2 focus:ring-[#bfdbfe]';

const tarjeta =
  'rounded-md border border-border-light bg-surface p-6 shadow-[0_2px_12px_rgba(17,24,39,0.06)]';

type Fase =
  | { vista: 'ingreso' }
  | { vista: 'disponible'; sesion: SesionPortal }
  | { vista: 'aviso'; mensaje: string; tono: Tone };

interface ErroresCampos {
  dni?: string;
  codigo?: string;
}

export function PortalApp() {
  const [fase, setFase] = useState<Fase>({ vista: 'ingreso' });
  const [dni, setDni] = useState('');
  const [codigo, setCodigo] = useState('');
  const [erroresCampos, setErroresCampos] = useState<ErroresCampos>({});
  const [errorGeneral, setErrorGeneral] = useState<string | null>(null);
  const [errorDescarga, setErrorDescarga] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const [bajando, setBajando] = useState(false);
  const [descargado, setDescargado] = useState(false);

  /**
   * UCE-DIAG-05 pasos 3-5: validate the pair and open the temporary download
   * session. The backend owns the format rules, so its `400` messages are
   * shown verbatim under the offending field.
   */
  async function ingresar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (enviando) {
      return;
    }
    setErrorGeneral(null);
    setErroresCampos({});
    setEnviando(true);
    try {
      const sesion = await validarAcceso(dni.trim(), codigo.trim());
      setDescargado(false);
      setFase({ vista: 'disponible', sesion });
    } catch (error) {
      if (!(error instanceof ApiError)) {
        setErrorGeneral('Error inesperado');
      } else if (error.status === 410 || error.status === 423 || error.message === CODIGO_UTILIZADO) {
        // UCE-DIAG-05 paso 4, excepciones: used, expired and blocked all end
        // the flow; only the generic «datos no son correctos» allows re-entry.
        setFase({
          vista: 'aviso',
          mensaje: error.message,
          tono: error.status === 410 ? 'amber' : 'red',
        });
      } else if (error.campo === 'dni') {
        setErroresCampos({ dni: error.message });
      } else if (error.campo === 'codigo') {
        setErroresCampos({ codigo: error.message });
      } else {
        setErrorGeneral(error.message);
      }
    } finally {
      setEnviando(false);
    }
  }

  /**
   * UCE-DIAG-05 pasos 7-9. The PDF travels as bytes and the browser download
   * is triggered from an object URL, because a bare link could never surface
   * the `403` of a dead download session — this path can and sends the
   * patient back to the form with the contract message.
   */
  async function descargar() {
    if (fase.vista !== 'disponible' || bajando) {
      return;
    }
    setBajando(true);
    setErrorDescarga(null);
    try {
      const blob = await descargarInforme(fase.sesion.token);
      const url = URL.createObjectURL(blob);
      const ancla = document.createElement('a');
      ancla.href = url;
      // Filename fixed by the contract's Content-Disposition.
      ancla.download = 'informe-resultados.pdf';
      ancla.click();
      URL.revokeObjectURL(url);
      // Paso 9: the code is consumed, so the notice replaces the button.
      setDescargado(true);
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        setErroresCampos({});
        setErrorGeneral(error.message);
        setFase({ vista: 'ingreso' });
      } else {
        setErrorDescarga(error instanceof ApiError ? error.message : 'Error inesperado');
      }
    } finally {
      setBajando(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col bg-bg px-4 font-sans">
      <main className="mx-auto flex w-full max-w-[420px] flex-1 flex-col justify-center py-10">
        <div className="mb-7 flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-[5px] bg-accent text-[15px] font-bold tracking-[-0.5px] text-white">
            S
          </div>
          <div>
            <div className="text-[15px] font-bold tracking-[0.03em] text-text-primary">SIGEMI</div>
            <div className="mt-0.5 text-[10.5px] text-text-muted">Lab. Micología · UNaM</div>
          </div>
        </div>

        {fase.vista === 'ingreso' && (
          <form onSubmit={ingresar} aria-label="Descargar resultados" className={tarjeta}>
            <h1 className="m-0 mb-1 text-[15px] font-bold text-text-primary">Resultados de análisis</h1>
            <p className="m-0 mb-5 text-[12px] text-text-secondary">
              Ingrese su DNI y el código de acceso que recibió por WhatsApp.
            </p>

            <div className="mb-4">
              <Field label="DNI" error={erroresCampos.dni}>
                <input
                  name="dni"
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  className={inputPortal}
                  value={dni}
                  onChange={(event) => setDni(event.target.value)}
                />
              </Field>
            </div>

            <div className="mb-4">
              <Field label="Código de acceso" error={erroresCampos.codigo}>
                <input
                  name="codigo"
                  type="text"
                  autoCapitalize="characters"
                  autoCorrect="off"
                  spellCheck={false}
                  className={inputPortal}
                  value={codigo}
                  onChange={(event) => setCodigo(event.target.value)}
                />
              </Field>
            </div>

            {errorGeneral && (
              <div role="alert" className="mb-4 rounded border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#991b1b]">
                {errorGeneral}
              </div>
            )}

            <Btn
              type="submit"
              variant="primary"
              disabled={!dni.trim() || !codigo.trim() || enviando}
              className="h-11 w-full justify-center"
            >
              {enviando ? 'Ingresando…' : 'Ingresar'}
            </Btn>
          </form>
        )}

        {fase.vista === 'disponible' && (
          <section aria-label="Resultados disponibles" className={tarjeta}>
            <h1 className="m-0 mb-1 text-[15px] font-bold text-text-primary">Resultados disponibles</h1>
            <p className="m-0 mb-5 text-[12px] text-text-secondary">
              Su informe de resultados está listo para descargar.
            </p>

            <dl className="m-0 mb-5 flex flex-col gap-3">
              <div className="flex flex-col gap-0.5">
                <dt className="text-[10.5px] font-semibold tracking-[0.06em] text-text-muted uppercase">Paciente</dt>
                <dd className="m-0 text-[13px] font-medium text-text-primary">{fase.sesion.informe.paciente}</dd>
              </div>
              <div className="flex flex-col gap-0.5">
                <dt className="text-[10.5px] font-semibold tracking-[0.06em] text-text-muted uppercase">Tipo de análisis</dt>
                <dd className="m-0 text-[13px] font-medium text-text-primary">{fase.sesion.informe.tipo_analisis}</dd>
              </div>
            </dl>

            {errorDescarga && (
              <div role="alert" className="mb-4 rounded border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#991b1b]">
                {errorDescarga}
              </div>
            )}

            {descargado ? (
              <Banner tone="green">{AVISO_POST_DESCARGA}</Banner>
            ) : (
              <Btn
                type="button"
                variant="primary"
                disabled={bajando}
                onClick={descargar}
                className="h-11 w-full justify-center"
              >
                {bajando ? 'Descargando…' : 'Descargar'}
              </Btn>
            )}
          </section>
        )}

        {fase.vista === 'aviso' && (
          <section aria-label="Aviso" className={tarjeta}>
            <h1 className="m-0 mb-1 text-[15px] font-bold text-text-primary">Resultados de análisis</h1>
            <p className="m-0 mb-5 text-[12px] text-text-secondary">
              No se puede continuar con este código.
            </p>
            <Banner tone={fase.tono}>{fase.mensaje}</Banner>
          </section>
        )}
      </main>

      <footer className="mx-auto w-full max-w-[420px] pb-6">
        <p className="m-0 text-center text-[11px] text-text-muted">
          Laboratorio de Micología — UNaM
        </p>
      </footer>
    </div>
  );
}
