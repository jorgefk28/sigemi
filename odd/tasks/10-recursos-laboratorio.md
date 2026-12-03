# 10 — Recursos de Laboratorio: Insumos (fase 1) y Residuos (fase 2)

**Objetivo**: planificar el subsistema LAB — los 16 UC de «Recursos de Laboratorio» del nivel 1
(§2.7.3.3 L723-871 y §2.8.3 L1959-2342) — en **dos fases** por decisión del owner (D3, Log L1):
fase 1 = stock de insumos reactivos (10 UC), que además **alimenta RF-09** — las alertas de stock
del Panel de Control dejan de ser pantalla demo; fase 2 = residuos químicos (6 UC), documentada
como fase futura de este mismo feature. Este documento es planificación y especificación:
**cero código de aplicación**. **Rama**: `feat/lab-fase1-<task>` por carril (este documento se
redactó en `feat/l4-lab-doc`). **Estrategia de entrega**: la fase 1 se activa sólo con
aprobación del owner del inventario de pantallas (paso 4 del plan de diseño); dentro de la fase,
commits por work unit. **Runner**: `pytest` + `ruff check` + `ruff format --check` desde
`backend/` con `.venv`; `npx tsc --noEmit` + `npm run lint` + `npm test` + `npm run build` desde
`frontend/`.

**Estado del esquema** (nota del encargo): el nivel 3 ya está migrado completo. Los modelos
existen y están cubiertos por el test de fidelidad: `backend/app/models/inventory.py`
(`categoria_insumo`, `ubicacion_almacenamiento`, `insumo`, `lote`, `movimiento_inventario`),
`backend/app/models/waste.py` (`categoria_residuo`, `instruccion_almacenamiento`,
`disposicion_final`, `residuo_quimico`, `reporte_residuos`, `reporte_inventario`) y
`backend/app/models/equipment.py` (`tipo_equipo`, `equipo`, `mantenimiento_equipo`), con sus
enums (`TipoMovimiento`, `LoteEstado`). **La fase 1 no requiere migraciones** salvo enmienda
demostrada contra el nivel 3, y toda enmienda es del integrador. Los candidatos a enmienda
detectados durante esta redacción son G1 y G5 (abajo).

**Equipos**: §2.7.3.3 no define ningún UC de equipos (no existen UC–LAB-15/16/18/19/20). Las
tablas de equipo del nivel 3 están migradas pero **sin UC no hay feature**: quedan fuera de ambas
fases y se reporta (hueco G6), no se inventa funcionalidad.

---

## Specs

Los `S#` cubren la fase 1 y citan el nivel 1 textualmente donde el texto importa. Respaldo de
cada uno: el UC de §2.7.3.3 y la UCE de §2.8.3 que lo define. Reglas transversales al final.

### S1 — Registrar ingreso de insumos (UC–LAB-01 · RF-10 · RF-18)

> **UCE–LAB-01** (L1961-1985), paso 2: «El sistema solicita el insumo, la cantidad, el número de
> lote, la fecha de vencimiento y la ubicación de almacenamiento.» Paso 4: «El sistema valida que
> el insumo esté activo y que la cantidad sea mayor a cero.» Paso 6: «El sistema registra el lote
> con su fecha de vencimiento.» Paso 7: «El sistema registra el evento en la tabla de auditoría.»
> Excepción paso 3: «Si el insumo no existe, el sistema ofrece crearlo (UC-LAB-06).» Excepción
> paso 6: «Si el lote ya existe, el sistema rechaza la operación o suma la cantidad al lote
> existente.» Precondición: «sesión activa con el rol de Administrador».
> **RF-18**: «El sistema debe permitir registrar lotes al ingresar insumos, con número de lote y
> fecha de vencimiento, y alertar sobre proximidad de vencimiento.»

**Alcance**: endpoint de ingreso (administrador) que crea o actualiza el lote, registra el
movimiento `ingreso` y audita; pantalla LAB-U06. Nivel 3: `lote` (L436-449) y
`movimiento_inventario` (L451-466).

**Criterio de aceptación**:

1. Sólo `administrador` (precondición; R2, `require_roles`).
2. Rechaza insumo inactivo y cantidad ≤ 0 con `400` + `campo` (paso 4; R3).
3. El insumo inexistente no se crea por atrás: la respuesta informa y la pantalla ofrece crearlo
   vía LAB-U04/UC-LAB-06 (excepción paso 3).
4. Lote duplicado (mismo `insumo_id` + `numero_lote`): aplica la asunción A2 (misma
   `fecha_vencimiento` → suma `cantidad_actual` y `cantidad_inicial`; distinta → `400
   campo="numero_lote"`). El «o» del nivel 1 queda abierto: requiere ratificación del owner (G2).
5. El ingreso **no escribe ninguna columna de stock**: el stock es derivado en consulta como
   Σ `lote.cantidad_actual` (decisión del nivel 3, L434).
6. Persiste lote y movimiento en una misma transacción; la auditoría registra `crear` (lote y
   movimiento) con paso 7 como respaldo.
7. Postcondición verificable: el stock del insumo queda incrementado exactamente en la cantidad
   ingresada y el movimiento queda vinculado al lote.

### S2 — Registrar retiro de insumos (UC–LAB-02 · RF-10 · RF-09 · RF-18)

> **UCE–LAB-02** (L1987-2011), paso 2: «El sistema solicita el insumo, la cantidad, el lote, la
> ubicación de origen y el análisis o práctica de destino.» Paso 4: «El sistema valida el stock
> disponible y el lote vigente (FIFO/FEFO).» Paso 6: «El sistema verifica el umbral mínimo y la
> fecha de vencimiento, y muestra la alerta si corresponde.» Excepciones paso 4: «Si el stock es
> insuficiente, el sistema rechaza la operación.» · «Si el lote está vencido, el sistema advierte
> y solicita confirmación.» Excepción paso 5: «Si el insumo está inactivo, el sistema rechaza la
> operación.» Precondición: Profesor, Bioquímico o Administrador.
> **RF-18**: «El sistema debe consumir primero el lote con vencimiento más próximo al realizar un
> retiro.»

**Alcance**: endpoint de retiro (profesor/bioquímico/administrador) con sugerencia FEFO,
validaciones, trazabilidad de destino y alerta posterior; pantalla LAB-U07.

**Criterio de aceptación**:

1. Roles `profesor`, `bioquimico`, `administrador` (precondición; R2).
2. La pantalla sugiere por defecto el lote con `fecha_vencimiento` más próximo con stock
   (RF-18/FEFO); el operador puede elegir otro lote (nivel 3 L449: el vencimiento **no** bloquea
   automáticamente su uso).
3. La validación de suficiencia es sobre el lote seleccionado; stock insuficiente → `400
   campo="cantidad"` (excepción paso 4). Asunción A3: el retiro se registra contra un único
   lote (`movimiento_inventario.lote_id`); no hay división automática entre lotes.
4. Lote vencido: advertencia explícita y confirmación antes de enviar (excepción paso 4); sin
   confirmación no hay request.
