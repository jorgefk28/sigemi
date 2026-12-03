import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { DetalleAnalisisView } from './DetalleAnalisisView';
import type { AnalisisConEntrega } from './DetalleAnalisisView';
import { setSesion, ToastHost } from '../sigemi/core';
import { jsonResponse, stubFetchRouter } from '../../test/fixtures';

/**
 * DIAG-U02 · sección «Entrega del informe» (feature 08, S3 — UC-DIAG-12,
 * UCE-DIAG-04 postcondición, UCE-DIAG-05 postcondición).
 *
 * The delivery block is the optional `entrega` of `GET /analisis/{id}`;
 * «Reenviar OTP» calls `POST /analisis/{id}/reenviar-otp`. Frontend role
 * gating is presentation only: the backend keeps enforcing it.
 */

const VALIDADO: AnalisisConEntrega = {
  id: 'MIC-2026-0339',
  paciente: 'Pereyra, Ana M.',
  dni: '20.771.442',
  tipoMuestra: 'Piel',
  tipoAnalisis: 'Micosis profunda',
  estado: 'Terminado y validado',
  fechaIngreso: '11/09/2026',
  bioquimico: 'Fernández, R.',
};

const ENTREGA_GENERADA = {
  informe_generado: true,
  fecha_generacion: '2026-11-30T10:15:00',
  descargado: false,
  otp_vigente: true,
  otp_expiracion: '2026-12-07T10:15:00',
};

/** Roles del catálogo cerrado que el detalle distingue. */
function sesion(roles: string[]) {
  setSesion({ nombre: 'Ana', apellido: 'García', roles });
}

/** Mount the detail with a re-renderable row so a successful POST updates it. */
function Vista({ fila }: { fila: AnalisisConEntrega }) {
  const [actual, setActual] = useState(fila);
  return (
    <>
      <DetalleAnalisisView
        analisis={actual}
        onNavigate={() => undefined}
        onUpdateAnalisis={setActual}
      />
      <ToastHost />
    </>
  );
}

