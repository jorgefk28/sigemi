# 08 — Emisión de Resultados: PDF, OTP, WhatsApp y portal público

**Objetivo**: cerrar OBJ-03 — al validar un análisis se genera y guarda el Informe PDF, se
emite el token OTP (TTL 7 días, rotación automática y reenvío manual) y se notifica al paciente;
el paciente descarga sus resultados desde un portal público donde ingresa DNI + OTP.
**Rama**: `feat/frontend-backoffice` (trabajo en el árbol actual). **Sin commits**: el owner
diferenció la entrega hasta su revisión (L1/L2); los work-unit commits se harán cuando apruebe.
**Runner**: `pytest` + `ruff check` + `ruff format --check` desde `backend/` con `.venv`;
`vitest` + `tsc --noEmit` + `eslint` + `vite build` desde `frontend/`.

Este documento **revierte la decisión A-14** de `05-laboratorio-bioquimico.md`: su alcance
diferido (PDF + OTP + WhatsApp + DIAG-U07) es exactamente lo pedido acá.

---

## Specs

### S1 — Emisión del informe PDF al validar (UCE-DIAG-04 pasos 6-11)

> Nivel 1 (§2.8.2 UCE–DIAG-04): «El sistema cambia el estado a "Validado" y registra la fecha
> de validación y el bioquímico validador.» · «El sistema compila los datos y genera el
> Informe de Resultados en formato PDF, almacenándolo en el servidor seguro.» · «El sistema
> genera criptográficamente un token OTP (TTL de 7 días) asociado al informe.» · «El sistema
> envía un mensaje de WhatsApp al paciente con el enlace al portal, las instrucciones de
> descarga y el Token OTP.» · «El sistema registra el evento en la tabla de auditoría.»
> Excepción paso 9: «Si falla el envío inicial de WhatsApp, el sistema conserva el PDF y el
> OTP, registra el fallo y encola el reintento automático.»
> Nivel 3 (`modelo_esquema_bd_sigemi.md` L172-180, tabla `informe_resultados`):
> `id uuid PK` · `analisis_id uuid FK → analisis_micologico` · `ruta_archivo varchar` ·
> `fecha_generacion timestamptz` · `hash_archivo varchar` («integridad del PDF»).

`POST /api/v1/analisis/{analisis_id}/validar` conserva su regla actual (sólo bioquímico, sólo
desde `terminado`, auditoría del cambio de estado) y **añade** en la misma transacción:

| Regla | Origen | Implementación |
|---|---|---|
| El PDF se compila con los datos del análisis | paso 7 «compila los datos» | servicio `informes.generar_informe`: paciente (nombre, apellido, DNI, número de registro, obra social), tipo de análisis, tipo de muestra, hallazgos (`tipo_hallazgo` + `dato`), responsable y validador (nombre y matrícula), fechas de creación y validación |
| El PDF se guarda en el servidor local | paso 7 + RNF-05 | se escribe en `settings.informes_dir` (por defecto `backend/storage/informes/`, git-ignored, configurable a cualquier volumen); `ruta_archivo` guarda el nombre relativo del archivo |
| La integridad queda registrada | nivel 3 `hash_archivo` | SHA-256 del binario; al descargar se recalcula y un hash que no coincide corta la descarga con `500 {"detail": ...}` |
| La fila `informe_resultados` se crea en la misma transacción del estado | postcondición | UUID generado en la app; sin nueva migración (la tabla ya existe) |
| El PDF es una sola vez por análisis | máquina de estados | sólo se valida desde `terminado`; un segundo `validar` sigue rechazado por estado, sin PDF duplicado |
| La validación nunca falla por el envío | excepción paso 9 | la generación del PDF y el OTP se persisten; si la notificación falla se registra el fallo y se encola el reintento Celery; el endpoint responde `200` igual |
| Todo el evento queda auditado | paso 11 | además de la fila existente del cambio de estado: `crear` `InformeResultados` y `crear` `Otp` con el validador como actor |

### S2 — Token OTP: emisión, vigencia, rotación (RF-07, RNF-02, nivel 3 `otp`)

> RF-07: «Una vez validado el análisis, el sistema debe notificar al paciente vía WhatsApp
> enviando un enlace al portal web seguro, las instrucciones de descarga y un token OTP
> generado criptográficamente. Al expirar el TTL del OTP vigente (7 días) sin que el informe
> haya sido descargado, el sistema debe generar automáticamente un nuevo OTP (invalidando el
> anterior) y reenviar la notificación, repitiendo el ciclo hasta la descarga del informe.»
> RNF-02: «el Token de un solo uso (OTP) tendrá un Tiempo de Vida Útil (TTL) máximo de 7 días
> corridos desde el instante de su emisión. Superado este período, el sistema invalidará el
> token automáticamente.»
> Nivel 3 (L182-191, tabla `otp`): `id uuid PK` · `analisis_id uuid FK` · `codigo varchar` ·
> `fecha_generacion`/`fecha_expiracion timestamptz` («TTL 7 días») · `usado boolean` ·
> `fecha_uso timestamptz nullable`. Índice `otp(analisis_id)` (L375).

| Regla | Origen | Implementación |
|---|---|---|
| Generación criptográfica | RF-07 | `secrets.choice` sobre 32 símbolos sin ambiguos (`ABCDEFGHJKLMNPQRSTUVWXYZ23456789`), largo 8 |
| TTL de 7 días corridos | RNF-02 | `fecha_expiracion = fecha_generacion + settings.otp_ttl_days` días (setting existente, valor 7) |
| Un solo OTP vigente por análisis | RF-07 «invalidando el anterior» | al emitir uno nuevo se trunca `fecha_expiracion` del vigente a `now`; `fecha_uso` queda `null` (sólo la descarga la marca) |
| Validez = no usado + no vencido | UCE-DIAG-05 paso 4 | `usado = False` y `now < fecha_expiracion` |
| Rotación automática hasta la descarga | RF-07 | tarea Celery `app.tasks.otp.expire_stale_tokens` (nombre ya fijado en el beat de `worker.py`, cada 6 h): por cada análisis `validado` con informe y **sin descargar** cuyo OTP vigente venció, se emite uno nuevo y se encola la notificación. Latencia máxima del ciclo: 6 h |
| La descarga invalida | UCE-DIAG-05 paso 9 | la descarga marca `usado = True` + `fecha_uso = now`; un informe descargado detiene la rotación |