5. Insumo inactivo → rechazo (excepción paso 5).
6. Destino (paso 2): `analisis_id` (análisis existente, selector alimentado por el endpoint
   `GET /analisis` ya implementado) o `practica_educativa` (nivel 3 L459-463 y decisión L466:
   booleano, sin entidad «práctica» propia).
7. Deducción inmediata de `lote.cantidad_actual` y movimiento `retiro` en una misma transacción
   (paso 5).
8. La respuesta informa si el retiro deja el insumo bajo `umbral_minimo` o el lote en
   pre-vencimiento (paso 6, RF-09); no bloquea la operación.
9. Auditoría `crear` movimiento (paso 7).

### S3 — Consultar inventario (UC–LAB-05 · RF-10)

> **UCE–LAB-05** (L2061-2082), paso 2: «El sistema muestra el listado paginado de insumos.»
> Paso 3: «El usuario aplica filtros (nombre, tipo, próximos a vencer o agotar).» Paso 6: «El
> sistema muestra el detalle: stock, lotes, ubicaciones y movimientos.» Excepción paso 2: «No hay
> insumos registrados». Excepción paso 4: «No se encontraron insumos». Precondición:
> Administrador, Bioquímico/Doctor o Profesor.

**Alcance**: listado y detalle de insumos, sólo lectura, para los tres roles; pantallas LAB-U01
(P1) y LAB-U02 (P2).

**Criterio de aceptación**:

1. Los tres roles (precondición; R2).
2. Listado con la forma del repositorio `{items, total, limit, offset}`, `limit` 20 por defecto,
   tope 100. Filtros: `q` (nombre), `categoria_id` («tipo», paso 3), `estado` y el filtro de
   alerta `solo_alertas` (próximos a vencer o agotar; asunción A7).
3. El stock por insumo se deriva como Σ `lote.cantidad_actual` (nivel 3 L434); nunca se persiste.
4. Detalle (paso 6): stock total, lotes (`numero_lote`, `fecha_vencimiento`, `cantidad_actual`,
   `estado`), `ubicacion` y movimientos del insumo (enlace a LAB-U09 filtrada).
5. Estados vacíos textuales: «No hay insumos registrados» y «No se encontraron insumos»
   (excepciones pasos 2 y 4, literales del nivel 1).
6. Sólo lectura: ningún endpoint de escritura nace de esta pantalla; sin auditoría (la UCE no
   lista paso de auditoría; el silencio no se deduce).

### S4 — Gestionar catálogo de insumos (UC–LAB-06 · RF-17)

> **UCE–LAB-06** (L2084-2106), paso 4: «El usuario ingresa los datos (nombre, descripción,
> unidad de medida, categoría, umbral mínimo, ubicación).» Paso 5: «El sistema valida la
> unicidad del nombre y la coherencia de los datos.» Excepción paso 5: «Si el nombre ya existe,
> el sistema rechaza la operación y solicita otro nombre.» Excepción paso 6: «Si se desactiva un
> insumo con movimientos históricos, el sistema aplica baja lógica conservando los registros.»
> Postcondición: «Los insumos desactivados no reciben nuevos ingresos ni retiros, pero sus
> movimientos históricos se preservan.»

**Alcance**: CRUD de `insumo` con baja lógica (administrador); pantallas LAB-U03 (P1) y LAB-U04
(P3). Nivel 3: `insumo` (L419-434).

**Criterio de aceptación**:

1. Sólo `administrador` (precondición; R2).
2. Campos del paso 4 contra el nivel 3: `nombre`, `descripcion`, `unidad_medida`,
   `categoria_id`, `umbral_minimo`, `ubicacion_id`; `dias_alerta_vencimiento` con default 30
   (nivel 3 L430 y comentarios de LAB-08); `umbral_minimo` ofrece default 1 (comentarios de
   LAB-08: «stock mínimo = 1 unidad»).
3. Nombre único: validado en servicio → `400 campo="nombre"` (excepción paso 5; asunción A5: el
   nivel 3 no declara `unique` en `insumo.nombre`; un constraint de BD sería enmienda del
   integrador, mismo patrón ya reportado para `paciente.dni`).
4. Desactivar es baja lógica (`estado=inactivo`), audita `modificar` (nivel 2, decisión 4) y
   conserva movimientos históricos (excepción paso 6).
5. La postcondición se hace cumplir en los flujos de escritura: S1 rechaza ingresos de insumos
   inactivos (paso 4) y S2 rechaza sus retiros (excepción paso 5).

### S5 — Consultar trazabilidad de movimientos (UC–LAB-07 · RF-10)

> **UCE–LAB-07** (L2108-2128), paso 2: «El sistema solicita el insumo (opcional) y el rango de
> fechas.» Paso 4: «El sistema consulta y retorna la tabla cronológica de movimientos.» Paso 5:
> «El usuario puede filtrar o exportar el resultado.» Excepción paso 2: «Si el rango de fechas
> es inválido, el sistema rechaza la consulta.» Excepción paso 4: «Si no hay movimientos, el
> sistema informa.» Comentarios: «Filtrable por insumo, tipo de movimiento, rango de fechas,
> usuario.» Postcondición: tabla con «fecha, tipo de movimiento, usuario, cantidad, lote
> afectado, y análisis/práctica asociada».

**Alcance**: consulta cronológica de `movimiento_inventario` con filtros y exportación CSV;
pantalla LAB-U09 (P1). Los tres roles.

**Criterio de aceptación**:

1. Los tres roles (precondición; R2).
2. Filtros: `insumo_id`, `tipo_movimiento` (`ingreso`|`retiro`|`devolucion`), `usuario_id`,
   `fecha_desde`/`fecha_hasta`. Rango inválido (`desde > hasta`) → `400` (excepción paso 2).
3. Columnas de la postcondición, incluida la devolución referenciada
   (`devolucion_referencia_id`, nivel 3 L460) y el destino análisis/práctica.
4. Exportación CSV del resultado visible (paso 5), con BOM UTF-8 y `;` (convención del repo,
   feature 06). Sin persistencia de reporte: la UCE no registra reporte (asunción A9);
   `reporte_inventario` pertenece a S9.
5. Sin movimientos → estado vacío informado (excepción paso 4); sin auditoría de consulta.

### S6 — Configurar umbrales de alerta (UC–LAB-08 · RF-09)

> **UCE–LAB-08** (L2130-2152), paso 3: «El usuario modifica el umbral mínimo y los días de
> anticipación.» Paso 4: «El sistema valida que los valores sean mayores a cero.» Paso 6: «El
> sistema registra el evento en la tabla de auditoría.» Excepción paso 2: «Si el insumo no
> existe, el sistema informa.» Comentarios: «Umbrales por defecto: stock mínimo = 1 unidad,
> alerta de vencimiento = 30 días. El Administrador puede sobrescribirlos por insumo.»

**Alcance**: edición por insumo de `umbral_minimo` y `dias_alerta_vencimiento`
(administrador); pantalla LAB-U05 (diálogo P3 desde LAB-U02, que muestra los umbrales actuales
según paso 2).

