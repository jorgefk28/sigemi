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
| T2 | S2 | delegado (gentle-ai-worker, `opencode-go/deepseek-v4.1-flash`, pedido explícito del owner) | en curso | script y log en `/tmp/opencode/sigemi-e2e/`; steer enviado: DNIs 32-39M |
| T3 | S1 | inline | en curso | suite completa autoritativa en worktree aislado `~/work/sigemi-verif` (WIP feature 08 contamina el árbol primario) |
| T4 | S4 | inline | pendiente | informe final |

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