### S3 — Reenvío manual de OTP (UC-DIAG-12)

> UC-DIAG-12: «El Bioquímico/Doctor reenvía manualmente un token OTP al paciente cuando el
> paciente no lo recibió o el token expiró. Es el mecanismo de respaldo del reenvío
> automático.» Precondición: «El análisis debe estar "Validado" y el informe no debe haber sido
> descargado.» Postcondición: «El token anterior queda invalidado y el nuevo token queda
> activo.»
> UCE-DIAG-04 excepción paso 10: «el Bioquímico/Doctor **o Administrador** puede ejecutar un
> reenvío manual de la notificación con un nuevo OTP, que invalida el vigente»

`POST /api/v1/analisis/{analisis_id}/reenviar-otp` — roles `bioquimico` y `administrador`
(excepción paso 10; la fila UC-DIAG-12 lista sólo Bioquímico/Doctor y manda la UCE-DIAG-04 más
detallada). Precondiciones traducidas: no `validado` → `400 {"detail", "campo": "estado"}`
(patrones existentes); informe descargado → `409 {"detail": "El informe ya fue descargado; no
se reenvía el código."}`. Efecto: invalida el vigente, emite uno nuevo, notifica (mismo
mecanismo y reintento que S1), audita `crear` `Otp`. Respuesta: el `AnalisisRead` actual con su
bloque `entrega` renovado.

### S4 — Portal público: DNI + OTP y descarga (UCE-DIAG-05, RF-08, RNF-03)

> UCE-DIAG-05: «El Paciente, actuando de forma anónima desde el navegador, ingresa al portal
> web seguro del laboratorio e introduce el código OTP provisto por WhatsApp para acceder y
> descargar su Informe de Resultados en formato PDF.» Precondición: «El sistema debe tener el
> PDF almacenado y un Token OTP válido (no expirado ni usado) asociado a ese informe.»
> Pasos: 1 «abre el enlace desde WhatsApp» · 2 «pantalla de ingreso del código OTP
> (interfaz Mobile-First)» · 3 «ingresa el código OTP» · 4 «valida el OTP: exactitud, vigencia
> (TTL de 7 días) y no utilización previa» · 5 «autoriza una sesión temporal de descarga» ·
> 6 «muestra el informe de resultados disponible» · 7 «presiona "Descargar"» · 8 «inicia la
> descarga segura del PDF» · 9 «invalida el token OTP para prevenir usos múltiples».
> Excepciones paso 4: incorrecto → «muestra un error genérico y permite reingresar» ·
> vencido → «informa la expiración y finaliza el flujo» · ya utilizado → «rechaza el acceso» ·
> «Si se superan los intentos fallidos, el sistema bloquea temporalmente el acceso».
> RNF-03: «La interfaz gráfica del portal web seguro... debe estar desarrollada bajo el
> paradigma de diseño "Mobile-First"... legibilidad, accesibilidad y correcta operatividad
> desde navegadores de dispositivos móviles.»
> Comentarios: «El paciente no posee cuenta ni credenciales del sistema interno (ACT-04).»
> **Instrucción del owner (L1, verbatim)**: «el ingreso al sitio web del paciente donde
> ingresa su DNI y OTP para la descarga de sus resultados».
> Nivel 1 §2.3.2.1 (módulo Emisión de Resultados): «permitiendo al paciente descargar su
> archivo PDF desde un portal web seguro mediante una **doble validación de identidad**».

**Divergencia reportada**: UCE-DIAG-05 paso 3 nombra sólo el código; la instrucción del owner
de 2026-11-30 concreta la «doble validación de identidad» como **DNI + OTP**. La implementación
sigue la instrucción del owner; el nivel 1 queda como fuente con la lectura «doble» ya presente
en su propio módulo.

**Endpoints anónimos** (router `/api/v1/portal`, sin auth, sin `WWW-Authenticate`):

| Método | Ruta | Entrada | Respuesta |
|---|---|---|---|
| `POST` | `/portal/validar` | `{"dni", "codigo"}` | `200 {"token", "informe": {"paciente", "tipo_analisis", "fecha_validacion", "descargado": false}}` |
| `GET` | `/portal/informe/{token}` | token de sesión temporal | `200` binario `application/pdf` (`Content-Disposition: attachment; filename="informe-resultados.pdf"`) |

Errores (todos `{"detail": "<español>"}`):

| Caso | Status | `detail` |
|---|---|---|
| Formato de DNI inválido | `400` + `campo="dni"` | «El DNI debe tener 7 u 8 dígitos» (mismo mensaje y helper que `pacientes`) |
| Formato de código inválido | `400` + `campo="codigo"` | «El código debe tener 8 caracteres» |
| DNI+OTP no coinciden | `403` | «Los datos ingresados no son correctos.» (error genérico, sin revelar cuál falló ni si el DNI existe) |
| OTP ya utilizado (con DNI correcto) | `403` | «El código ya fue utilizado.» |
| OTP vencido (con DNI correcto) | `410` | «El código ha expirado. El laboratorio le enviará uno nuevo.» |
| Bloqueo temporal por intentos fallidos | `423` | «Demasiados intentos fallidos. Intente nuevamente en unos minutos.» |
| Token de sesión inválido o vencido en la descarga | `403` | «La sesión de descarga no es válida o expiró. Ingrese nuevamente.» |

Sesión temporal (paso 5): JWT firmado con `SECRET_KEY`, claims `{"sub": analisis_id,
"typ": "portal", "exp": now + settings.portal_sesion_minutos}` (10 min). La sesión autoriza
**sólo** la descarga de ese análisis; no da acceso a ningún otro endpoint.

Bloqueo temporal (excepción «intentos fallidos»): contador Redis por análisis
(`portal:intentos:{analisis_id}`), 5 intentos fallidos → bloqueo 15 minutos
(`settings.portal_max_intentos`, `settings.portal_bloqueo_minutos`). Se cuenta sólo cuando el
DNI corresponde a un análisis con OTP emitido. Si Redis no responde, se registra el warning y
el portal sigue operativo (degradación, no caída).

### S5 — Notificación por WhatsApp (RF-07, config existente)

> RF-07: «notificar al paciente vía WhatsApp enviando un enlace al portal web seguro, las
> instrucciones de descarga y un token OTP». DIAG-04 excepción paso 9 (citado en S1).