**Criterio de aceptación**:

1. Sólo `administrador`; insumo existente (precondición; inexistente → 404, excepción paso 2).
2. Valida > 0 → `400` con `campo` (paso 4; R3).
3. Audita `modificar` (paso 6).
4. Postcondición: las alertas de S10 se calculan con los umbrales vigentes del insumo
   («El dashboard reflejará alertas cuando el stock esté por debajo del umbral o un lote esté
   dentro del período de pre-vencimiento»).

### S7 — Registrar devolución de insumos (UC–LAB-09 · RF-10)

> **UCE–LAB-09** (L2154-2176), precondición: «Debe existir un retiro previo registrado. La
> cantidad a devolver no puede superar la cantidad retirada.» Paso 5: «El sistema incrementa el
> stock y registra el movimiento de devolución.» Excepción paso 4: «Si la cantidad supera la
> cantidad retirada, el sistema rechaza la operación.» Excepción paso 5: «Si el lote original ya
> venció, el sistema advierte y registra la devolución como "Vencido — no utilizable".»

**Alcance**: devolución total o parcial de un retiro (profesor/bioquímico/administrador);
pantalla LAB-U08 (P3), con selector del retiro original.

**Criterio de aceptación**:

1. Roles `profesor`, `bioquimico`, `administrador` (Actor del UC–LAB-09, §2.7.3.3 L799; R2).
2. El selector lista retiros (`tipo_movimiento=retiro`) con saldo devolvible = cantidad del
   retiro − Σ devoluciones que lo referencian.
3. Cantidad ≤ saldo devolvible → si no, `400 campo="cantidad"` (precondición + excepción
   paso 4).
4. Movimiento `devolucion` con `devolucion_referencia_id` al retiro original e incremento del
   stock del lote en la misma transacción (paso 5; nivel 3 L460).
5. Lote vencido: advierte y registra «Vencido — no utilizable». Nivel 3 no tiene columna para
   esa marca → asunción A1 (derivación en lectura + aviso en la respuesta; enmienda = G1, del
   integrador si el owner exige persistir el estado histórico).
6. Auditoría `crear` movimiento (paso 6).

### S8 — Categorías de insumos y ubicaciones de almacenamiento (UC–LAB-12 · RF-17)

> **UCE–LAB-12** (L2224-2246), paso 4: «El usuario ingresa los datos (nombre, descripción).»
> Excepción paso 5: «Si el nombre ya existe, el sistema rechaza la operación y solicita otro
> nombre.» Excepción paso 6: «Si se desactiva una categoría con insumos asociados, el sistema
> aplica baja lógica conservando los registros.»
> **RF-17** (L279-283): «El sistema debe permitir al Administrador gestionar las categorías de
> insumos, ubicaciones de almacenamiento y categorías de residuos.»

**Alcance**: catálogos de `categoria_insumo` y `ubicacion_almacenamiento` (fase 1; categorías de
**residuos** son fase 2). Pantallas LAB-U10 y LAB-U11 (P6). Nivel 3: L401-408 y L410-417.

**Criterio de aceptación**:

1. Mutaciones sólo `administrador` (RF-17 «el Administrador gestiona»; R2). La **lectura** de
   ambos catálogos está disponible para los tres roles: los consumen los selectores de S1, S2,
   S4 y el filtro «tipo» de S3 (asunción A6).
2. Categoría: `nombre` único (nivel 3 L406 `varchar unique` + excepción paso 5), `descripcion`;
   baja lógica conservando insumos asociados (excepción paso 6).
3. Ubicaciones: respaldo **directo de RF-17** — ningún UC dedicado existe (hueco declarado G4,
   no un requisito faltante); campos `nombre`, `descripcion`, `estado`. Catálogo compartido con
   equipos (nivel 2 §3, L186): fase 1 sólo lo usa el inventario.
4. Auditoría `crear`/`modificar` (paso 6); la baja lógica audita `modificar` (nivel 2,
   decisión 4).

### S9 — Generar reporte de inventario (UC–LAB-13 · RF-10 · RF-09)

> **UCE–LAB-13** (L2248-2270), paso 1: «El usuario ingresa al módulo de Reportes.» Paso 4: «El
> sistema consulta y consolida los datos.» Paso 5: «El sistema genera el reporte en formato PDF
> o CSV.» Paso 6: «El sistema registra el reporte y el evento en la tabla de auditoría.»
> Excepción paso 4: «Si no hay datos para el período, el sistema informa.» Excepción paso 5:
> «Si el formato no es válido, el sistema rechaza la operación.» Descripción: «stock actual,
> movimientos del período, insumos bajo umbral y próximos a vencer». Actor: Administrador,
> Bioquímico/Doctor.

**Alcance**: tipo «Inventario» del generador REP-U01 (feature 06) — **no es pantalla propia**
(«módulo de Reportes», paso 1). Persiste `reporte_inventario` (nivel 3 L533-545; decisión
cerrada L649) y audita.

**Criterio de aceptación**:

1. Roles `bioquimico` y `administrador` — **no** profesor (Actor del UC; declarado para evitar
   la deducción por «rol autorizado»).
2. Se habilita el tipo `inventario` en `reportes.py`: pasa de `TIPOS_PENDIENTES` a
   `TIPOS_DISPONIBLES` (hoy L37-38); el 400 actual («depende de un subsistema que todavía no
   tiene datos») desaparece para ese tipo.
3. Previsualización con el contenido de la descripción: stock actual, movimientos del período,
   insumos bajo umbral y próximos a vencer.
4. Exportación `csv` (BOM UTF-8 y `;`, convención de REP) o `pdf` (`fpdf2` ya pinneada por la
   feature 08; sin dependencia nueva). Formato inválido → `400` (excepción paso 5).
5. **A diferencia del reporte clínico** (feature 06: el historial de exportaciones quedó fuera
   de alcance por silencio de UCE-REP-01), la UCE-LAB-13 paso 6 sí manda registrar: cada
   exportación persiste una fila de `reporte_inventario` (`usuario_id`, `rango_fecha_inicio`,
   `rango_fecha_fin`, `ruta_archivo`, `fecha_generacion`) y audita `crear`.
6. Sin datos en el período → informa y detiene el flujo (excepción paso 4, textual).
7. Ruta del archivo: setting nuevo de almacenamiento → G5; `config.py` es del integrador
   (asunción A10: `backend/storage/reportes/`, `ruta_archivo` relativa, patrón de la feature 08
   con informes).

### S10 — Consultar alertas de stock y vencimiento (UC–LAB-17 · RF-09 · UCE–REP-02)

> **UCE–LAB-17** (L2298-2317), paso 1: «El usuario ingresa al panel de control o al módulo de
> Inventario.» Paso 3: «El sistema muestra la lista de alertas: insumos bajo umbral y lotes por
> vencer.» Pasos 4-5: selecciona una alerta → «El sistema muestra el insumo, el stock actual, el
> lote y la fecha de vencimiento.» Excepción paso 2: «No hay alertas de stock o vencimiento».
> **RF-09** (L231-235): «El sistema debe mostrar alertas visuales dentro del panel de control
> (dashboard) cuando el inventario de un reactivo alcance un umbral mínimo o se acerque a su
> fecha de vencimiento.»
> **UCE–REP-02** (L2516-2535), paso 3: «El sistema muestra las tarjetas de indicadores y las
> alertas.»

