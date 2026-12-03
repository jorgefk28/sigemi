# SIGEMI

Sistema de Gestión de Laboratorio Micológico — módulo de Bioquímica y Farmacia, UNaM.

Monorepo con `backend/` (FastAPI + SQLAlchemy + Alembic + Celery) y `frontend/`
(React 19 + Vite + TypeScript + Tailwind 4).

## Estado

| Capa | Estado |
|---|---|
| Infraestructura reproducible (Docker Compose) | ✅ |
| Configuración por variables de entorno | ✅ |
| Esquema relacional completo (45 tablas) + migración inicial | ✅ |
| Autenticación / autorización por roles | ✅ |
| API de subsistemas (pacientes, análisis, fichas, catálogos, usuarios, auditoría, reportes) | ✅ |
| Frontend back-office (12 módulos) | ✅ |
| Integración frontend ↔ backend | ✅ sesión, pacientes, auditoría · ⏳ el resto (ver abajo) |

## Fuentes de verdad

Este repositorio **implementa**, no define. Las definiciones viven en el repo de documentación, en orden de autoridad:

1. `TF_2026_Requerimientos_KLUKA_JORGE.md` — qué necesita el negocio.
2. `Diagramas/modelo_dominio_sigemi_unificado.md` — qué conceptos existen.
3. `Diagramas/modelo_esquema_bd_sigemi.md` — cómo se guardan.

Si el código contradice un nivel superior, el código es el defectuoso.

## Puesta en marcha (desarrollo)

Requisitos: Python 3.12 o superior (en Ubuntu/Debian el intérprete es `python3`), Docker
(Docker Desktop en Windows; Docker Engine + Compose en Linux), Node 24.

Todo se corre **nativo** contra la base y Redis en contenedores. Son tres terminales,
cada una con una función fija:

| Terminal | Qué corre | Función |
|---|---|---|
| 1 | Docker (`db`, `redis`) | Servicios de estado. PostgreSQL y Redis viven en contenedores y no se reinician con el código; se levantan una vez y quedan. |
| 2 | Backend (`uvicorn --reload --port 8001`) | Proceso nativo de la API. `--reload` reinicia FastAPI cada vez que guardás un cambio, sin reconstruir nada. |
| 3 | Frontend (`npm run dev`) | Servidor de desarrollo de Vite con HMR y proxy de `/api` al backend. |

Los comandos se muestran en dos variantes: **PowerShell (Windows)** y **bash
(Linux/macOS)**. Cuando el comando es idéntico en ambas, se muestra una sola vez.

### 1. Base de datos y Redis (una sola vez)

```bash
# igual en PowerShell y bash
docker compose up -d db redis
```

- PostgreSQL en `localhost:5433` (mapeado para no chocar con un PostgreSQL local en 5432).
- Redis en `localhost:6380`.

> Nunca corras `docker compose down -v`: borra el volumen `pgdata` y con él las cuentas
> cargadas a mano.

### 2. Backend

> **¿Por qué el puerto 8001?** La máquina de desarrollo corre Portainer, que
> publica `0.0.0.0:8000->8000`. Para no pararlo en cada sesión de desarrollo, la API
> nativa corre en `8001`, y el proxy de Vite (`frontend/vite.config.ts`) apunta ahí.
> Si tu 8000 está libre, sacá `--port 8001` y volvé el proxy a `8000`.

PowerShell (Windows):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item ..\env.example ..\.env      # opcional: los defaults ya apuntan a docker compose
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8001
```

bash (Linux/macOS):

```bash
cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cp ../env.example .env                # opcional: los defaults ya apuntan a docker compose
.venv/bin/alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --reload --port 8001
```

- API: `http://localhost:8001`
- Documentación interactiva: `http://localhost:8001/docs` (el OpenAPI vive en `/api/v1/openapi.json`)
- Health: `http://localhost:8001/health`

### 3. Frontend

```bash
# igual en PowerShell y bash
cd frontend
npm ci
npm run dev
```

- SPA: `http://localhost:5173`
- Vite hace proxy de `/api` a `http://localhost:8001` (la URL default de
  `frontend/.env.example`). En esta máquina existe `frontend/.env.local` con
  `VITE_API_BASE_URL=http://localhost:8001/api/v1`; funciona porque el CORS del
  backend ya acepta el origen 5173. Para apuntar a otra API:
  `VITE_API_BASE_URL=http://host:puerto/api/v1`.

### Credenciales de acceso

Cuentas de desarrollo cargadas en la base `sigemi` (misma contraseña para las tres):

| Correo | Contraseña | Rol |
|---|---|---|
| `admin@sigemi.local` | `Secreta123` | `administrador` (acumula todos los privilegios) |
| `bioquimico@sigemi.local` | `Secreta123` | `bioquimico` |
| `profesor@sigemi.local` | `Secreta123` | `profesor` |

Iniciás sesión en `http://localhost:5173` con cualquiera de ellas. Si la base fue
recreada, volvé a crearlas con `scripts/crear_admin.py` (acepta `--rol` repetible):

