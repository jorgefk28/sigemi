/**
 * Navigation contract of the five agenda screens (REC-U01..U04, U10).
 *
 * The integrator owns `Workspace.tsx`; each screen reports where it wants to
 * go through this single callback. `pagina` covers the shell's own sidebar
 * (any other module); the rest are the agenda routes plus the two hops into
 * the patient form the specs demand (REC-U02 exc. paso 4 and REC-15 paso 6).
 */

export type AgendaDestino =
  | { pantalla: 'pagina'; page: string }
  | { pantalla: 'gestion' }
  | { pantalla: 'turno-nuevo' }
  | { pantalla: 'serie-nueva' }
  | { pantalla: 'reprogramar'; turnoId: string }
  | { pantalla: 'configuracion' }
  /** REC-U05 en modo alta (REC-16 exc. paso 4, vía REC-U02). */
  | { pantalla: 'paciente-alta'; dni: string }
  /** REC-U05 en modo completar (REC-15 paso 6, vía REC-U01). */
  | { pantalla: 'paciente-completar'; dni: string };

export type AgendaNav = (destino: AgendaDestino) => void;

/** Helper the screens use to wire `PageShell`'s sidebar callback. */
export const navPorPagina =
  (nav: AgendaNav) =>
  (page: string): void => {
    nav({ pantalla: 'pagina', page });
  };