**Alcance**: endpoint único de alertas consumido por **dos** entradas: la tarjeta «Alertas de
stock» del Panel de Control (REP-U02, feature 06 — deja de ser demo: hoy `PanelControlView`
muestra una fila hard-codeada) y la vista LAB-U12 (P1, módulo de Inventario). El endpoint
permite los tres roles (precondición de LAB-17); la entrada del panel queda además restringida
por la precondición propia de UCE-REP-02 (bioquímico/administrador), que la UI ya hace cumplir.

**Criterio de aceptación**:

1. La alerta de stock baja se calcula como stock derivado (Σ `lote.cantidad_actual`) ≤
   `umbral_minimo` del insumo; la de vencimiento como `lote.fecha_vencimiento` dentro de
   `dias_alerta_vencimiento` del insumo (S6 fija ambos umbrales; nivel 3 L429-430).
2. Respuesta con la forma de listado del repo (`{items, total, limit, offset}`); cada ítem
   discrimina el tipo de alerta y lleva insumo, stock actual, lote y fecha de vencimiento (pasos
   4-5: el detalle navega a LAB-U02).
3. Vacío textual: «No hay alertas de stock o vencimiento» (excepción paso 2) en LAB-U12; el
   panel muestra su estado «Sin datos disponibles» (UCE-REP-02 excepción paso 2).
4. Sin escritura ni auditoría (postcondición: «Operación de solo lectura»).

### Reglas transversales de la fase 1

- **Roles**: el catálogo cerrado del repo mapea «Bioquímico/Doctor» → `bioquimico`,
  «Profesor» → `profesor`, «Administrador» → `administrador`; acumulativos (nivel 2 §6.2).
  Permiso chequeado en backend; la UI sólo oculta (R2).
- **Contrato de respuesta**: todo error 4xx/5xx `{"detail": "..."}` en español; validación por
  campo → `400` con `campo`; listados `{items, total, limit, offset}` con `limit` 20 / tope
  100; `q` para búsqueda libre. Filtros nombrados por la columna del nivel 3.
- **Auditoría**: sólo las UCE que listan paso de auditoría auditan (LAB-01/02/06/08/09/12/13);
  las consultas (05/07/17) no — el silencio no se deduce (mismo criterio que A11 de la feature
  04). La baja lógica audita `modificar` (nivel 2, decisión 4). `usuario_id` NOT NULL: todos los
  eventos tienen actor de sesión.
- **Nomenclatura**: dominio en español (`insumo`, `lote`, `movimiento_inventario`); router
  propuesto por subsistema: `app/api/v1/inventario.py` (fase 2 agregaría `residuos.py`).
- **Sin migraciones**: todos los endpoints y pantallas de S1-S10 viven sobre tablas ya migradas.
  Cualquier divergencia demostrada contra el nivel 3 se reporta y es enmienda del integrador.

### Supuestos y huecos (registrados, no silenciosos)

Asunciones — nivel 1/3 silente; el carril que implementa las congela con tests:

| ID | Decisión | Por qué |
|---|---|---|
| A1 | «Vencido — no utilizable» (UCE-LAB-09 exc. paso 5) se **deriva en lectura** (devolución cuyo lote está vencido) y se advierte en la respuesta; no se persiste estado nuevo | Nivel 3 no tiene columna para esa marca; la alternativa es enmienda (G1) |
| A2 | Lote duplicado al ingresar: mismo (`insumo_id`, `numero_lote`) con igual `fecha_vencimiento` suma `cantidad_actual` y `cantidad_inicial`; con fecha distinta, `400 campo="numero_lote"` | La excepción paso 6 de UCE-LAB-01 dice «rechaza **o** suma»: el nivel 1 deja la elección abierta (G2); requiere ratificación del owner |
| A3 | El retiro se valida y registra contra **un único lote**; sin división automática entre lotes | `movimiento_inventario.lote_id` es FK simple (L456) y la UCE pide «el lote» (paso 2); el nivel 1 no describe reparto multi-lote |
| A4 | `lote.estado` se mantiene en las escrituras: `agotado` al llegar `cantidad_actual` a 0; `vencido` si al escribir ya estaba vencido. Las alertas y FEFO **no** dependen de la columna sino de `fecha_vencimiento`/`dias_alerta_vencimiento` | Ningún UCE describe la transición del estado del lote; la fuente de verdad de las alertas son las fechas (RF-09/LAB-08) |
| A5 | Unicidad de `insumo.nombre` validada en servicio | Nivel 1 la exige (UCE-LAB-06 exc. paso 5); nivel 3 no declara `unique` en `insumo.nombre`. Un constraint de BD es enmienda aditiva del integrador (mismo patrón reportado para `paciente.dni` en 04/L5) |
| A6 | Categorías y ubicaciones se **leen** con los tres roles; mutaciones sólo administrador | RF-17 dice «el Administrador gestiona» para las mutaciones; los selectores/filtros de S1-S4 las consumen con roles menores |
| A7 | El filtro de alerta del inventario es un único parámetro combinado `solo_alertas` | UCE-LAB-05 paso 3 dice «próximos a vencer **o** agotar»; un parámetro cubre el «o» |
| A8 | Rutas de API propuestas: `/api/v1/insumos`, `/insumos/{id}`, `/insumos/{id}/umbrales`, `/insumos/alertas`, `/categorias-insumos`, `/ubicaciones-almacenamiento`, `/movimientos-inventario` (+ `/exportar`), y el tipo `inventario` bajo `/reportes/{tipo}` | Contrato draft; se congela en la tarea que implementa cada S (precedente: los endpoints se fijan en el doc y las pantallas los consumen) |
| A9 | El export de trazabilidad no persiste reporte | UCE-LAB-07 paso 5 no registra reporte; `reporte_inventario` respalda LAB-13 (nivel 3 L533-545) |
| A10 | Archivo del reporte de inventario en `backend/storage/reportes/`, `ruta_archivo` relativa, con setting pedido al integrador | `config.py` es del integrador (G5); patrón ya usado por `informes_dir` (feature 08) |

Huecos — reportados, no resueltos acá:

| ID | Hueco | Requiere |
|---|---|---|
| G1 | Nivel 3 sin columna para «Vencido — no utilizable» de la devolución (A1) | Enmienda del nivel 3 + migración aditiva → **integrador**, sólo si el owner exige el estado histórico exacto |
| G2 | «Rechaza **o** suma» del lote duplicado: elección abierta en el propio nivel 1 (A2) | Ratificación del owner para activar fase 1 |
| G4 | Ubicaciones de almacenamiento sin UC dedicado | Nada para implementar (respaldo directo RF-17); se declara para no inventar un UC |
| G5 | Ruta de almacenamiento del reporte de inventario (setting nuevo) | **Integrador** (`config.py` tiene dueño único) |
| G6 | Tablas de equipo migradas sin ningún UC en §2.7.3.3 | Decisión de producto: o se redactan UC de equipos en el nivel 1, o las tablas quedan sin feature; fuera del alcance de LAB 10 |

