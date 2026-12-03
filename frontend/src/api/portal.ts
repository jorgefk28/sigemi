import { apiBlobRequest, apiRequest } from './http';

/**
 * Public results portal (feature 08, S4 — UCE-DIAG-05, RF-08).
 *
 * The patient is anonymous (ACT-04): every call goes out without a session
 * token, so the backend never receives a bearer header from this module.
 * Error bodies follow the repository shape `{"detail", "campo"}` and land as
 * `ApiError`, so a field-scoped `400` can be placed on its field and the
 * end-flow notices (`403` used, `410`, `423`) can end the flow with their exact
 * message.
 */

/** Report preview carried by a successful validation. */
export interface InformeDisponible {
  paciente: string;
  tipo_analisis: string;
  fecha_validacion: string;
  descargado: boolean;
}

/** Answer of `POST /portal/validar`: temporary download session plus preview. */
export interface SesionPortal {
  token: string;
  informe: InformeDisponible;
}

/**
 * Exchange DNI + access code for a temporary download session
 * (UCE-DIAG-05 pasos 3-5). Format rejections answer `400` with
 * `campo:"dni"|"codigo"`; a wrong pair answers the generic `403`.
 */
export function validarAcceso(dni: string, codigo: string): Promise<SesionPortal> {
  return apiRequest<SesionPortal>('/portal/validar', {
    method: 'POST',
    token: null,
    body: { dni, codigo },
  });
}

/**
 * Download the report PDF with the temporary session (UCE-DIAG-05 pasos 7-9).
 *
 * Returns the bytes instead of a link so the screen decides how to hand them
 * to the browser; a dead session answers `403` with the contract detail and
 * rejects like any other failure.
 */
export function descargarInforme(token: string): Promise<Blob> {
  return apiBlobRequest(`/portal/informe/${encodeURIComponent(token)}`, { token: null });
}
