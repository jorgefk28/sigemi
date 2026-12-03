import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { App } from '../../App';
import { jsonResponse, stubFetchRouter } from '../../test/fixtures';

/**
 * DIAG-U07 · Portal público de resultados (feature 08, S4 — UCE-DIAG-05,
 * RF-08, RNF-03).
 *
 * Every case drives the real application at `#/portal` (decision A10): the
 * anonymous portal mounts outside the `AuthProvider`, so no session call may
 * leave the browser while it is on screen (ACT-04: the patient has no
 * account). Error bodies are the fixed ones of the feature contract.
 */

const VALIDAR = '/api/v1/portal/validar';
const INFORME = '/api/v1/portal/informe/sesion-token-1';

const INFORME_DATOS = {
  paciente: 'Pereyra, Ana M.',
  tipo_analisis: 'Micosis ungueal',
  fecha_validacion: '2026-11-30T10:00:00',
  descargado: false,
};

/** jsdom implements neither half of the object-URL download pair. */
const crearObjectUrl = vi.fn(() => 'blob:informe-test');

beforeAll(() => {
  Object.defineProperty(URL, 'createObjectURL', {
    value: crearObjectUrl,
    configurable: true,
  });
  Object.defineProperty(URL, 'revokeObjectURL', {
    value: vi.fn(),
    configurable: true,
  });
});

/** Mount the application on the anonymous route (decision A10). */
function enPortal() {
  window.history.replaceState({}, '', '/#/portal');
}

/** Fill the two fields and press «Ingresar». */
async function ingresar(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText('DNI'), '30701122');
  await user.type(screen.getByLabelText('Código de acceso'), 'A2B4C6D8');
  await user.click(screen.getByRole('button', { name: 'Ingresar' }));
}

describe('ruta #/portal (A10)', () => {
  it('serves the anonymous portal and restores the login shell on any other hash', async () => {
    const fetchMock = stubFetchRouter({});
    enPortal();
    render(<App />);

    expect(await screen.findByLabelText('Código de acceso')).toBeInTheDocument();
    expect(screen.queryByLabelText('Correo electrónico')).not.toBeInTheDocument();
    // ACT-04: the patient has no credentials; no session restore may fire.
    expect(fetchMock).not.toHaveBeenCalled();

    window.location.hash = '#/';
    expect(await screen.findByLabelText('Correo electrónico')).toBeInTheDocument();
    expect(screen.queryByLabelText('Código de acceso')).not.toBeInTheDocument();
  });
});