---

## Screens

**Estado: DRAFT — pendiente de aprobación del owner** (paso 4 del plan de diseño). Ninguna
pantalla se implementa sin especificación aprobada; el paso 3 (plantilla completa por pantalla)
se hace por iteración al activarse la fase, empezando por las dos que fijan patrón.

«Insumos y Stock», «Control de Residuos» y el «Panel de Control» **ya existen como demo**
(`frontend/src/screens/sigemi/InsumosView.tsx` y `ResiduosView.tsx` sobre SEED en memoria;
`components/PanelControlView.tsx` con alertas hard-codeadas). La demo no es fuente de diseño
(`AGENTS.md` §Screen and design authority): estas especificaciones son la autoridad y las
vuelven reales. La implementación vive en `frontend/src/features/inventario/` (precedente:
`features/recepcion/`, `features/reportes/`).

Derivación (pasos 0-2 del plan): 10 UC de fase 1 → **12 pantallas** + **1 extensión de pantalla
ajena** (REP-U01, feature 06) + **1 costura de panel** (REP-U02). Ninguna UCE de fase 1 es
WhatsApp ni automática: todas generan pantalla.

| Pantalla | Nombre | Patrón | UCE que cubre |
|---|---|---|---|
| **LAB-U01** | Inventario (listado de insumos) | P1 | 05 (1-4); 17 (entrada módulo); 08 (1) |
| **LAB-U02** | Detalle de insumo | P2 | 05 (5-6); 17 (4-5); 08 (2) |
| **LAB-U03** | Catálogo de insumos | P1 | 06 (1-3, 7) |
| **LAB-U04** | Formulario de insumo (alta/edición) | P3 | 06 (4-7); 01 exc. paso 3 (crear dentro del flujo) |
| **LAB-U05** | Umbrales de alerta (diálogo) | P3 | 08 (2-7) |
| **LAB-U06** | Registrar ingreso | P3 | 01 (1-8) |
| **LAB-U07** | Registrar retiro | P3 | 02 (1-8) |
| **LAB-U08** | Registrar devolución | P3 | 09 (1-7) |
| **LAB-U09** | Trazabilidad de movimientos | P1 | 07 (1-5) |
| **LAB-U10** | Categorías de insumos | P6 | 12 (1-7) |
| **LAB-U11** | Ubicaciones de almacenamiento | P6 | RF-17 (sin UC dedicado, G4) |
| **LAB-U12** | Alertas de stock y vencimiento | P1 | 17 (1-5) |

Por qué **dos** listados de insumos (LAB-U01 y LAB-U03): el nivel 1 nombra dos módulos con
precondiciones distintas — «módulo de Inventario» (UCE-LAB-05, los tres roles, lectura) y
«módulo de Catálogos» (UCE-LAB-06, administrador, CRUD). Colapsarlos mezclaría una superficie
de escritura de administrador dentro de una pantalla que todo rol lee.

**Especificaciones que no cierran todavía**:

| Pantalla | Bloqueo |
|---|---|
| LAB-U06 | G2/A2: la regla de lote duplicado no cierra sin ratificación del owner |
| LAB-U08 | G1/A1: «Vencido — no utilizable» sin materialización decidida |
| REP-U01 tipo «Inventario» | G5: ruta de almacenamiento del archivo (setting del integrador) |

**Orden de especificación** (plan §9: primero las pantallas que fijan patrón): **LAB-U01 (P1)** y
**LAB-U07 (P3)** — el retiro es el flujo de frecuencia «Alta» y no tiene huecos abiertos —,
después **LAB-U02 (P2)**, y recién entonces se instancian las demás del mismo patrón sin
rediseño.

---

## Tasks

| ID | Tarea | Specs | Ruta | Estado |
|---|---|---|---|---|
| T1 | Backend catálogos LAB: `categorias-insumos`, `ubicaciones-almacenamiento` y CRUD de `insumos` con baja lógica | S4, S8 | `app/api/v1/inventario.py` (nuevo) + `app/schemas/` + `app/services/` | ✅ (lane backend: `categorias_insumos.py`, `ubicaciones.py`, `insumos.py`) |
| T2 | Backend de movimientos: ingreso de lote, retiro FEFO, devolución referenciada y trazabilidad con export CSV | S1, S2, S5, S7 | idem | ✅ (lane backend) |
| T3 | Backend de alertas y umbrales: `PATCH /insumos/{id}/umbrales` + `GET /insumos/alertas` | S6, S10 | idem | ✅ (lane backend) |
| T4 | Backend del reporte de inventario: tipo `inventario` en `/reportes` (sale de `TIPOS_PENDIENTES`), persistencia `reporte_inventario` + auditoría, export CSV/PDF | S9 | `app/api/v1/reportes.py` (extensión) | ✅ (lane backend, autorizada por el integrador) |
| T5 | Pantallas P1/P2: LAB-U01, LAB-U02, LAB-U09, LAB-U12 | S3, S5, S10 | `frontend/src/features/inventario/` | ✅ |
| T6 | Pantallas P3: LAB-U04, LAB-U05, LAB-U06, LAB-U07, LAB-U08 | S1, S2, S4, S6, S7 | idem | ✅ |
| T7 | Pantallas P6: LAB-U10, LAB-U11 | S8 | idem | ✅ |
| T8 | Costura con REP: habilitar tipo «Inventario» en REP-U01 y cablear la tarjeta «Alertas de stock» de REP-U02 al endpoint real | S9, S10 | `features/reportes/`, `features/dashboard/` (superficie de la feature 06) | ◐ tarjeta REP-U02 cableada; el tipo `inventario` de REP-U01 ya tiene backend (T4 ✅) y queda del lado de la feature 06 |

**Entrega de pantallas (2026-12-03, rama `feat/lab-fase1-pantallas`)**: las 12 pantallas viven en
`frontend/src/screens/sigemi/` — no en `frontend/src/features/inventario/` — porque así las
consumen `Workspace.tsx` y `ResiduosView.tsx` sin tocar la costura del integrador (precedente:
`UsuariosView`, `AuditoriaView`, `ReportesView`). Módulos exportados: `InsumosView` (default, con
el router del módulo y LAB-U01/U02), `TrazabilidadMovimientos` (LAB-U09),
`AlertasInventario` (LAB-U12), `Ingreso`, `Retiro`, `Devolucion`, `Umbrales`, `InsumoForm`
(LAB-U04/U05/U06/U07/U08), `CatalogoInsumos` y `CatalogosSimples` (LAB-U03/U10/U11).
`InsumosView` conserva el export `ANALISIS_SEL` del que depende `ResiduosView` (fase 2).