PowerShell (Windows):

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\crear_admin.py --correo admin@sigemi.local --contrasena Secreta123
.\.venv\Scripts\python.exe scripts\crear_admin.py --correo bioquimico@sigemi.local --contrasena Secreta123 --nombre Bioquimico --rol bioquimico
.\.venv\Scripts\python.exe scripts\crear_admin.py --correo profesor@sigemi.local --contrasena Secreta123 --nombre Profesor --rol profesor
```

bash (Linux/macOS):

```bash
cd backend
.venv/bin/python scripts/crear_admin.py --correo admin@sigemi.local --contrasena Secreta123
.venv/bin/python scripts/crear_admin.py --correo bioquimico@sigemi.local --contrasena Secreta123 --nombre Bioquimico --rol bioquimico
.venv/bin/python scripts/crear_admin.py --correo profesor@sigemi.local --contrasena Secreta123 --nombre Profesor --rol profesor
```

No hay credenciales sembradas por migraciones (`AGENTS.md` lo prohíbe) ni autorregistro.
Si olvidaste una contraseña, usá `--reset-contrasena`; para más cuentas con otros roles,
iniciá sesión como administrador y usá `POST /api/v1/usuarios` desde la pantalla
Usuarios y Roles.

### 4. Primer acceso

**No hay autorregistro** y `POST /usuarios` exige un administrador ya autenticado, así que una
base recién migrada no se puede entrar. La cuenta se crea con un script (no con una migración:
`AGENTS.md` prohíbe credenciales y hashes dentro de una migración):

PowerShell (Windows):

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\crear_admin.py --correo admin@sigemi.local --contrasena Secreta123
```

bash (Linux/macOS):

```bash
cd backend
.venv/bin/python scripts/crear_admin.py --correo admin@sigemi.local --contrasena Secreta123
```

Es idempotente. Si el correo ya existe sólo lo informa; para recuperar una contraseña olvidada
(o reactivar una cuenta bloqueada) agregá `--reset-contrasena`:

```bash
# igual en PowerShell y bash, cambiando el intérprete como arriba
# PowerShell: .\.venv\Scripts\python.exe scripts\crear_admin.py --correo admin@sigemi.local --contrasena NuevaClave123 --reset-contrasena
.venv/bin/python scripts/crear_admin.py --correo admin@sigemi.local --contrasena NuevaClave123 --reset-contrasena
```

La regla de contraseña es la misma que aplica la API: 8 caracteres como mínimo, una letra y un
número. Iniciás sesión en `http://localhost:5173` con ese correo y esa contraseña.

## Verificación

Backend:

Backend (PowerShell):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

Backend (bash):

```bash
cd backend
.venv/bin/python -m pytest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Frontend (igual en PowerShell y bash):

```bash
cd frontend
npx tsc --noEmit
npm run lint
npm test
npm run build
```

Los tests estructurales del esquema no necesitan base de datos: compilan cada tabla con el dialecto
PostgreSQL y verifican que las 45 tablas del nivel 3 existan, tengan PK UUID generada en la
aplicación y resuelvan todas sus claves foráneas. El resto sí usa la base de `docker compose`.

> Si `pytest` falla en `tests/test_usuarios.py` con conteos de fila (`3 == 2`), no es una
> regresión: esas pruebas asumen una tabla `usuario` vacía y la base de desarrollo ya tiene la
> cuenta del primer acceso.

## Entorno completo en contenedores

```bash
# igual en PowerShell y bash
docker compose up --build
```

Levanta `db`, `redis`, `api`, `worker` (Celery) y `beat` (Celery Beat). El servicio `api` aplica
`alembic upgrade head` antes de arrancar y publica `8000:8000`; si el 8000 de tu host está
ocupado (en la máquina de desarrollo lo tiene Portainer), cambiá el mapeo a `8001:8000`.
El frontend no se sirve desde acá: se corre con Vite en desarrollo o se publica el contenido
de `frontend/dist` (`npm run build`) en un servidor estático.

## Qué hay implementado

El detalle por subsistema, con sus specs, supuestos y evidencia de checks, está en `odd/tasks/`.
Las decisiones autónomas y su fundamento están en `odd/DECISIONES-AUTONOMAS.md`.

| Módulo | Datos | Backend |
|---|---|---|
| Login, sesión, roles | reales | `POST /auth/login`, `GET /auth/me` |
| Pacientes (listado, alta, edición, baja) | reales | `/pacientes` |
| Auditoría (listado y detalle) | reales | `/auditoria` |
| Panel de Control, Agenda, Análisis, Ficha Clínica, Detalle, Carga de Resultados, Resultados | demo | — (ver A-17) |
| Insumos, Residuos, Reportes y Estadísticas, Usuarios y Roles | demo | — (ver A-17) |

Las pantallas con datos demo conservan el dataset de la entrega y las filas reales del backend se
muestran por encima de él, deduplicadas por su clave natural. El motivo de cada caso está en la
decisión **A-17**.

## Estructura

```
sigemi/
├── backend/
│   ├── alembic/            # migraciones versionadas
│   ├── app/
│   │   ├── api/v1/         # un router por subsistema
│   │   ├── core/           # configuración, seguridad
│   │   ├── db/             # base declarativa y sesión
│   │   ├── models/         # 45 tablas del nivel 3, por subsistema
│   │   ├── schemas/        # contratos de entrada y salida
│   │   └── services/       # reglas de negocio
│   ├── scripts/            # crear_admin.py (primer acceso)
│   └── tests/
├── frontend/
│   └── src/
│       ├── api/            # clientes tipados de /api/v1
│       ├── data/           # puentes API ↔ stores de pantalla
│       ├── screens/        # las 12 pantallas del back-office
│       ├── session/        # token, restauración y logout
│       └── test/           # setup y fixtures
├── odd/
│   ├── tasks/              # documentos de trabajo por feature
│   ├── design/
│   └── DECISIONES-AUTONOMAS.md
├── docker-compose.yml
└── env.example
```
