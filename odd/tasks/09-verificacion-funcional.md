# 09 — Verificación funcional del sistema existente sobre la BD real

**Objetivo**: hacer funcional lo que ya existe hoy — aclaración del owner (2026-11-30): «Con el
"sistema", me refiero a lo que hay hoy por hoy, no a lo que falta.» — probando las operaciones
ABM reales de cada subsistema entregado contra la base `sigemi` real y completa, dejando la
suite verde en el entorno real y un informe de resultados para su revisión.
**Rama**: `feat/frontend-backoffice` (árbol actual).
**Runner**: `pytest` + `ruff check` + `ruff format --check` desde `backend/` con `.venv`;
`vitest` + `tsc --noEmit` + `eslint` + `vite build` desde `frontend/`.
**Lane concurrente**: la feature 08 (`odd/tasks/08-emision-resultados.md`) corre en paralelo en
este mismo worktree (agente Paseo `375f7ba0`, dos workers con superficies declaradas: backend
`app/api/v1/analisis.py`, `portal.py`, services/tasks; frontend `src/screens/portal/**`,
`src/api/analisis.ts`, `src/api/http.ts`, `src/api/portal.ts`, `DetalleAnalisisView*`). Este
documento y sus tareas NO tocan esas superficies.

## Specs

### S1 — Suite backend verde contra la BD real con las cuentas sembradas

La suite corre contra el PostgreSQL real (`backend/tests/conftest.py`: «Database-backed tests
run against the real PostgreSQL instance»). La BD real contiene las 3 cuentas documentadas en
el README (`admin|bioquimico|profesor@sigemi.local`, commit 72b0c40) — estado normal del
entorno, no contaminación. `tests/test_usuarios.py` asertaba totales absolutos
(`db.query(Usuario).count() == 2`, `payload["total"] == 2`) que solo pasan con la tabla vacía →
10 tests rojos. Defecto de los tests, no del código: los asserts pasan a comparar el delta que
causa cada test contra una línea base leída al inicio del test.

### S2 — ABM end-to-end reales sobre la BD `sigemi`, y BD completa

La BD real está en head (47 tablas) pero vacía: solo `rol` (3), `usuario` (3), `usuario_rol`
(3), `auditoria` (7); todo lo demás en 0 filas. Verbatim del owner: «necesito poder hacer las
operaciones ABM, necesito que se trabaje sobre una BD realm completa eso, te doyu los
permisos». Se ejercita cada ABM entregado por HTTP contra la API viva (puerto 8001) con datos
coherentes es-AR (catálogos, 12 pacientes, fichas, indicaciones, muestras y análisis en varios
estados, usuarios extra), y esa misma corrida puebla la BD. Reglas duras: nunca tocar las 3
cuentas sembradas; solo crear/modificar/dar de baja lo que la corrida misma crea; todo por la
API, nunca SQL directo; las fallas se registran y se sigue.

### S3 — Frontend entregado (commiteado) verificado

La suite del frontend sobre el estado commiteado pasa (21/21 tests de archivos commiteados,
lint limpio); `tsc` solo falla en archivos del WIP de la feature 08 en vuelo. Hallazgo de
entorno: el proxy de desarrollo apunta a `:8000` (commit a939096) pero Portainer ocupa ese
puerto en esta máquina → decisión del owner (liberar 8000 o repuntar el proxy); no se cambia
silenciosamente.

### S4 — Informe para la revisión del owner

Al volver, el owner encuentra: BD real poblada, suite verde, y `/tmp/opencode/sigemi-e2e/
resultados-abm.md` con la tabla operación-a-operación y todo hallazgo con evidencia.

## Tasks

| ID | S# | Ruta | Estado | Commit / evidencia |
|----|----|------|--------|--------------------|
| T1 | S1 | inline | hecho | RED: 10 fallos vs cuentas sembradas → GREEN: `pytest tests/test_usuarios.py -q` 38/38, ruff OK |
| T1b | S1 | inline | hecho | RED: 7 fallos de `test_rec_pacientes.py` con BD poblada (totales absolutos + colisión de DNI 30123456) → GREEN: exit 0, ruff OK |
| T1c | S1 | inline | hecho | RED: 4 fallos de filtros (catálogos/indicaciones/pacientes q+estado) cuando la población creó datos que matchean → GREEN: asertos por membresía, exit 0, ruff OK |
| T1d | S1 | inline | pendiente | `test_diag_analisis.py` líneas 473-482 tienen 3 asertos absolutos frágiles pero el archivo está en edición sin commit por la lane de feature 08; fix pendiente de aterrizar cuando esa lane termine |
| T1e | S1 | inline | hecho | RED: 405 `{"detail":"Method Not Allowed"}` en inglés (hallazgo del worker E2E) → GREEN: handler en `app/main.py`, test en `test_health.py`, exit 0, ruff OK |
| T2 | S2 | delegado (gentle-ai-worker, `opencode-go/deepseek-v4.1-flash`, pedido explícito del owner) | hecho | 97 llamadas, 88 OK / 9 fallas reales evidenciadas; BD poblada permanente; informe `/tmp/opencode/sigemi-e2e/resultados-abm.md` |
| T3 | S1 | inline | hecho | suite completa autoritativa en `~/work/sigemi-verif` (commit e1d1b27) contra la BD real poblada: 525/525, exit 0 |
| T4 | S4 | inline | hecho | informe final entregado al owner (cierre de sesión 2026-11-30) |