La config ya existe (`whatsapp_api_url`, `whatsapp_phone_number_id`, `whatsapp_access_token`).
Proveedor `notificaciones`: si hay credenciales, `POST {api_url}/{phone_number_id}/messages`
(WhatsApp Cloud API, `urllib.request`, timeout 10 s); sin credenciales queda en **modo dev**:
el mensaje completo se persiste en `backend/storage/outbox/whatsapp.jsonl` y en el log, para
que el flujo completo sea verificable sin credenciales. Envío inicial síncrono dentro de
`validar`/`reenviar-otp`; ante fallo, `registrar fallo + encolar reintento Celery`
(`app.tasks.notificaciones.enviar_notificacion`, `retry` con backoff, máx. 5). El mensaje lleva
el texto en español (plantilla fija, ver A8). El código viaja **sólo** como argumento de la
tarea; nunca se persiste en claro.

### Supuestos registrados (nivel 1/3 silente; decide el integrador bajo delegación del owner, 2026-11-30)

- **A1** — Dependencia `fpdf2` (pura de Python, sin dependencias del sistema) para el PDF.
  El owner autorizó el módulo completo («Te dejo a cargo»); RNF-05 exige generación local y
  `fpdf2` la permite sin servicios externos. Se pina versión exacta en `requirements.txt`.
- **A2** — `otp.codigo` persiste el SHA-256 hex del código entregado, no el claro: es una
  credencial y sigue la filosofía de `contrasena_hash`. El nivel 3 sólo dice `codigo varchar`.
- **A3** — «Invalidar» un OTP vigente = truncar `fecha_expiracion` a `now`; `usado`/`fecha_uso`
  quedan reservados a la descarga real (así `informe_descargado` es detectable).
- **A4** — «Descargado» = existe `otp` del análisis con `fecha_uso != null`. El helper actual
  `services/analisis.informe_descargado` (que hoy significa «existe informe», semántica A-14)
  se renueva: `informe_generado` (fila existe) y `informe_descargado` (fue usado). Sus
  llamantes se migran a la semántica nueva.
- **A5** — Sesión temporal: JWT 10 min (`portal_sesion_minutos`), un análisis, sólo descarga.
- **A6** — Bloqueo: Redis 5 intentos / 15 min por análisis; degradación sin Redis. El nivel 1
  no fija cantidad ni plazo («bloquea temporalmente»).
- **A7** — Rotación automática: reusa el beat **ya commiteado** `expire-stale-otp-tokens`
  (cada 6 h). Latencia del reenvío automático ≤ 6 h; aceptada porque el reenvío manual existe
  como respaldo.
- **A8** — Texto del mensaje (español, fija las «instrucciones» de RF-07):
  «Hola {nombre}. Sus resultados del análisis {tipo_analisis} ya están disponibles. Ingrese a
  {portal_url} con su DNI y este código de acceso: {CODIGO}. El código vence el {fecha}.»
- **A9** — `portal_url` configurable (`settings.portal_url`, default
  `http://localhost:5173/#/portal`) porque el host real de producción no está definido.
- **A10** — DIAG-U07 vive en la misma SPA bajo la ruta hash `#/portal`, fuera del
  `AuthProvider` y del `Workspace` (resuelve la pregunta abierta de
  `odd/design/diag-draft.md` §4.5 «comparte despliegue»: un solo despliegue).
- **A11** — El PDF no se regenera con el addendum (UC-DIAG-13): el nivel 3 captura el informe
  vigente dentro del snapshot de versión, y ninguna UCE pide reemitir el PDF. Fuera de alcance;
  se reporta.
- **A12** — La descarga anónima no escribe `auditoria`: el nivel 3 exige `usuario_id` NOT NULL
  y el paciente anónimo no tiene usuario (ACT-04); UCE-DIAG-05 no lista paso de auditoría (el
  paso 11 de auditoría es de DIAG-04, del bioquímico). Se reporta el hueco, no se inventa.
- **A13** — DIAG-U02: el gating de «Reenviar OTP» compara el estado contra la etiqueta
  «Terminado y validado» que hoy usa la vista prototipo; cuando el backoffice hidrate filas
  reales del backend, el valor de comparación pasa a ser `estado = "validado"` sin cambiar la
  regla.
- **A14** — `reenviarOtp` usa el `id` de la fila tal como la vista lo recibe (hoy, id de
  prototipo; UUID real cuando el backoffice se cablee a la API). El cableado del Workspace no
  es superficie de esta feature.
- **A15** — Los dos `403` del portal («no coinciden» y «ya utilizado») se distinguen por el
  mensaje fijo del contrato, porque el status es el mismo para ambos por diseño (error genérico).
- **A16** — Fallo de descarga distinto de 403 (red, 5xx): banner reintentable sobre la vista de
  descarga; el contrato sólo fija el 403.
- **A17** — El nombre del archivo descargado es el del contrato:
  `informe-resultados.pdf`.
- **A18** — Actor de las filas de auditoría del portal (2026-12-03, cierre 2.9.3): el nivel 3
  exige `auditoria.usuario_id` NOT NULL («quién ejecutó la acción») y el paciente del portal
  es anónimo (ACT-04); las filas del portal (`validar` fallido, `validar` exitoso, descarga)
  referencian al **bioquímico validador** — dueño de la cadena de emisión y disparador del
  2.9.3 — mientras la IP del paciente vive en `direccion_ip`. El catálogo cerrado de `accion`
  no tiene «intento fallido»: se registra como `consultar`, que nunca afirma `acceder` ni un
  bloqueo que no ocurrió. Un actor explícito para eventos anónimos (`usuario_id` nullable o
  cuenta «portal») es decisión de nivel 3 y queda como hueco reportado, no resuelto acá.

---

## Screens

### DIAG-U07 · Portal público de resultados

- **Patrón**: P3 público (formulario sin sesión; variante del P3 ya clasificada en
  `odd/design/diag-draft.md` L56: «P3 público»)
- **Respaldo**: UCE-DIAG-05 pasos 1-9; RF-08; RNF-03; ACT-04 (paciente sin cuenta);
  instrucción del owner L1 (DNI + OTP)
- **Actor**: paciente anónimo, sin rol, sin `AuthProvider`
- **Ruta y entrada**: enlace de WhatsApp → `/#/portal`; sin sidebar, sin sesión, mobile-first
- **Zonas**: (1) formulario DNI + código; (2) vista de resultados disponibles con botón
  «Descargar»; (3) estados de error en línea bajo los campos o como aviso de fin de flujo;
  (4) aviso post-descarga