**Risk**: T1-T3 → ítem 3 (contrato nuevo que consumen las pantallas LAB; sin cambio de esquema
ni datos). T4 y T8 → ítem 3 fuerte: extienden un contrato que la feature 06 ya publicó
(`/reportes/{tipo}`) y tocan superficie ajena (REP-U01/REP-U02) → el integrador coordina. Ítem
1: **ninguna migración** (salvo enmienda demostrada, G1/G5 → integrador). Ítem 2: sin superficie
de seguridad nueva (roles del catálogo cerrado, chequeados en backend).

### Fase 2 (planificada, no activada)

Residuos químicos — 6 UC: **UC–LAB-03** Registrar Generación de Residuos (RF-11) ·
**UC–LAB-04** Generar Reporte de Residuos (RF-12, mensual) · **UC–LAB-10** Gestionar Categorías
de Residuos (RF-17) · **UC–LAB-11** Consultar Registro de Residuos (RF-11) · **UC–LAB-14**
Registrar Disposición Final de Residuos (RF-19) · **UC–LAB-21** Modificar Registro de Residuos
(RF-11). Sus modelos ya existen (`models/waste.py`), su reporte tiene tabla propia
(`reporte_residuos`) y su costura ya está preparada (tipo `desechos` en `reportes.py`). No se
derivan Specs/Screens/Tasks hasta que el owner active la fase: diseñarla ahora sería cascada
(plan §7).

---

## Log

### L1 — Decisión del owner D3: LAB en dos fases (2026-12-03)

D3 → opción B: LAB se planifica en DOS FASES. Fase 1: los 10 UC de insumos (alimenta RF-09
Alertas de Stock en Panel de Control, que deja de ser pantalla demo). Fase 2: los 6 UC de
residuos, documentados como fase futura del mismo feature.

Transmitida por el integrador al carril L4 como verbatim del contexto de decisión, junto con el
inventario del nivel 1 verificado por el integrador (16 UC-LAB: 01-14, 17, 21) y el encargo:
redactar este feature doc — Specs por UC con cita del nivel 1, screens draft derivados de los
UC con patrón del conjunto compartido, tasks por work unit, fase 2 como sección corta no
activada, nota de que los modelos ya existen y la fase 1 no requiere migraciones salvo enmienda
(toda enmienda es del integrador), y este L1. Carril: rama `feat/l4-lab-doc`, cero código.

### L2 — L4 redacta el documento (2026-12-03)

Lecturas verificadas para la redacción: nivel 1 §2.7.3.3 (L723-871, los 16 UC exactos del
inventario del integrador) y §2.8.3 (L1959-2342); RF-09/10/11/12/17/18/19 (L231-295);
UCE-REP-02 (L2516-2535, el Panel de Control que consume RF-09); nivel 3 «Inventario», «Residuos
Químicos», «Gestión de Equipos» y decisión cerrada 1 (L399-591, L649); nivel 2 §3 y §6; modelos
ya migrados (`models/inventory.py`, `waste.py`, `equipment.py`, enums) y `reportes.py` con
`TIPOS_PENDIENTES = ("inventario", "desechos")`.

Sin gates de código: el work unit es un documento, no toca `backend/` ni `frontend/`; ningún
comando de pytest/ruff/vitest aplica. Verificación: cada S y cada pantalla cita archivo y líneas
de la fuente que la respalda.

Asunciones registradas A1-A10; huecos G1, G2, G4, G5 y G6 (equipos sin UC). Para activar la fase
1 se requiere: (1) ratificación de D3 como opción ejecutada y aprobación del inventario de
pantallas draft, (2) ratificación de G2 (regla de lote duplicado), (3) decisión de G1 (marca
«Vencido — no utilizable»: derivación o enmienda) y (4) el setting de G5 (integrador).

---

### L3 — Decisiones del owner: fase 1 ACTIVADA (2026-12-03)

El owner revisó y decidió: **D2a** — inventario de pantallas **aprobado** («Draft
aprobado»): las 12 pantallas de `## Screens` dejan de ser draft y la fase 1 se activa.
**D2b** — G1 resuelto por **derivación en lectura**: un lote con `fecha_vencimiento`
pasada no es seleccionable para retiro; sin columna de estado de utilización ni
migración (si el negocio algún día necesita marcar lotes no vencidos como no
utilizables, la enmienda de nivel 3 se agrega entonces). **D2c** — G2 ratificado como
**A2**: número de lote repetido con el mismo vencimiento suma cantidades; con
vencimiento distinto se rechaza (sumar sobre otro vencimiento mentiría en el cálculo
FEFO de RF-18).

Con esto las lanes de construcción (backend fase 1 y pantallas) quedan autorizadas.
G5 (setting de ruta de reportes) es decisión del integrador y se fija en la tarea que
implemente S9.

### L4 — Pantallas fase 1 entregadas (2026-12-03, rama `feat/lab-fase1-pantallas`)

Las 12 pantallas de `## Screens` (D2a) implementadas sobre el puente A-17 y el contrato A8,
sin tocar `App.tsx`, `Workspace.tsx`, `ResiduosView.tsx`, backend ni `config.py`. Cliente en
`frontend/src/api/insumos.ts`; puente en `frontend/src/data/insumos.ts` (filas reales por
encima del dataset demo, deduplicadas por nombre; escrituras API-first con fallback demo).
La tarjeta «Alertas de stock» de REP-U02 consume `GET /insumos/alertas` y dejó de ser
hard-codeada; REP-U01 tipo `inventario` queda pendiente de T4 (backend) y del integrador.

**Cierre (todos verdes, desde `frontend/`)**:
`npx tsc --noEmit`: sin salida · `npm run lint`: 0 errores, 0 warnings ·
`npm test`: 11 archivos, 83 tests · `npm run build`: dist generado (2.31 s).

**Supuestos y desviaciones a ratificar (no edité `## Specs`)**:

- **A8 refinado** — el movimiento no puede llevar `analisis_codigo`: `analisis_micologico`
  (nivel 3 L153-184) no tiene columna `codigo`; el listado compone `analisis_destino` con el
  paciente y el tipo. Los «MIC-2026-####» son artefacto del dataset demo.
- **«Tipo» del filtro (UCE-LAB-05 paso 3)** se implementa como `categoria_id`, única
  clasificación del nivel 3; no hay columna `tipo` en `insumo`.
- **Vencimiento dentro de la ventana incluye lotes ya vencidos** (S10.1: días negativos están
  «dentro de `dias_alerta_vencimiento`»): alertan como «Vencido» en LAB-U12 y en el filtro
  `solo_alertas`; no son seleccionables para retiro (D2b).
- **Materialización mínima del demo**: ingreso, insumo, categoría, ubicación y umbrales crean
  su fila real si la fila era demo (patrón `asegurarId` de pacientes); retiro y devolución sobre
  lotes demo quedan locales porque el servidor no tiene ese lote y fabricar ingresos inflaría el
  stock. Al primer ingreso real el insumo se materializa y el flujo pasa a real.