## Cierre

- **Sistema existente FUNCIONAL contra BD real completa**: suite backend 525/525 verde con la
  BD `sigemi` poblada permanentemente (catálogos, 12 pacientes, indicaciones, usuarios);
  frontend commiteado 21/21 + build + lint verde en worktree aislado.
- **Verificado por HTTP en vivo**: 88/97 operaciones ABM OK con evidencia por llamada
  (`/tmp/opencode/sigemi-e2e/resultados-abm.md`); las 9 fallas son hallazgos reales, no ruido.
- **Bloqueante para el owner (hueco A-03)**: sin perfil `profesional` no existe ficha, muestra
  ni análisis; hace falta decidir (y respaldar con nivel 1) cómo se carga la matrícula.
- Pendiente de la lane de feature 08: 3 asertos frágiles en `test_diag_analisis.py` (T1d).

## Log

- **L1** (2026-11-30, owner, verbatim): «Necesito que el sistema sea funcional, no se si lo es,
  necesto poder hacer las operaciones ABM, necesito que se trabaje sobre una BD realm completa
  eso, te doyu los permisos, me tengo que ir , cuando vuelva revisamos los resultados. como
  gentla-ai worker utilizar deepseek v4.1 flash 1017.»
  Aclaración del owner: «COn el "sistema", me refiero a lo que hay hoy por hoy, no a lo que
  falta.»
- **Hallazgos del relevamiento** (2026-11-30):
  - BD real en head (`d4e2a91f7b30`), 47 tablas, vacía salvo sembrados (S2).
  - `pytest`: 10 fallos en `test_usuarios.py` — totales absolutos vs 3 cuentas sembradas (S1).
  - `npm test`: 10 fallos solo en `PortalApp.test.tsx` (WIP feature 08, no código entregado);
    `tsc`: 2 errores, solo en archivos WIP. Lint limpio.
  - Puerto 8000 ocupado por Portainer; proxy frontend apunta ahí (S3).
  - **Incidente de coordinación**: este orquestador puso en cuarentena
    `frontend/src/screens/portal/` + `DetalleAnalisisView.test.tsx` creyéndolos WIP huérfano;
    eran archivos del worker frontend de la feature 08 en pleno vuelo (el worker los re-creó).
    No se restauró `PortalApp.test.tsx` para no chocar con el worker activo; copia preservada en
    `/tmp/opencode/sigemi-feature08-wip/`. Superficies de la feature 08 declaradas
    innegociables para esta lane.
- **L2 — Resultado del ejercicio ABM** (2026-11-30, worker deepseek-v4.1-flash):
  97 llamadas por HTTP contra la API viva (:8001) y la BD real; 88 OK, 9 fallas reales.
  Poblado permanente: 6 tipos de análisis, 4 tipos de muestra, 12 pacientes activos es-AR + 1
  de baja, 6 indicaciones (1 baja), 2 usuarios nuevos; cuentas @sigemi.local intactas.
  Frontend commiteado verificado en worktree: 21/21 tests, `tsc --noEmit` + `vite build`,
  lint — todo verde.
  Hallazgos (evidencia completa en `/tmp/opencode/sigemi-e2e/resultados-abm.md`):
  1. **[Bloqueante, decisión del owner — hueco A-03]** Ningún usuario tiene perfil
     `profesional` y no existe ruta de API para crearlo → toda la cadena clínica
     (fichas → muestras → análisis → máquina de estados) responde
     `400 {"detail":"El usuario no tiene perfil profesional; pedile al administrador que lo cargue","campo":"profesional"}`.
     Fichas/muestras/análisis quedaron en 0 en la BD. Requiere decidir cómo se carga la
     matrícula del bioquímico (pantalla/endpoint respaldado por nivel 1) — no se inventó.
  2. `POST /lista-espera` → 405 con `{"detail":"Method Not Allowed"}` en inglés, violando el
     contrato de respuesta → **corregido** (T1e, handler en `app/main.py`).
  3. El rol `profesor` no habilita nada en la superficie entregada (403 en los 7 módulos;
     sin uso en `app/api`). Observación para el owner: definir sus privilegios o quitarlo de
     pantallas que no puede usar.
  4. Indicaciones médicas son plantillas por tipo de análisis, no documentos por paciente.
  5. Baja de usuario lógica vía `PATCH estado=inactivo`; no existe `/usuarios/{id}/baja`.
  6. Sólo existe el reporte `clinico`; `inventario` y `desechos` → 400 por subsistema sin datos.
  7. Puerto 8000 sigue ocupado por Portainer; la API corre en 8001. Decisión del owner:
     liberar 8000 o repuntar el proxy del frontend (commit a939096).