**Datos** (nombre exacto)

| Campo | Origen |
|---|---|
| DNI | `paciente.dni` (entrada del paciente) |
| Código | `otp.codigo` (entrada del paciente) |
| Nombre del paciente | `POST /portal/validar` → `informe.paciente` |
| Tipo de análisis | `POST /portal/validar` → `informe.tipo_analisis` |

**Acciones**

| Acción | Endpoint | Habilitada cuando | Efecto |
|---|---|---|---|
| Ingresar | `POST /portal/validar` | formulario válido | sesión temporal; pasa a la vista de descarga |
| Descargar | `GET /portal/informe/{token}` | sesión activa | descarga el PDF; muestra el aviso de código consumido |

**Estados**

| Estado | Qué se muestra |
|---|---|
| Ingreso | dos campos (DNI, código) y «Ingresar» |
| Disponible | «Resultados disponibles» + paciente + tipo + «Descargar» |
| Error genérico (403) | «Los datos ingresados no son correctos.» y permite reingresar |
| Expirado (410) | aviso de expiración; flujo finalizado |
| Usado (403) | «El código ya fue utilizado.»; flujo finalizado |
| Bloqueado (423) | aviso de bloqueo temporal; flujo finalizado |
| Descargado | «Su informe fue descargado. El código ya no es válido.» |

**Mobile-first** (RNF-03): columna única, tipografía ≥16 px en inputs (evita zoom en iOS),
botones full-width, campos `inputmode` apropiados (`numeric` para DNI), labels visibles.

### DIAG-U02 · Detalle de análisis — sección «Entrega del informe» (extensión)

- **Respaldo**: UC-DIAG-12 (reenvío manual); UCE-DIAG-04 postcondición (PDF generado y OTP
  emitido); UCE-DIAG-05 postcondición (código consumido al descargar)
- **Actor y permiso**: ver: cualquier rol con acceso al detalle; reenviar:
  `bioquimico`/`administrador`
- **Datos**: bloque `entrega` de `GET /analisis/{id}`: `informe_generado`,
  `fecha_generacion`, `descargado`, `otp_vigente`, `otp_expiracion`

**Acciones**

| Acción | Endpoint | Habilitada cuando | Efecto |
|---|---|---|---|
| Reenviar OTP | `POST /analisis/{id}/reenviar-otp` | rol `bioquimico`/`administrador` **y** `estado = validado` **y** `entrega.descargado = false` | OTP nuevo + notificación; toast «Se envió un nuevo código al paciente» |

**Estados**

| Estado de entrega | Qué se muestra |
|---|---|
| Sin informe (no validado) | nada (sección oculta) |
| Informe generado, no descargado | «PDF generado el {fecha}» · «Código vigente hasta {fecha}» · botón «Reenviar OTP» |
| Informe descargado | «PDF generado el {fecha}» · «Descargado por el paciente» · sin botón |

---

## Tasks

| ID | Tarea | Specs | Ruta | Estado |
|---|---|---|---|---|
| T1 | Backend: `informes` (PDF+hash+guardado), `otp` (emisión/validez/invalidación), `notificaciones` (WhatsApp/modo dev + reintentos) integrados en `validar`; auditoría | S1, S2, S5 | delegado (worker A) | ✅ (L6) |
| T2 | Backend: portal público `POST /portal/validar` + `GET /portal/informe/{token}` con sesión temporal y bloqueo Redis | S4 | delegado (worker A) | ✅ (L6) |
| T3 | Backend: `reenviar-otp` manual, bloque `entrega` en el detalle, tareas Celery `app.tasks.otp`/`notificaciones` (beat existente) | S2, S3 | delegado (worker A) | ✅ (L6) |
| T4 | Frontend: `#/portal` público mobile-first + sección «Entrega del informe» con «Reenviar OTP» en DIAG-U02 | S4, S3 | delegado (worker B) | ✅ (L4) |
| T5 | Gates completos de ambos árboles, revisión de costuras contra el contrato, cierre del documento | — | inline (integrador) | ✅ (L7) |

**Route declaration**: T1-T3 es una sola unidad de comportamiento backend (un writer, tres
tareas encadenadas); T4 es una unidad independiente con superficie disjunta (frontend) y
depende sólo del contrato congelado arriba, no del código de T1-T3 → **paralelas** (Writer
trigger a: dos unidades independientes lanzadas en el mismo turno). T1-T3 no se parte en tres
writers porque comparten los mismos módulos de servicio.

**Risk**: T1-T3 → **item 3** (endpoint público nuevo sin auth y cambio de comportamiento del
contrato `validar` que las pantallas de DIAG ya consumen) + **item 2** (el portal valida
identidad del paciente: superficie de seguridad nueva). T4 → `Risk: none` (consume el
contrato; no rompe pantallas existentes salvo la extensión del detalle, que es aditiva).

---

## Log

### L1 — Pedido original del owner (2026-11-30, verbatim)

«HHola, necesito que implementes todo el modulo que opera la generación y el guardado del PDF
(resultados del análisis), la generación, envio y gestión de la clave OTP y el ingreso al sitio
web del paciente donde ingresa su DNI y OTP para la descarga de sus resultados. Te dejo a
cargo, yo ahora mismo no podre dar feedback, no hagas commits, cuando vuelva revisaremos los
resultados y correcciones.»

### L2 — Alcance y entregables acordados con ese pedido

- Implementación completa sin feedback del owner en el trayecto («te dejo a cargo»); sin
  commits: los work-unit commits quedan diferidos a la revisión del owner.
- Se revierte A-14 (`05-laboratorio-bioquimico.md`): el PDF, el OTP, WhatsApp y DIAG-U07 dejan
  de estar diferidos y se implementan acá.

### L3 — Decisiones del integrador bajo esa delegación

- El portal valida **DNI + OTP** (S4, divergencia reportada dentro de S4).
- Aprobación de pantallas: el owner delegó la especificación y su implementación en el mismo
  pedido («implementes todo el modulo... te dejo a cargo»); DIAG-U07 y la extensión de
  DIAG-U02 quedan especificadas en `## Screens` para su revisión diferida junto con el código.
- Baseline verificado antes de escribir: `pytest tests/test_diag_analisis.py` 13/13 verde,
  `ruff check .` limpio, `sigemi-db` y `sigemi-redis` corriendo.