- **Payloads enviados al contrato A8**: ingreso
  `{tipo_movimiento:'ingreso', insumo_id, numero_lote, fecha_vencimiento, cantidad, ubicacion_id}`;
  retiro `{tipo_movimiento:'retiro', lote_id, cantidad, analisis_id|practica_educativa,
  ubicacion_id}`; devolución `{tipo_movimiento:'devolucion', devolucion_referencia_id, cantidad,
  ubicacion_id}`; umbrales `PATCH /insumos/{id}/umbrales {umbral_minimo,
  dias_alerta_vencimiento}`; reactivación `PATCH /insumos/{id} {estado:'activo'}`.
- **Unidad de medida bloqueada** cuando el insumo ya tiene lotes o movimientos (coherencia del
  paso 5 de UCE-LAB-06); el nombre único se valida en el servicio y además en la UI.
- **Export de trazabilidad** por `GET /movimientos-inventario/exportar` (CSV con BOM y `;`), sin
  persistir `reporte_inventario` (A9).

---

---

### L5 — Backend T1: catálogos LAB y CRUD de insumos (lane backend, 2026-12-03)

Rama `feat/lab-fase1-backend`, base propia `sigemi_labbe` (alembic head, sin migraciones
nuevas — el esquema nivel 3 ya estaba completo). Entregado S8, S3 y S4: routers nuevos
`app/api/v1/categorias_insumos.py`, `ubicaciones.py`, `insumos.py` (nombres libres
autorizados; NO se tocó `catalogos.py` — las categorías de insumos viven en su propio
módulo con ruta A8), más `app/schemas/insumos.py`, `app/schemas/movimientos.py` (esquemas
de toda la fase 1), `app/services/insumos.py` y `app/services/alertas.py`.

Decisiones congeladas al implementar (todas derivadas de S3/S4/S8 y D2b, sin reglas
nuevas): stock siempre derivado en lectura como Σ `lote.cantidad_actual`; el detalle
(`/insumos/{id}`) expone por lote `vencido`/`seleccionable` derivados en lectura y
`lote_sugerido` FEFO (RF-18), con los lotes vencidos no seleccionables (D2b);
`PATCH /insumos/{id}` no acepta `estado` (la baja lógica es la única transición, patrón
del catálogo clínico, sin reactivación — nivel 1 silente); unicidad de nombre
case-insensitive en servicio (A5), y referencias FK inexistentes en body → `400` +
`campo` (precedente `analisis.py`).

Nota para la lane de pantallas: las cantidades viajan como string decimal JSON
(`"2.50"`, serialización pydantic de `Decimal`/NUMERIC) — sin pérdida de precisión, el
SPA debe parsearlas.

Costura pendiente del integrador: `router.py` aún no incluye los cuatro módulos LAB;
los tests los montan transitoriamente con un guard idempotente (`_montar_rutas_lab`)
que se vuelve no-op cuando la costura real exista. Módulos a incluir:
`insumos`, `categorias_insumos`, `ubicaciones`, `movimientos`.

Verificación: `.venv/bin/python -m pytest tests/test_lab_catalogos.py
tests/test_lab_insumos.py` → 21 passed; `ruff check .` y `ruff format --check .` en
verde desde `backend/`.

---

### L6 — Backend T3: umbrales y alertas RF-09 (lane backend, 2026-12-03)

Entregado S6 y S10: `PATCH /api/v1/insumos/{id}/umbrales` (valida > 0 con `campo`,
404 para insumo inexistente, audita `modificar`) y `GET /api/v1/insumos/alertas`
(lectura para tres roles, `{items,total,limit,offset}`, sin auditoría ni escritura).

Lectura congelada de «dentro de `dias_alerta_vencimiento`» (S10 criterio 1): la
ventana de vencimiento **no tiene cota inferior** — un lote ya vencido con stock es el
caso extremo de la misma alerta y viaja con `vencido: true`; ocultarlo dejaría stock
inutilizable invisible (D2b lo hizo no seleccionable, no invisible). La alerta de
stock es Σ `lote.cantidad_actual` ≤ `umbral_minimo` e incluye el agotado (un insumo
sin lotes está bajo su mínimo). Ambas alertas se calculan sólo sobre insumos
**activos** (postcondición LAB-06: el desactivado no compra ni se dispone). El feed
ordena vencimientos por urgencia creciente y después stocks por nombre, con paginación
sobre el feed mezclado. Si el owner prefiere la ventana estrictamente futura
(`hoy ≤ vencimiento ≤ hoy + días`), es un cambio de una línea en
`services/alertas.py`.

Verificación: `pytest tests/test_lab_alertas.py` → 9 passed; ruff check/format en
verde.

---

### L7 — Backend T2: movimientos con FEFO, A2/D2b/A3/A4/A1 (lane backend, 2026-12-03)

Entregado S1, S2, S5 y S7 sobre `app/api/v1/movimientos.py` +
`app/services/movimientos.py`:

- `POST /movimientos-inventario/ingresos` (sólo administrador): crea o refuerza el
  lote y registra el movimiento en la misma transacción, auditando `crear` lote +
  `crear` movimiento (paso 7). Insumo inexistente → `400 campo="insumo_id"` con el
  texto que ofrece UC-LAB-06 (excepción paso 3); cantidad ≤ 0 y ubicación inexistente
  con su `campo`. Lote repetido: **D2c** — mismo vencimiento suma `cantidad_actual` y
  `cantidad_inicial` (audita `modificar` sobre el lote); distinto vencimiento → `400
  campo="numero_lote"`.
- `POST /movimientos-inventario/retiros` (tres roles): sugiere FEFO en el detalle del
  insumo, valida suficiencia contra el lote elegido (A3), rechaza lote vencido (D2b) e
  insumo inactivo, exige exactamente un destino (análisis o práctica), y devuelve
  `alertas` del paso 6 sin bloquear.
- `POST /movimientos-inventario/devoluciones` (tres roles): cantidad ≤ saldo
  devolvible, `devolucion_referencia_id` al retiro, incremento del lote e `aviso =
  "Vencido — no utilizable"` cuando el lote ya venció (A1, sin columna nueva). Hereda
  ubicación y destino del retiro (no se re-declaran).
- `GET /movimientos-inventario` (tres roles): tabla cronológica descendente con las
  columnas de la postcondición + `devolucion_referencia_id`; filtros `insumo_id`,
  `tipo_movimiento`, `usuario_id`, `fecha_desde`/`fecha_hasta`; rango invertido → `400`
  (excepción paso 2). `GET /movimientos-inventario/retiros` alimenta el selector de
  LAB-U08 con `saldo_devolvible` y `lote_vencido`.
- `GET /movimientos-inventario/exportar`: CSV `;` + BOM UTF-8, sin persistir reporte
  (A9) y sin auditar.

**A4 aplicado en escrituras**: `lote.estado` se recalcula en cada write (`agotado` a
cero, `vencido` si ya venció al escribir, `activo` al volver a tener stock por una
devolución). Las alertas y el FEFO siguen leyendo las fechas, nunca esa columna.

Asunción registrada (nueva, mínimo alcance): el retiro exige **exactamente uno** de
`analisis_id` / `practica_educativa`. El paso 2 dice «el análisis o práctica de
destino» y el nivel 3 admite ambos nulos; aceptar ninguno dejaría movimientos sin
trazabilidad de destino, que es lo que UC-LAB-07 pide mostrar. Si el owner prefiere
permitir retiros sin destino declarado, es quitar una guarda en
`registrar_retiro`.