- **L3 — Cierre** (2026-11-30):
  - Suite backend autoritativa: 525/525, exit 0, contra la BD real poblada.
  - Frontend commiteado: 21/21 tests + `tsc --noEmit` + `vite build` + eslint, verde en worktree.
  - Commits de la feature: `5570094` (deltas usuarios/pacientes), `e585ac2` (membresía filtros),
    `e1d1b27` (405 español + test), `cb2c753` (cierre doc). Risk del fix 405: none — handler
    conforme al contrato de respuesta fijado en AGENTS.md, cubierto por test RED→GREEN.
  - Assess nativo del slice `a939096..HEAD`: riesgo **medium** (executable_change
    `backend/app/main.py`), `review_due: false` (under_budget); untracked de la lane 08
    declarados excluidos con inventario canónico. Sin verificador independiente: ningún item
    de alto riesgo nombrado.
  - Pendiente para el owner: decisión A-03 (perfil profesional), puerto 8000 vs Portainer,
    privilegios del rol `profesor`, y T1d (3 asertos frágiles en `test_diag_analisis.py`,
    archivo en edición por la lane de feature 08).

- **L4 — Re-derivación E2E en lane L1** (2026-12-03, rama `feat/l1-estabilizacion`,
  base `sigemi_l1`): el informe `/tmp/opencode/sigemi-e2e/resultados-abm.md` se perdió con
  un reinicio, así que las fallas se re-derivaron empíricamente con una sonda nueva,
  `backend/tests/test_e2e_abm.py` (24 pruebas sobre `TestClient` contra la API pública):
  login form-encoded, contrato 4xx/5xx, sobre de paginación y tope 100, y los flujos ABM de
  usuarios, pacientes, catálogos, indicaciones, lista de espera, fichas y análisis
  (`pendiente → en_proceso → terminado → validado`, OTP, addendum, rechazo).
  **Fallas confirmadas y corregidas**:
  1. Un request sin token o con esquema distinto de `Bearer` respondía
     `401 {"detail":"Not authenticated"}` en inglés, porque `OAuth2PasswordBearer`
     cortaba antes de `get_current_user`. Corregido con `auto_error=False` y el `401`
     español del contrato, que conserva `WWW-Authenticate: Bearer`
     (commit `5589e9c`; test en `test_auth_contract.py`).
  2. Una ruta inexistente respondía `404 {"detail":"Not Found"}` en inglés. Corregido con
     un handler de `404` que traduce sólo el texto por defecto y preserva el `detail`
     español de los `404` de los endpoints (commit `5bcf756`; test en `test_health.py`).
  **Re-derivadas, no corregidas**:
  - **A-03 / G5 (bloqueante, decisión del owner)**: no existe alta de `profesional`
    (`matrícula`, `especialidad`) en la API ni la define un paso de UCE-SEG-02. La cadena
    clínica completa sólo se ejerció sembrando una fila `profesional` en la prueba; un
    usuario real sin perfil sigue recibiendo
    `400 {"detail":"El usuario no tiene perfil profesional; pedile al administrador que lo cargue","campo":"profesional"}`.
    No se inventó endpoint (scope guard).
  - `POST /lista-espera` → `405` español: ya corregido en T1e; la sonda lo fija.
  - El rol `profesor` recibe `403` en los 8 módulos entregados; se fija como contrato
    actual, pero sus privilegios siguen sin definición de nivel 1.
  **Asunción**: las pruebas siembran el `profesional` del bioquímico directamente en la
  sesión de test (no por API) porque el alta no existe; es dato de prueba, no funcionalidad.
  **Verificación observada**: `.venv/bin/python -m pytest` → `554 passed, 1 warning` (123.4 s,
  `sigemi_l1`); `.venv/bin/python -m ruff check .` → `All checks passed!`;
  `.venv/bin/python -m ruff format --check .` → `95 files already formatted`.