### L4 — T4 entregado (worker B, 2026-11-30)

**Evidencia observada** (re-spot-checkeada por el integrador: `npm test` 40/40 verde,
4.2 s): `npm test` exit 0 (6 archivos, 40 tests: portal 10, entrega 9, preexistentes 21
intactos); `npm run lint` exit 0; `npm run build` exit 0. RED→GREEN declarado: 17 fallando
antes de implementar, 19/19 después (archivos de test borrados y recreados a mitad de sesión,
ver L5). Supuestos A13-A17 agregados.

Archivos: `App.tsx` (rama hash `#/portal` fuera de `AuthProvider`), `api/http.ts`
(`sendRequest` extraído preservando comportamiento + `apiBlobRequest`), `api/analisis.ts`
(`EntregaInforme`, `reenviarOtp`), `api/portal.ts` (nuevo), `screens/portal/PortalApp.tsx`
(nuevo), `DetalleAnalisisView.tsx` + `.test.tsx`.

Deuda señalada por el worker (preexistente, no de esta feature): el texto lateral de
«Gestión del análisis» dice «Informe PDF generado con OTP...» para cualquier fila
«Terminado y validado» — copy de prototipo previo a `entrega` real; revisar cuando el
backoffice hidrate filas de la API (feature 07).

### L5 — Lane concurrente 09 en el mismo worktree (2026-11-30)

El owner corre en paralelo la feature 09 («verificación funcional sobre la BD real»,
`odd/tasks/09-verificacion-funcional.md`), que modificó `backend/tests/test_usuarios.py`
(totales absolutos → deltas) y puebla la BD `sigemi` por API. Sus superficies no tocan las de
esta feature y viceversa. Consecuencias registradas: (1) el gate de suite completa del T5
puede ver rojos de `test_usuarios.py` que pertenecen al lane 09, no a esta feature — se
reportarán separados; (2) el incidente de archivos de test borrados a mitad de la sesión de
T4 coincide con esa ventana de actividad concurrente; se re-verificó presencia y gates de
T4 después del incidente.

### L6 — T1-T3 entregado (worker A, 2026-11-30)

**Evidencia observada**: RED→GREEN declarado (3 collection errors + pin invertido en RED; 23
+ 13 verdes en GREEN). Spot check del integrador: los 36 tests de la feature (23 nuevos + 13
pines) verdes. Archivos: `app/services/informes.py`, `otp.py`, `notificaciones.py`,
`portal_bloqueo.py` (nuevos), `app/api/v1/portal.py`, `app/schemas/portal.py`,
`app/tasks/{__init__,otp,notificaciones}.py` (nuevos), `validar` extendido y `reenviar_otp`
agregado en `app/api/v1/analisis.py`, `EntregaRead` en schemas, `app/core/security.py`
(`create/decode_portal_token`, rechaza tokens no-portal), `fpdf2==2.8.1` en requirements,
`backend/.gitignore` con `storage/`.

Notas del worker aceptadas: (1) la rotación del beat no escribe auditoría por
`auditoria.usuario_id` NOT NULL sin actor — misma razón que A12, gap registrado; (2) los
settings nuevos (`informes_dir`, `portal_url`, `portal_sesion_minutos`,
`portal_max_intentos`, `portal_bloqueo_minutos`) llevan los nombres fijados por el
integrador en la spec aunque el repo prefiere identificadores ingleses — se acepta la
inconsistencia para no bifurcar el contrato ya consumido por el frontend.

### L7 — T5: gates finales y costuras (integrador, 2026-11-30)

- **Costuras verificadas contra el contrato**: `POST /portal/validar` →
  `{token, informe:{paciente, tipo_analisis, fecha_validacion, descargado}}` coincide
  byte a byte con lo que consume `frontend/src/api/portal.ts`; campos de `entrega`
  (`informe_generado`, `fecha_generacion`, `descargado`, `otp_vigente`, `otp_expiracion`)
  coinciden con `EntregaInforme` del frontend; el portal no tiene ningún camino 401 /
  `WWW-Authenticate`; el bloqueo (423) se comprueba antes de matchear código.
- **Gates observados**: backend suite completa `-q` → exit 0, 100%, sin fallos (los 4 rojos
  que reportó el worker A en `test_rec_*` eran datos del lane 09 en la BD compartida y
  quedaron resueltos en sus commits 5570094/e585ac2; con la suite verde final no hace falta
  separar nada). `ruff check .` limpio; `ruff format --check .` 93 archivos formateados.
  Frontend `npm test` 40/40 (re-corrido por el integrador), `npm run lint` y
  `npm run build` verdes (worker B).
- **Sin commits**, como pidió el owner: el árbol de trabajo queda con el cambio completo
  para su revisión; los work-unit commits (y el eventual revert de la decisión A-14 en el
  doc 05) se harán con su aprobación.

### L8 — Revisión nativa RDD: no disponible para este candidato (2026-11-30)

- Assess nativo (`gentle-ai review assess --agent opencode`): **high**, con
  `--escalate-item 2` («portal público sin autenticación + validación de identidad por OTP»)
  declarado por el integrador → `review_due: true (high_risk)`.
- Consentimiento del owner: declarado `granted` en START (preferencia registrada en
  `AGENTS.md` §Review consent); no se relayó ningún envelope porque el runtime lo acepta.
- START rechazado tres veces con el stop tipado **`lens_context_budget_exceeded`** (4
  lentes, 2 lentes y 1 lente): la evidencia completa del candidato (diff íntegro del
  worktree + untracked, sin commits que permitan rebanarlo) excede el presupuesto de
  contexto del reviewer. «immutable candidate evidence is never truncated», no se creó
  autoridad, nada quedó para abandonar. Reducir el scope exige work-unit commits, que el
  owner prohibió para esta entrega → **revisión nativa: no disponible**, resultado tipado
  conservado; no se inventa PASS.
- Compensación según las reglas: verificador independiente lanzado sobre los ítems de alto
  riesgo nombrados (2 y 3). El cierre reporta el tier evaluado, las lentes y su razón, y
  cada check observado, como pide la preferencia del owner. Cuando el owner autorice los
  commits, el cambio puede rebanarse en work units y revisarse nativamente por partes.

### L9 — Verificación independiente: S1-S5 satisfechos, cero blockers (2026-11-30)