describe('DIAG-U02 · sección «Entrega del informe»', () => {
  it('conserva el detalle entregado y oculta la sección sin bloque entrega', () => {
    sesion(['bioquimico']);
    render(<Vista fila={VALIDADO} />);

    // PRESERVE: the delivered detail keeps rendering its own sections. The id
    // shows both in the shell title and in the header panel.
    expect(screen.getByText('Línea de tiempo del análisis')).toBeInTheDocument();
    expect(screen.getByText('Gestión del análisis')).toBeInTheDocument();
    expect(screen.getAllByText('MIC-2026-0339').length).toBeGreaterThanOrEqual(2);

    // S3: without a generated report there is nothing to deliver.
    expect(screen.queryByText('Entrega del informe')).not.toBeInTheDocument();
  });

  it('muestra el informe generado y el código vigente cuando no fue descargado', () => {
    sesion(['bioquimico']);
    render(<Vista fila={{ ...VALIDADO, entrega: ENTREGA_GENERADA }} />);

    expect(screen.getByText('Entrega del informe')).toBeInTheDocument();
    // The date is a mono <span> inside the sentence, so match the text node
    // and assert the full line on its container.
    expect(screen.getByText('PDF generado el', { exact: false })).toHaveTextContent(
      'PDF generado el 30/11/2026 10:15',
    );
    expect(screen.getByText('Código vigente hasta', { exact: false })).toHaveTextContent(
      'Código vigente hasta 07/12/2026 10:15',
    );
    expect(screen.getByRole('button', { name: 'Reenviar OTP' })).toBeInTheDocument();
  });

  it('muestra «Descargado por el paciente» y no ofrece reenvío', () => {
    sesion(['bioquimico']);
    render(<Vista fila={{ ...VALIDADO, entrega: { ...ENTREGA_GENERADA, descargado: true } }} />);

    expect(screen.getByText('PDF generado el', { exact: false })).toHaveTextContent(
      'PDF generado el 30/11/2026 10:15',
    );
    expect(screen.getByText('Descargado por el paciente')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reenviar OTP' })).not.toBeInTheDocument();
  });

  it.each([
    ['profesor', false],
    ['administrador', true],
  ])('botón «Reenviar OTP» con rol %s: %s', (rol, visible) => {
    sesion([rol]);
    render(<Vista fila={{ ...VALIDADO, entrega: ENTREGA_GENERADA }} />);

    if (visible) {
      expect(screen.getByRole('button', { name: 'Reenviar OTP' })).toBeInTheDocument();
    } else {
      expect(screen.queryByRole('button', { name: 'Reenviar OTP' })).not.toBeInTheDocument();
    }
  });

  it('oculta el reenvío mientras el análisis no esté validado', () => {
    sesion(['bioquimico']);
    render(
      <Vista fila={{ ...VALIDADO, estado: 'En Proceso', entrega: ENTREGA_GENERADA }} />,
    );

    expect(screen.queryByRole('button', { name: 'Reenviar OTP' })).not.toBeInTheDocument();
  });

  it('reenvía el OTP y refresca el bloque entrega al confirmar', async () => {
    sesion(['bioquimico']);
    sessionStorage.setItem('sigemi.access_token', 'token-detalle');
    const fetchMock = stubFetchRouter({
      '/api/v1/analisis/MIC-2026-0339/reenviar-otp': jsonResponse({
        id: 'MIC-2026-0339',
        entrega: { ...ENTREGA_GENERADA, otp_expiracion: '2026-12-14T09:00:00' },
      }),
    });
    const user = userEvent.setup();
    render(<Vista fila={{ ...VALIDADO, entrega: ENTREGA_GENERADA }} />);

    await user.click(screen.getByRole('button', { name: 'Reenviar OTP' }));

    expect(await screen.findByText('Se envió un nuevo código al paciente')).toBeInTheDocument();
    expect(screen.getByText('Código vigente hasta', { exact: false })).toHaveTextContent(
      'Código vigente hasta 14/12/2026 09:00',
    );

    const llamada = fetchMock.mock.calls.find(
      ([url]) => url === '/api/v1/analisis/MIC-2026-0339/reenviar-otp',
    );
    expect(llamada).toBeDefined();
    const init = llamada?.[1] as RequestInit | undefined;
    expect(init?.method).toBe('POST');
    expect(init?.headers).toEqual({ Authorization: 'Bearer token-detalle' });
  });

  it('reporta el 409 sin cambiar el bloque entrega', async () => {
    sesion(['bioquimico']);
    sessionStorage.setItem('sigemi.access_token', 'token-detalle');
    stubFetchRouter({
      '/api/v1/analisis/MIC-2026-0339/reenviar-otp': jsonResponse(
        { detail: 'El informe ya fue descargado; no se reenvía el código.' },
        409,
      ),
    });
    const user = userEvent.setup();
    render(<Vista fila={{ ...VALIDADO, entrega: ENTREGA_GENERADA }} />);

    await user.click(screen.getByRole('button', { name: 'Reenviar OTP' }));

    expect(
      await screen.findByText('El informe ya fue descargado; no se reenvía el código.'),
    ).toBeInTheDocument();
    // The block the server refused to renew is left untouched on screen.
    expect(screen.getByText('Código vigente hasta', { exact: false })).toHaveTextContent(
      'Código vigente hasta 07/12/2026 10:15',
    );
  });

  it('mantiene el botón disponible tras un fallo de red', async () => {
    sesion(['bioquimico']);
    sessionStorage.setItem('sigemi.access_token', 'token-detalle');
    stubFetchRouter({
      '/api/v1/analisis/MIC-2026-0339/reenviar-otp': () =>
        Promise.reject(new TypeError('Network request failed')),
    });
    const user = userEvent.setup();
    render(<Vista fila={{ ...VALIDADO, entrega: ENTREGA_GENERADA }} />);

    await user.click(screen.getByRole('button', { name: 'Reenviar OTP' }));

    expect(await screen.findByText('No se pudo conectar con el servidor')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reenviar OTP' })).toBeEnabled();
  });
});
