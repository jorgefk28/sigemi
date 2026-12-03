import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

// Tests must not depend on machine-local env overrides: `frontend/.env.local`
// (used to point the dev server at an API on another port) would leak into the
// suite and break the mocked fetch URLs. Pin the default proxy path here.
vi.stubEnv('VITE_API_BASE_URL', '/api/v1');

// Same reason as `testTimeout` in `vite.config.ts`: on a cold Windows
// filesystem a `findBy*` callback can take more than the 1 s default, and the
// failure would be reported as a missing element instead of a slow machine.
configure({ asyncUtilTimeout: 8000 });

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  // The app routes on the real URL, and jsdom keeps `history` between tests in
  // one file: a test that navigated would otherwise leave the next one on the
  // wrong screen.
  window.history.replaceState({}, '', '/');
});