Verificador (`gentle-ai-verify`) sobre los ítems 2 y 3: **S1-S5 satisfechos**, ítems 2 y 3
satisfechos, probes propios: 36/36 feature + suite completa exit 0 + ruff/format limpios +
frontend 40/40 + build + lint; cero mutación del repo por la verificación.

**Sondas del verificador incorporadas como tests de regresión** (inline, integrador):
`test_el_hash_alterado_corta_la_descarga` extendido (integridad fallida no consume el OTP y la
sesión sigue viva tras restaurar el archivo) y nuevo
`test_el_token_del_portal_no_autoriza_endpoints_internos` (token del portal contra endpoint
interno → 401 con `WWW-Authenticate`). Ambos verdes al primer corrido: las propiedades ya
estaban implementadas; quedan pinnadas. `tests/test_portal.py` → 13/13; foco completo 37/37;
ruff check/format limpios.

**Advisories registrados como follow-ups (ninguno blocker, ninguno con input realista)**:

1. Fila `validado` legada (pre-feature, sin informe) acepta `reenviar-otp` y emite OTP sin
   PDF; la descarga daría 403 de sesión. Spec silente; las validaciones nuevas siempre
   co-crean el informe.
2. Broker Redis caído durante un envío fallido → `validar` responde 500 post-commit (PDF y
   OTP quedan conservados; el 200 se rompe sólo bajo fallo de infra).
3. Reenvío concurrente en la ventana de sesión (10 min): una sesión vieja puede consumir el
   OTP más nuevo. Spec silente sobre la interacción.
4. `_buscar_codigo` (lectura pura) corre antes del check de bloqueo: sin leak en la
   respuesta, sólo diferencia de timing.

### L10 — Prueba manual end-to-end sobre la API viva (2026-11-30)

Recorrido completo ejercitado a mano contra la API viva (uvicorn `--port 8001`, BD `sigemi`):
login bioquímico/admin → catálogos → paciente → ficha (campos obligatorios `motivo_consulta` y
`sintomas`) → muestra (crea el análisis) → `en_proceso` → `terminado` con hallazgos → `validar`
→ `entrega` con OTP vigente → mensaje en `backend/storage/outbox/whatsapp.jsonl` con el código
→ `POST /portal/validar` (DNI+OTP) → `GET /portal/informe/{token}` **200 `application/pdf`**
→ mismo código otra vez **403 «El código ya fue utilizado.»** → `reenviar-otp` tras descarga
**409** (precondición UC-DIAG-12 cumpliendo). Segundo `validar` sobre un análisis ya validado
rechazado por estado sin duplicar informe.

**Escenario vigente para prueba en navegador**: paciente DNI `30555777`, análisis
`caf30257-e2d9-4bda-a618-37c2bbcc3d7d`, código `AHNX73C9` (vence 07/12/2026; no consumido).

**Gap de entorno encontrado al probar (no es de esta feature)**: la cuenta sembrada
`bioquimico@sigemi.local` no tenía fila `profesional`, y **no existe endpoint ni script que
cree perfiles profesionales**; la ficha clínica y la muestra lo exigen (`400
campo="profesional"`). Se insertó un dato de prueba (`MN-0001`) directamente en la BD dev
porque no hay vía API. Requiere decisión de producto (UCE de gestión de profesionales): se
reporta, no se implementa acá.

**Nota de prueba**: el backoffice SPA sigue corriendo sobre `INITIAL_MOCK_DATA` (feature 07),
así que el paso «Validar» del flujo se ejercita por API; el portal público sí está cableado a
la API real.

**Hallazgo de entorno (puerto 8000)**: el puerto 8000 está ocupado por **Portainer**
(contenedor de otro proyecto, responde `Not found`), y la API corre en 8001 (así la levanta
el entorno de trabajo). El proxy de Vite apuntaba a 8000 (commit a939096), así que el sitio no
alcanzaba la API. Para la prueba en navegador se corrigió `frontend/vite.config.ts` → 8001
(cambio sin commit, pendiente de la decisión del owner sobre puerto canónico/proxy: el README
dice 8000 y el historial ya alternó entre 8000 y 8001). Verificado por el proxy: `POST
/api/v1/portal/validar` vía `localhost:5173` devuelve la sesión temporal.

### L8 — Aterrizaje en main (2026-12-03, integrador)

Gates observados en el árbol integrado antes del merge: `pytest` suite completa
exit 0 (incluye 7/7 de `test_rep_reportes.py` tras el fix de membresía del L0),
`ruff check .` y `ruff format --check .` limpios; frontend `npx tsc --noEmit`,
`npm run lint`, `npm test` (40/40) y `npm run build` exit 0.

Commits de la rama `feat/diag-emision-resultados` (merge `--no-ff` a `main`):

- T1-T3 (backend informes/OTP/notificaciones/portal): `ce591e0`
- T4 (frontend portal + entrega): `a81b72e`
- Estabilización de gates del aterrizaje: `85df4e7` (reportes membresía),
  `6b8bc8a` (pin VITE_API_BASE_URL), `c131661` (fix CORS_ORIGINS NoDecode)

Decisión de puerto registrada: la API nativa de desarrollo corre en **8001**
(Portainer ocupa el 8000 de la máquina), documentada en el README (`949b720`);
el doc de la feature 08 dejaba esa decisión como pendiente y queda resuelta por
el owner al aprobar este aterrizaje.

### L9 — Intento de review nativo y decision del owner (2026-12-03)

Assess del rango c330fd6..main: **risk high** (hot path `backend/app/core/security.py`),
`review_due=true`. Seleccion de lentes: `risk,resilience` (portal publico con tokens de
sesion y OTP; reintentos, expiracion y bloqueo Redis bajo fallo).

El START no abrio: la negociacion pide declarar el untracked (`paseo.json`) y la
submission exacta de su propio collect responde siempre `untracked inventory changed;
rerun status`, con repo estable y `review repair --preflight` limpio. Clasificado como
defecto aparente del provider Gentle AI; el owner decidio **continuar sin reportarlo**
(2026-12-03). El review del candidato queda pendiente, no declinado; los gates observados
de L8 se mantienen como evidencia de verificacion mientras el ciclo no reabra.

### L10 — Decision del owner D4: canal de notificacion (2026-12-03)