describe('DIAG-U07 · ingreso (POST /portal/validar)', () => {
  it.each([
    ['dni', 'El DNI debe tener 7 u 8 dígitos', 'DNI'],
    ['codigo', 'El código debe tener 8 caracteres', 'Código de acceso'],
  ])('muestra el 400 del campo %s bajo su campo', async (campo, mensaje, etiqueta) => {
    stubFetchRouter({
      [VALIDAR]: jsonResponse({ detail: mensaje, campo }, 400),
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await user.type(screen.getByLabelText('DNI'), '123');
    await user.type(screen.getByLabelText('Código de acceso'), 'X');
    await user.click(screen.getByRole('button', { name: 'Ingresar' }));

    expect(await screen.findByText(mensaje)).toBeInTheDocument();
    // Inline under its own field, never as a generic banner. The label text
    // grows with the message, so the field is matched as a substring.
    expect(screen.getByLabelText(etiqueta, { exact: false }).closest('label')).toHaveTextContent(mensaje);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('DNI', { exact: false })).toBeEnabled();
  });

  it('muestra el 403 genérico y permite reingresar', async () => {
    let intentos = 0;
    stubFetchRouter({
      [VALIDAR]: () => {
        intentos += 1;
        return Promise.resolve(
          intentos === 1
            ? jsonResponse({ detail: 'Los datos ingresados no son correctos.' }, 403)
            : jsonResponse({ token: 'sesion-token-1', informe: INFORME_DATOS }),
        );
      },
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await user.type(screen.getByLabelText('DNI'), '30701122');
    await user.type(screen.getByLabelText('Código de acceso'), 'WRONGCOD');
    await user.click(screen.getByRole('button', { name: 'Ingresar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Los datos ingresados no son correctos.',
    );
    expect(screen.getByLabelText('DNI')).toBeEnabled();
    expect(screen.getByLabelText('Código de acceso')).toBeEnabled();

    // The exception says «permite reingresar»: the second try reaches the report.
    await user.clear(screen.getByLabelText('Código de acceso'));
    await user.type(screen.getByLabelText('Código de acceso'), 'A2B4C6D8');
    await user.click(screen.getByRole('button', { name: 'Ingresar' }));
    expect(await screen.findByText('Resultados disponibles')).toBeInTheDocument();
  });

  it.each([
    [403, { detail: 'El código ya fue utilizado.' }],
    [410, { detail: 'El código ha expirado. El laboratorio le enviará uno nuevo.' }],
    [423, { detail: 'Demasiados intentos fallidos. Intente nuevamente en unos minutos.' }],
  ])('finaliza el flujo con el aviso del estado %i', async (status, body) => {
    stubFetchRouter({
      [VALIDAR]: jsonResponse(body, status),
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await ingresar(user);

    expect(await screen.findByText(body.detail)).toBeInTheDocument();
    // End flow: no form left to retry with.
    expect(screen.queryByLabelText('DNI')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Código de acceso')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ingresar' })).not.toBeInTheDocument();
  });

  it('muestra el informe disponible tras validar', async () => {
    stubFetchRouter({
      [VALIDAR]: jsonResponse({ token: 'sesion-token-1', informe: INFORME_DATOS }),
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await ingresar(user);

    expect(await screen.findByText('Resultados disponibles')).toBeInTheDocument();
    expect(screen.getByText('Pereyra, Ana M.')).toBeInTheDocument();
    expect(screen.getByText('Micosis ungueal')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Descargar' })).toBeInTheDocument();
  });
});

describe('DIAG-U07 · descarga (GET /portal/informe/{token})', () => {
  it('descarga el PDF y muestra el aviso post-descarga', async () => {
    const fetchMock = stubFetchRouter({
      [VALIDAR]: jsonResponse({ token: 'sesion-token-1', informe: INFORME_DATOS }),
      [INFORME]: new Response(new Blob(['%PDF-1.4 informe'], { type: 'application/pdf' }), {
        status: 200,
        headers: {
          'Content-Type': 'application/pdf',
          'Content-Disposition': 'attachment; filename="informe-resultados.pdf"',
        },
      }),
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await ingresar(user);
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));

    expect(await screen.findByText('Su informe fue descargado. El código ya no es válido.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Descargar' })).not.toBeInTheDocument();
    expect(crearObjectUrl).toHaveBeenCalledTimes(1);

    // Anonymous download: the report request carries no session header.
    const informeCall = fetchMock.mock.calls.find(([url]) => url === INFORME);
    expect(informeCall).toBeDefined();
    const init = informeCall?.[1] as RequestInit | undefined;
    expect(new Headers(init?.headers).get('Authorization')).toBeNull();
  });

  it('vuelve al formulario cuando la sesión de descarga no es válida', async () => {
    stubFetchRouter({
      [VALIDAR]: jsonResponse({ token: 'sesion-token-1', informe: INFORME_DATOS }),
      [INFORME]: jsonResponse(
        { detail: 'La sesión de descarga no es válida o expiró. Ingrese nuevamente.' },
        403,
      ),
    });
    enPortal();
    const user = userEvent.setup();
    render(<App />);

    await ingresar(user);
    await user.click(await screen.findByRole('button', { name: 'Descargar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'La sesión de descarga no es válida o expiró. Ingrese nuevamente.',
    );
    expect(screen.getByLabelText('DNI')).toBeInTheDocument();
    expect(screen.getByLabelText('Código de acceso')).toBeInTheDocument();
  });
});
