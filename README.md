# Agente de ventas Panacea

Dos formas de usar el mismo agente analista sobre la base Postgres de Panacea:

- **Claude Code + servidor MCP** (`mcp_server/server.py`): desde la terminal, para quien trabaja con
  Claude Code. Funciona hoy.
- **App web** (Next.js en la raíz + `api/` en FastAPI, desplegada en Vercel): chat con perfiles, aclaraciones
  obligatorias antes de cada reporte, reportes HTML versionados, galería y control de costos.

Las dos usan las mismas herramientas (`agent/tools`) y la misma validación de SQL (`agent/sql_guard.py`).

## 1. Instalación
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt                        # requirements-dev.txt para pruebas
npm install -g @anthropic-ai/claude-code              # solo para el uso con Claude Code
```

## 2. Uso con Claude Code (MCP)
```bash
export DATABASE_URL="postgresql+psycopg2://agente_ventas:CLAVE@host:5432/panacea"
claude        # aprobá el servidor "ventas-db" la primera vez; /mcp para verificar
```
- Si usás un venv, en `.mcp.json` cambiá `"command": "python"` por `.venv/bin/python`.
- No guardes la clave en `.mcp.json`: se toma de la variable de entorno.
- Usuario de solo lectura recomendado: `sql/usuario_solo_lectura.sql` (incluye índices opcionales).
- `TABLAS_PERMITIDAS=public.panacea_sales_v2,...` limita las tablas que puede leer `consultar`.
- Reporte mensual automático:
  `claude -p "Generá el reporte mensual del último mes cerrado en reportes/" --allowedTools "mcp__ventas-db" "Write"`

| Herramienta | Para qué |
|---|---|
| perfil_datos | Diagnóstico: rango de fechas, nulos, cliente genérico, codificación de días |
| describir_tabla | Columnas y ejemplos |
| resumen_ventas | KPIs agrupados por mes, semana, día, hora, categoría, producto, lugar, cliente |
| comparar_periodos | Variación entre dos rangos de fechas, total o por dimensión |
| clientes_inactivos | Clientes frecuentes que dejaron de comprar |
| productos_asociados | Canasta: soporte, confianza y lift entre productos |
| proyectar_ventas | Proyección mensual con tendencia, estacionalidad y rango |
| consultar | SQL libre de solo lectura, validado con sqlglot |
| ventas_con_contexto | Serie diaria por lugar con clima, feriados, fin de semana largo, cobro, temporada y eventos |
| impacto_variables | Efecto en % de cada variable externa sobre la venta diaria, con días observados |
| contexto_proximos_dias | Pronóstico, feriados y eventos de los próximos 14 días con venta de referencia |

### Variables externas
Las tres últimas herramientas cruzan las ventas con datos de afuera. Funcionan igual en Claude Code y
en la app web.

| Fuente | Qué aporta | Acceso |
|---|---|---|
| [Open-Meteo](https://open-meteo.com) | Clima diario histórico y pronóstico a 16 días | Gratis sin clave para uso no comercial; con plan comercial, `OPEN_METEO_API_KEY` |
| [Nager.Date](https://date.nager.at) | Feriados nacionales de Argentina | Gratis, sin clave |
| `config/calendario_externo.yaml` | Días no laborables y puentes, vacaciones de invierno, eventos locales, aguinaldo | Manual: revisarlo cada trimestre |
| `config/lugares_venta.yaml` | Coordenadas de cada lugar de venta | Manual |

- **Tráfico saliente:** solo HTTPS a `archive-api.open-meteo.com`, `api.open-meteo.com` y `date.nager.at`,
  con coordenadas, fechas y el código de país. Ningún dato de ventas ni de clientes sale del sistema.
- Si una fuente no responde, la herramienta devuelve igual el resto y lo informa en `avisos`.
- Un lugar de venta nuevo necesita su entrada en `config/lugares_venta.yaml` para tener clima.
- `.mcp.json` incluye además el servidor `open-meteo` (npx) para consultas puntuales de clima desde
  Claude Code. Requiere Node.
- **Fase 2 (no incluida, requieren cuenta o son pagos):** TomTom Maps y Traffic Analytics (tránsito en los
  accesos), PredictHQ y Fever (eventos), AccuWeather y Xweather (clima), series macro del BCRA e INDEC.

## 3. App web

### Cómo funciona
- `api/index.py` (FastAPI) es el backend; Vercel lo sirve como función Python en `/api/*`.
- `agent/loop.py` corre cada turno contra la Messages API (el modelo de cada perfil, hoy Claude Sonnet 5.5) en streaming (SSE).
  Guarda cada paso en Postgres, así un turno cortado se retoma sin repetir consultas.
- Antes de un reporte, el agente llama a `solicitar_aclaraciones`. El turno se pausa hasta que el
  usuario aprueba o ajusta el brief (`POST /api/clarify`). `generar_artifact` exige el brief aprobado.
- Los reportes se arman sobre `agent/plantillas/reporte.html`, se guardan versionados con las
  consultas que los alimentaron y se sirven aislados (CSP + `sandbox`) en `/api/artifacts/{id}/html`.
- Cada consulta SQL (ejecutada o rechazada) va a `app.auditoria_sql`, y cada llamada al modelo a
  `app.uso_tokens` con su costo estimado (`agent/costos.py`).
- Límites del uso:
  - presupuesto de tokens por turno, configurado por perfil;
  - tope de costo mensual por usuario: al superarlo, el chat responde 429;
  - tablero de uso para administradores en `GET /api/admin/uso`.

### Variables de entorno
| Variable | Qué es |
|---|---|
| `ANTHROPIC_API_KEY` | Clave de la API de Anthropic |
| `AUTH_SECRET` | El mismo valor que `SECRET_KEY` de panacea-produccion-backend: valida el JWT HS256 de la sesión |
| `AUTH_BACKEND_URL` | Backend que hace el login con Google (por defecto `https://panacea-produccion-backend.vercel.app`) |
| `APP_URL` | Opcional: URL pública de esta app, si la que ve Next no es la real |
| `DB_URL_APP` | Base del esquema `app`, con el rol `agente_app` |
| `DB_URL_<PERFIL>` | Una por perfil, con el rol de solo lectura de ese perfil: `DB_URL_VENTAS`, `DB_URL_COMPRAS`, `DB_URL_PRODUCCION`, `DB_URL_TESORERIA`, `DB_URL_GERENCIA`. Escritura: `DB_URL_PRODUCCION_ESCRITURA` |

En Vercel/Neon usá el host con `-pooler` en las URL de la app. La conexión directa
(`POSTGRES_URL_NON_POOLING`, rol dueño) queda solo para migraciones.

### Base de datos
1. Roles por perfil: `sql/usuario_solo_lectura.sql` (ventas) y `sql/roles_perfiles_area.sql` (compras,
   producción, tesorería y gerencia, con `GRANT` por columna en las tablas acotadas) y
   `sql/rol_produccion_escritura.sql` (escritura del plan). Se corren a mano como administrador, después
   de cambiar las contraseñas.
2. Esquema de la app: `psql "$POSTGRES_URL_NON_POOLING" -f sql/app/001_esquema.sql`. El script es
   idempotente y da permisos a `agente_app` si ese rol ya existe.

### Perfiles y usuarios
| Perfil | Para qué | Tablas |
|---|---|---|
| `ventas` | Ventas, tickets, clientes, canasta, proyecciones, variables externas y remitos contra ventas por sucursal | `panacea_sales_v2`, pedidos y remitos, sucursales, `costos_productos` |
| `compras` | Gasto por categoría y proveedor, deuda y días de pago | Facturas, detalle, impuestos, pagos, aplicación de pagos, cuenta corriente, proveedores (sin contacto), insumos |
| `produccion` | Plan contra real contra vendido, órdenes, merma, stock, recetas, costo de materia prima, remitos contra ventas y **cambio del plan diario** (con confirmación) | Programación, planificación, órdenes y sus líneas, fabricados, stock, procesos, productos, recetas, insumos, centros de trabajo, `articulos_final`, `panacea_sales_v2` (sin clientes), pedidos y remitos, sucursales |
| `tesoreria` | Cobros por medio de pago (Villa Allende y Dietética), pagos, vencimientos y saldos | Pagos y medios, aplicación, facturas (importes y vencimientos), cuenta corriente, proveedores, `documentos` (solo cobro), `cajas` |
| `gerencia` | Análisis global: cruza ventas, compras, producción y tesorería (márgenes, plan contra vendido, flujo de fondos) | Las 26 tablas de los cuatro perfiles, con las mismas columnas acotadas, y todas las herramientas de ventas |

Los perfiles de área usan `describir_tabla`, `consultar` y los reportes. Ventas, producción y gerencia
tienen además `remitos_vs_ventas`: lo enviado por la fábrica a cada sucursal (remitos de `pedidos_pedido`,
por `fecha_listo_para_entrega`) contra lo vendido, con el stock virtual del período.

**Escritura (solo producción):** `cambiar_programacion` cambia el plan diario de `costos_programacion`
desde hoy, sobre filas existentes. Siempre propone primero y solo aplica después de que el usuario confirma
en el chat (el código lo exige). `mover_insumos` pasa líneas de receta de `costos_costos` de un
producto a otro, con el mismo flujo de propuesta y confirmación. Usan un rol aparte con `UPDATE (plan)`
de `costos_programacion` y `UPDATE (producto_id)` de `costos_costos`, y nada más
(`sql/rol_produccion_escritura.sql` y `sql/rol_produccion_escritura_recetas.sql`, variable
`DB_URL_PRODUCCION_ESCRITURA`). Cada cambio queda en
`app.auditoria_sql` con el usuario y los valores anterior y nuevo. Ningún perfil puede incluir
tablas deprecadas o sensibles (`TABLAS_NO_EXPONIBLES` en `agent/profiles.py`): la configuración no
carga. Para habilitar a alguien, sumá el perfil a su entrada en `config/usuarios.yaml` (y que exista
su `DB_URL_<PERFIL>`).

Un perfil se agrega sin tocar código:
1. `config/perfiles/<id>.yaml` con el modelo, el esfuerzo, el prompt, las tablas (y, si hace falta, las
   columnas), las herramientas, las reglas y los límites. Usá `config/perfiles/ventas.yaml` de modelo.
   Las herramientas de reportes (`generar_artifact`, `editar_artifact`) requieren `solicitar_aclaraciones`.
2. `prompts/<id>.md` con las instrucciones, y diccionarios de datos en `prompts/diccionarios/`.
3. Un rol de Postgres de solo lectura con `GRANT SELECT` sobre esas tablas, y su `DB_URL_<ID>`.

Un YAML inválido frena el arranque con un error que nombra el archivo y el campo.

Usuarios: `config/usuarios.yaml`. Un email que no figura no entra. Cada usuario lleva sus perfiles,
`admin: true` (ve todo y el tablero de uso) y `tope_mensual_usd` (si no lo tiene, rige el tope general
del archivo).

### Interfaz (Next.js)
Next.js 16 (App Router) + Tailwind en la raíz: `app/` (rutas), `components/` (chat, aclaraciones,
tarjetas), `lib/` (cliente de la API, SSE, sesión). Rutas: `/login`, `/` (última conversación),
`/chat` (nueva) y `/chat/<id>`.

El login es el mismo que el de panacea-compras: `/auth/google` redirige a panacea-produccion-backend,
que hace el OAuth con Google y vuelve a `/auth/callback?token=<JWT>`. Next valida el token con
`AUTH_SECRET`, controla que el email esté en `config/usuarios.yaml` y lo guarda en la cookie httpOnly
`panacea.sesion`, que FastAPI vuelve a validar en cada pedido. El usuario tiene que existir también en
ese backend.

### Correr local
Necesita Node ≥ 20.9.
```bash
npm install
# Con la base y la API reales:
uvicorn api.index:app --port 8000 &          # pip install uvicorn
npm run dev                                   # http://localhost:3000, /api/* va a :8000

# Sin base ni costo de API (Claude simulado con guion, almacén en memoria):
AUTH_SECRET=... .venv/bin/python scripts/demo_backend.py &
AUTH_SECRET=... npm run dev
# entrar sin Google: cookie panacea.sesion = salida de `scripts/demo_backend.py --cookie`
```
Pruebas de la interfaz: `npm test` (SSE, eventos del chat, token de sesión compatible con el backend) y
`npm run typecheck`.

### Despliegue en Vercel
Un solo proyecto con Next.js en la raíz y `api/index.py` como función Python (`vercel.json`):
1. Framework: Next.js (lo fija `vercel.json`). Node 22 o más.
2. Variables de entorno: las de la tabla de arriba (ver `.env.example`).
3. En panacea-produccion-backend, agregar `https://<tu-dominio>/auth/callback` a `FRONTEND_URLS`
   (separado por comas). No hace falta tocar Google Cloud: el callback de Google es el de ese backend.
   Los deploys de preview tienen otra URL: agregá también la suya, o probá el login en producción.
4. `config/usuarios.yaml` con los emails que pueden entrar (commit y deploy).

## 4. Pruebas y evaluación
```bash
pip install -r requirements-dev.txt
pytest   # test_equivalencia y test_evals leen la base de ventas con DATABASE_URL (solo lectura);
         # los tests del almacén Postgres levantan un postgres:16 en Docker
         # (o usan TEST_APP_DB_URL; SIN_DOCKER=1 los omite)
```

Set de evaluación con 20 preguntas reales (`evals/preguntas.yaml`). Cada pregunta trae el SQL que
calcula su respuesta:
```bash
python evals/evaluar.py verificar            # recalcula las respuestas esperadas (sin costo)
python evals/evaluar.py correr               # corre el agente con la API real y califica
                                             # (≈ US$ 0,10–0,30 por pregunta)
```
Correlo antes y después de cambiar el prompt, el modelo o el esfuerzo de un perfil.

## Ejemplos de pedidos
- "Hacé el perfil de los datos y contame qué ves."
- "Reporte de ventas 2026 vs 2025 por lugar de venta, con proyección a fin de año."
- "¿Qué productos se compran juntos? Sugerí 3 combos."
- "Listá los clientes que dejaron de comprar y armá una estrategia de recuperación."
- "Agregá al reporte un mapa de calor de día × hora." (crea una versión nueva del mismo reporte)
- "¿Qué mueve las ventas en Carlos Paz? ¿Cuánto pesan la lluvia y los fines de semana largos?"
- "¿Qué esperamos para las próximas dos semanas en cada local? Sugerí dotación y stock."

## Base de pruebas (opcional, NUNCA en producción)
```bash
DATABASE_URL=postgresql+psycopg2://usuario:clave@localhost:5432/pruebas python data/crear_demo_postgres.py
```