Registrado como asuncion aprobada por el owner: la notificacion de la 2.9.3 se entrega
**solo por WhatsApp**, siguiendo el glosario del nivel 1 (OTP enviado al paciente via
WhatsApp). El texto "(SMS/email)" de la seccion 2.9.3 queda como errata del propio doc de
requisitos que el owner corregira en su proxima edicion; no se implementa canal SMS ni
email. La lane L2 (cierre 2.9.3) debe limitar su alcance a la auditoria con fecha/hora/IP.

### L11 — Cierre 2.9.3: auditoria del portal con fecha, hora e IP (lane L2, 2026-12-03)

Alcance fijado por L10: solo la auditoria con fecha/hora/IP. Se cierra el hueco que A12
registro: el portal anonimo no escribia `auditoria`.

**Eventos cubiertos** (`app/api/v1/portal.py`, todos via `registrar_auditoria` con
`direccion_ip = client_ip(request)`, append-only):

- `POST /portal/validar` fallido (DNI correcto + codigo errado): fila `portal`/`consultar`
  sobre el analisis que cuenta el bloqueo Redis.
- `POST /portal/validar` exitoso: fila `portal`/`acceder` (nivel 3: «un inicio de sesion
  exitoso»).
- `GET /portal/informe/{token}` exitoso: fila `portal`/`consultar` sobre el
  `InformeResultados` entregado (nivel 3: «lecturas y exportaciones»), persistida en la
  misma transaccion que consume el OTP.

**Asuncion A18 (registrada acá; el integrador la formaliza en `## Specs`)**: nivel 3 exige
`auditoria.usuario_id` NOT NULL («quien ejecuto la accion auditada») y el paciente es
anonimo (ACT-04), asi que las filas del portal referencian al **bioquimico validador** —
el dueno de la cadena de emision y disparador del 2.9.3 — mientras `direccion_ip` lleva
el origen verdadero del evento. El catalogo cerrado de `accion` no tiene valor «intento
fallido»: se usa `consultar` porque nunca afirma una entrada (`acceder`) ni un bloqueo
que no ocurrio (`bloquear`). Un actor explicito para eventos anonimos (usuario nullable
o cuenta «portal») es decision de nivel 3, no de esta lane.

**Limites reportados (no pedidos por el cierre)**: un DNI que no corresponde a ninguna
emision no audita (S4: no revela ni cuenta); `423` bloqueado, `403` ya utilizado y `410`
expirado no auditan (el intento fallido auditado es el definido por el integrador: DNI
correcto + codigo errado); la sesion invalida no deja rastro (no hubo entrega). El
armado del bloqueo sigue solo en Redis; auditarlo como `bloquear` exigiria tocar
`portal_bloqueo.py`, superficie no asignada a esta lane.

**Verificacion del punto 3 del cierre**: la generacion del informe al validar ya dejaba
filas con actor + fecha/hora + IP (paso 11 de DIAG-04, commit `ce591e0`); el pin
`test_validar_audita_el_informe_y_el_otp` se extendio con fecha/hora/IP. `analisis.py`
no necesito cambios.

**Evidencia observada** (base del lane `sigemi_l2`, venv propio): RED→GREEN declarado —
3 tests nuevos en `tests/test_portal.py` fallando en RED (`assert 0 == 1`, sin fila) y
verdes tras el fix. `pytest -q` suite completa exit 0 (531); `ruff check .` limpio;
`ruff format --check .` 94 archivos formateados.

Archivos: `app/api/v1/portal.py` (auditoria del portal), `tests/test_portal.py` (3 tests
nuevos + helper `_auditorias_del_portal`), `tests/test_diag_informes.py` (pin extendido).
Rama `feat/l2-cierre-293`, sin push ni merge (queda para el integrador).

### L12 — Retry del review nativo: outcome tipado y findings de ambos lentes (2026-12-03)

El owner pidió reintentar el review (D3). El candidato completo excedió el presupuesto de
contexto (`lens_context_budget_exceeded`) y se dividió: se abrió transacción real sobre el
slice backend `ce591e0` (lineage `review-7cd5eb6dd382a4d0`, tier high, lentes
risk+resilience, consentimiento `granted` declarado). Hallazgo de config corregido por el
integrador: los agents de review instalados no tenían modelo asignado; se les asignó
`opencode-go/glm-5.3` y los reviewers corrieron completos. La CAPTURA nativa fue rechazada
por el transport ("active runtime not eligible for immutable receipt review"): los dos
slots quedaron declarados `unachievable` con causa registrada, autoridad preservada y
withdraw disponible. El owner decidió **continuar sin reportar** el defecto (2026-12-03,
segunda vez; distinto del defecto de negociación de L9).

Findings de los reviewers (informativos, NO admitidos como autoridad nativa; dos
corridas del lente risk y una del lente resilience, inspección completa de los 21 paths):

- **CRÍTICOS (resilience, causados por el candidato):** (1) el retry de WhatsApp reenvía el
  código capturado al encolar; si `reenviar-otp` rotó el código dentro de la ventana de
  backoff, el retry entrega un código muerto por ~31 min (`tasks/notificaciones.py:42`);
  (2) la exhaustión terminal de reintentos no persiste ni alerta nada: el OTP queda
  vigente-pero-no-entregado hasta 7 días sin señal visible (`tasks/notificaciones.py:44-49`);
  (3) el PDF usa Helvetica (latin-1 puro): un carácter fuera de latin-1 en texto libre
  rompe `validar` con 500 no manejado — regresión contra la línea base
  (`services/informes.py:136-180`).
- **RISK: cero BLOCKER/CRITICAL**; warnings de endurecimiento (WhatsApp fail-open sin
  guard de entorno, OTP como SHA-256 sin sal, token de descarga en URL y sesión no
  monouso, rotación de beat sin auditar — parcialmente mejorado por L2).

Decisión del integrador: los tres CRÍTICOS con causa determinista se corrigen en una
lane acotada (RED→GREEN, un writer); los WARNING quedan como follow-ups registrados.

### L13 — Corrección de los tres CRÍTICOS del review (2026-12-03)

Lane `feat/l13-rev08-correccion`, base `sigemi_l13`, venv propio. Alcance cerrado a los tres
CRÍTICOS de causa determinista que la entrada L12 atribuye al candidato; los WARNING y
SUGGESTION quedan como follow-ups registrados y no se tocaron.