Verificación: `pytest tests/test_lab_movimientos.py` → 25 passed; suite completa
`pytest -q` → 612 passed, exit 0; ruff check/format en verde.

---

### L8 — Backend T4: servicio del reporte de inventario (lane backend, 2026-12-03)

`app/services/insumos_reporte.py` implementa S9 completo salvo el ruteo:
contenido de las cuatro secciones (stock actual, movimientos del período, bajo
umbral, próximos a vencer), render CSV (`;` + BOM) y PDF (`fpdf2`), rechazo de
formato inválido y rango invertido con `campo`, `SinDatosDeReporte` cuando el
período no tiene nada (excepción paso 4), y export que **persiste**
`reporte_inventario` + audita `crear` (paso 6, distinto del reporte clínico).

Storage: `_dir_reportes()` resuelve `settings.reportes_dir` si el integrador
agrega el setting (G5) y cae a `backend/storage/reportes` mientras no exista
(getattr, sin acoplar `config.py`). `backend/storage/` ya está en `.gitignore`,
así que los archivos no ensucian el change.

**Fuera de mi superficie**: `app/api/v1/reportes.py` (feature 06 del integrador).
La costura es corta y aditiva: al pedir `tipo == "inventario"`, el preview llama
`resumen()` y el export llama `generar_reporte()`; el resto del generador clínico
no cambia. Consulta enviada al integrador; T4 queda 🟡 hasta esa costura. Si el
integrador prefiere hacerlo él, todo el contrato ya está fijado por estos tests.

Verificación: `pytest tests/test_lab_reporte.py` → 7 passed; ruff check/format
en verde.

---

### L9 — Alineación con el contrato congelado por la lane de pantallas (2026-12-03)

La lane `feat/lab-fase1-pantallas` ya publicó su cliente (`frontend/src/api/
insumos.ts`) contra A8 y fijó la forma exacta de los payloads/respuestas. El
backend se ajustó para ser un superset que satisface ambos contratos, sin
cambiar ninguna regla de nivel 1:

- **Una sola escritura de movimientos**: `POST /movimientos-inventario` con cuerpo
  discriminado por `tipo_movimiento` (`ingreso` | `retiro` | `devolucion`). Los
  tres sub-paths (`/ingresos`, `/retiros`, `/devoluciones`) siguen existiendo y
  llaman a los mismos servicios. El ingreso sigue exigiendo administrador también
  por el cuerpo unificado (403 en español), y los campos faltantes por tipo
  responden `400` + `campo`, nunca el `422` automático.
- **Una sola fila de movimiento**: `MovimientoFila` incluye `usuario_nombre`,
  `insumo_nombre`, `unidad_medida`, `ubicacion_nombre` y `analisis_destino`
  compuesto por el backend (`«Tipo (dd/mm/aaaa)»` o «Práctica educativa»), porque
  el nivel 3 no tiene código de análisis. Es la fila de la tabla, la del toast y
  la respuesta de las tres escrituras.
- **Insumos con derivaciones en el listado**: `categoria_nombre`,
  `ubicacion_nombre`, `stock_actual`, `lotes` y `lote_sugerido` viajan también en
  el listado (tres consultas en total, sin N+1), porque LAB-U01 muestra stock y
  vencimientos en la grilla y las pantallas tipan un solo `InsumoApi`.
- **Alertas con su comparación**: cada ítem agrega `unidad_medida`,
  `umbral_minimo` y `dias_alerta_vencimiento`.
- **`PATCH /insumos/{id}/umbrales` responde el insumo completo**, porque el
  diálogo reemplaza la fila con la respuesta.
- **Reactivación por `PATCH` con `estado`** en insumos, categorías y ubicaciones
  (la baja sigue siendo `POST .../baja`). Asunción registrada: el nivel 1 no
  menciona reactivación, pero «modificar» la cubre y la pantalla de catálogos la
  ofrece; ambas transiciones auditan `modificar`.
- Devolución: el campo se llama `devolucion_referencia_id`, como la columna del
  nivel 3 y el cliente de pantallas.
- Retiro: `insumo_id` es opcional en el cuerpo; el servicio lo resuelve del lote.

Verificación: `pytest -q` → suite completa verde (exit 0), 31 tests en
`tests/test_lab_movimientos.py`; `ruff check .` y `ruff format --check .` verdes.

**Costura final del integrador** (una sola pasada): agregar a `router.py`
`insumos`, `categorias_insumos`, `ubicaciones` y `movimientos`; y en
`reportes.py` habilitar `inventario` con `resumen()`/`generar_reporte()` de
`services/insumos_reporte.py` + el setting `reportes_dir` (G5).

---

### L10 — Backend S9 cableado en `/reportes` (lane backend, 2026-12-03)

El integrador adjudicó (opción A) `backend/app/api/v1/reportes.py` **solo para el
tipo `inventario`** y fijó G5 en `settings.reportes_dir = "storage/reportes"`
(commit `37026af`, traído con `git merge main`). Implementado:

- `TIPOS_DISPONIBLES = ("clinico", "inventario")`; `TIPOS_PENDIENTES` queda con
  `desechos`, cuyo mensaje se ajustó a «El reporte de desechos…» (el de inventario
  dejó de aplicar, criterio 2 de S9).
- `GET /reportes/inventario` previsualiza el stock paginado (mismo sobre
  `{items,total,limit,offset}`) más `columnas` y los conteos de las otras tres
  secciones (movimientos por tipo, bajo umbral, próximos a vencer).
- `GET /reportes/inventario/exportar?formato=csv|pdf` usa
  `generar_reporte()`: escribe en `settings.reportes_dir`, persiste
  `reporte_inventario` y audita `crear` (paso 6). Formato inválido → `400` +
  `campo="formato"`; período sin datos → `400` con el mensaje de la excepción
  paso 4. El clinico no cambió de comportamiento y sigue sin registrar export
  (silencio de UCE-REP-01).
- Asunción declarada: sin `fecha_desde`/`fecha_hasta` el período es **el mes
  corriente hasta hoy**, porque `reporte_inventario` exige ambos extremos
  (nivel 3, NOT NULL) y REP-U01 los envía opcionales. Vive en
  `_rango_por_defecto` y es una línea si el owner define otro default.
- Actualicé la expectativa de `tests/test_rep_reportes.py` que fijaba el `400`
  para `inventario`: la conducta cambió por requisito (S9 criterio 2) y el test
  ahora prueba que `desechos` sigue pendiente también en `/exportar`.

Verificación: `pytest -q` → suite completa verde (exit 0); `pytest
tests/test_lab_reporte.py tests/test_rep_reportes.py` → 19 passed;
`ruff check .` y `ruff format --check .` verdes.

**Costura restante del integrador**: únicamente incluir en `router.py`
`insumos`, `categorias_insumos`, `ubicaciones` y `movimientos`.