**C1 — el reintento reenviaba un código muerto** (`app/tasks/notificaciones.py`). Los
argumentos de la tarea ya no llevan el código en claro: llevan `analisis_id` + `otp_id`. Al
ejecutar, la tarea consulta el token vigente del análisis; si la fila encolada ya no es la
vigente (truncada por `reenviar-otp` o por el beat, o usada), no envía nada y registra la
no-entrega (A20). Si sigue vigente, renueva el código con `emitir_otp` y envía ése: A2 guarda
sólo el SHA-256, así que el claro capturado al encolar es irrecuperable y «enviar el vigente»
sólo es posible renovándolo (A19). La renovación se revierte (`rollback`) antes de reintentar,
de modo que la fila encolada sigue vigente para el próximo intento. Se actualizaron los tres
emisores: `validar`, `reenviar-otp` y `expire_stale_tokens`.

**C2 — la exhaustión era invisible** (`app/tasks/notificaciones.py`). Se persiste el fallo
como fila de auditoría inmutable con el patrón del portal (A18): actor = bioquímico validador,
`accion = consultar` (el catálogo cerrado no tiene «fallo de entrega»), `entidad_afectada =
"Otp"`, `entidad_id` = fila del token y el motivo en `cambio_auditoria` (`campo =
"notificacion"`). Cubre las dos ramas: reintentos agotados y token reemplazado antes de
entregar. Sin validador no se inventa actor: se registra el error y no se escribe la fila.

**C3 — el PDF rompía con texto no-latin-1** (`app/services/informes.py`). El único punto de
layout translitera a latin-1 seguro antes de `multi_cell`: comillas tipográficas → rectas,
rayas → guion, elipsis → `...`, espacio duro → espacio, euro → `EUR`, y cualquier otro
carácter fuera de latin-1 se reemplaza (`errors="replace"`). El render nunca lanza por texto
libre, así que `validar` ya no responde 500 antes del commit.

**Asunciones registradas en esta lane** (el integrador las fusiona a `## Specs` si las
aprueba; la numeración continúa la del documento):

- **A19** — Entrega del reintento = renovación del token vigente. A2 hace irrecuperable el
  claro, por lo que la tarea no puede «reenviar el mismo código»: verifica que la fila
  encolada siga siendo la vigente y, en ese caso, emite una nueva (truncando la anterior, que
  nunca se entregó) y envía ésa. La fila encolada es la identidad de la entrega, no el
  secreto.
- **A20** — Señal de fallo de entrega = fila de `auditoria` con `accion = consultar`, actor =
  bioquímico validador (A18), entidad `Otp` y detalle en `cambio_auditoria`. No se inventa
  tabla ni estado nuevo; `consultar` no afirma una entrega que no ocurrió.
- **A21** — Saneo del PDF: tabla de transliteración para los glifos tipográficos conocidos y
  `replace` para el resto. No se embebe una fuente Unicode (A1 pina `fpdf2` con fuentes core;
  incrustar TTF sería un cambio de alcance).

**Evidencia observada** (base `sigemi_l13`, venv propio; RED antes del fix en cada caso):

- C1 RED: `test_el_reintento_se_encola_con_el_id_del_otp` → `ValueError: badly formed
  hexadecimal UUID string` (el código en claro llegaba donde se espera un UUID);
  `test_el_reintento_de_un_codigo_reemplazado_no_entrega_nada` → falla; el pin de rotación
  mostraba `'TXG75GK9' == '<uuid>'`. GREEN tras el fix.
- C2 RED: `assert senal is not None` → `None` en las dos ramas. GREEN tras el fix.
- C3 RED: `fpdf.errors.FPDFUnicodeEncodingException: Character "“" ... outside the range ...
  "helvetica"`. GREEN tras el fix; verificado además revirtiendo el fix con `git stash`
  (vuelve a fallar) y restaurándolo.
- `.venv/bin/python -m pytest tests/test_diag_informes.py tests/test_diag_otp.py
  tests/test_diag_analisis.py -q` → 29 passed, exit 0.
- `.venv/bin/python -m pytest -q` (suite completa) → 562 passed, exit 0.
- `.venv/bin/ruff check .` → All checks passed. `ruff format --check .` → 95 files already
  formatted.

**Desviación de superficie reportada**: `app/api/v1/analisis.py` se tocó (import de `Otp`,
firma de `_notificar_con_reintento` y sus dos llamadas) aunque no figuraba en la lista de
superficies permitidas. Sin ese cambio el enqueue seguiría enviando el código en claro por el
broker y C1 no quedaría cerrado en el camino real de `validar`/`reenviar-otp`. El cambio es
mínimo y no altera reglas ni contratos de respuesta.

Commits: `6b1ccfb` (C1), `62ef37c` (C2), `70a5de8` (C3). Sin push ni merge: queda para el
integrador.

### L13.1 — Enriquecimiento del C3 tras la segunda corrida del lente resilience (2026-12-03)

Una segunda corrida independiente del lente resilience convergió con la primera y aportó dos
precisiones sobre C3, ya aplicadas en `157bc9c`:

1. **El caso RED usa glifos clínicos reales**, no sólo comillas y raya: el hallazgo lleva
   comilla tipográfica, em dash, en dash, `U+2265` (≥) y `U+2022` (bullet), y la obra social
   un emoji sin equivalente latin-1. La tabla de saneo se extendió con `≥ → ">="`,
   `≤ → "<="` y `• → "-"`, para que un umbral clínico no quede como carácter de reemplazo;
   el resto sigue cayendo en `replace` y el render nunca lanza.
2. **Pin transaccional**: el render ocurre antes del `commit` de `validar`. Si la compilación
   lanza, la respuesta es `500` y, al cerrar la sesión sin commit (`get_db` sólo hace
   `close()`), el análisis conserva su estado previo —`terminado`, sin `fecha_validacion` ni
   validador— y no quedan filas de `informe_resultados` ni de `otp`. Nada queda congelado a
   medio cerrar y la validación puede reintentarse. Es un pin (verde desde el inicio): falla
   si alguien mueve el `commit` antes del render.

**Evidencia**: el caso ampliado es RED sin la extensión de la tabla (el stash deja sólo la
revisión `70a5de8` y la aserción de transliteración falla) y GREEN con ella.
`.venv/bin/python -m pytest` → **563 passed**, exit 0. `ruff check .` limpio;
`ruff format --check .` 95 archivos formateados.

Los WARNING adicionales que reportó esa corrida (rotación no atómica, WhatsApp síncrono de
10 s en el request path, OTP consumido antes de entregar, sin camino de reparación del
informe) **no son scope de esta lane**: quedan como follow-ups registrados por el integrador.
