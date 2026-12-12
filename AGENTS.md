# AGENTS.md — Guía común del equipo (Hackathon GovTech · PNUD)

Fuente de verdad para las **tres personas del equipo** y para **cualquier agente de IA** (Claude Code, Codex, Cursor, Copilot…) que trabaje en este repositorio. Léelo al empezar cada sesión.

**Regla de oro:** si una decisión común cambia, se actualiza **primero aquí** (PR pequeño, avisando al equipo) y luego se implementa. Lo que no está aquí no es acuerdo.

Documentos de referencia (en `docs/`), en orden de autoridad:
1. **Este archivo** — convenciones, contratos y reparto de trabajo.
2. [`docs/guia_construccion_app_emergencia.md`](docs/guia_construccion_app_emergencia.md) — arquitectura, pasos y endpoints.
3. [`docs/recon_guard_co_science_proposal.md`](docs/recon_guard_co_science_proposal.md) — fundamento, ecuaciones y guion de demo.
4. `docs/conversacion_completa_diseno.md` — historial de diseño (solo contexto).

Si hay contradicción entre ellos, manda el de menor número; si falta algo, se decide y se anota en §11.

---

## 1. Qué construimos

**Plataforma de Control Previo del Gasto en Emergencias (RECON-GUARD).** Reúne en un solo lugar el gasto de la emergencia de todos los actores (UNGRD, Fondo Milagro, entidades públicas, ONG, privados) y aplica **control ex-ante** antes de asignar y girar recursos. Escenario de demo: **sismo del 10 de agosto de 2026**.

Criterios del jurado: Impacto 30 % · Solución técnica 25 % · Innovación 20 % · Viabilidad 15 % · Pitch 10 %.

**Definición de "listo" para la demo:** el recorrido continuo funciona desde `main` con `docker compose up`:
aporte multiactor → recálculo de % y `FROZEN_DEFICIT` → validación de proveedor (restrictivas + RUES + tope) → alerta de sobrecosto (gráfico de control a VP) y duplicado bloqueado → factura + recibido + Dynamic World → cuadre en vivo verificado contra blockchain.

## 2. Reparto de trabajo

Los bloques salen de la guía (§7.3). Escribe tu nombre al tomar uno. Cada quien es **dueño de sus archivos**; para tocar archivos de otra persona, avísale primero.

| Bloque | Alcance (archivos principales) | Responsable | Rama |
|---|---|---|---|
| B1 Infra + datos | `docker-compose.yml`, `sql/*`, `scripts/ingest_datos_gov.py`, `data/` | _TBD_ | `<usuario>/infra-datos` |
| B2 Motor de cupos | `backend/services/budget_engine.py`, `routers/caps.py`, `routers/actors_needs.py`, `scripts/stress_test_concurrency.py` | _TBD_ | `<usuario>/budget-engine` |
| B3 Proveedores | `backend/services/restrictive_lists.py`, `vendor_vetting.py`, `routers/vendors.py` | juan | `feat/vendors` |
| Núcleo CumplimientoPRO (apoyo a B3) | `nucleo/` | daniel | `nucleo-sin-interfaz` |
| B4 Fraude + IA | `price_benchmark.py`, `doc_extractor.py`, `dian_mock.py`, `routers/allocations.py`, `routers/invoices.py` | _TBD_ | `<usuario>/fraud-ia` |
| B5 Blockchain + satélite | `contracts/EmergencyAuditLedger.sol`, `blockchain_anchor.py`, `outbox_sync.py`, `dynamic_world.py` | _TBD_ | `<usuario>/ledger-gee` |
| B6 Frontend + video | `frontend/`, `routers/dashboard.py` | _TBD_ | `<usuario>/frontend` |

`backend/main.py`, `docker-compose.yml`, `.env.example` y `schemas/` son **compartidos**: cambios mínimos y en PR propio.

## 3. Flujo de Git en la VM compartida

La VM tiene **un solo usuario Linux (`equipo`)** para los tres y **una sola cuenta de GitHub** para el push (`dacal1103`). Por eso:

**Quién eres = tu llave SSH.** Al conectarte, `~/.team/identidad.sh` identifica tu llave y exporta `DEV_USER`, `DEV_NAME` y tu autor de git. Los commits salen con **tu nombre**, aunque el push use las credenciales de Daniel.

- La primera vez (desde tu propia conexión SSH):
  `registrarme <usuario> "Nombre Apellido" <email> [rama]`
  Esto registra tu llave en `~/.team/equipo.tsv`, te asigna la rama (por defecto `<usuario>/trabajo`) en `~/.team/ramas.tsv` y crea **tu carpeta** `~/ws/<usuario>` en esa rama. Si la rama estaba abierta en el clon base con cambios sin commit, **los mueve a tu carpeta**.
- Para ver quién eres en cualquier momento: `quien-soy`.

**Reglas:**
- **Cada persona trabaja solo en `~/ws/<usuario>`** (un *git worktree* propio). `~/hackathon-govtech` es el clon base: no se trabaja ahí ni se cambia su rama, porque se la cambiarías a los demás. Se mantiene **solo** al día con `origin/main`: un cron corre `~/.team/bin/sincronizar-main` cada minuto y lo avanza en *fast-forward* tras cada merge. Si el clon base no está en `main`, tiene cambios sin commit o divergió, no lo toca y lo anota en `~/.team/logs/sincronizar-main.log`.
- Ramas: cada rama tiene **un dueño**, asignado **automáticamente** por tu llave SSH: la rama sin dueño en la que hagas el primer commit o push queda a tu nombre en `~/.team/ramas.tsv` (también son tuyas las que empiezan por `<usuario>/`). El nombre es libre (`nucleo-sin-interfaz`, `feat/precios`…). Una rama que ya es de otra persona no se puede tocar. Para un tema nuevo, dentro de tu carpeta: `git switch -c <rama> origin/main`. Opcional: `asignar-rama <rama>` la reserva antes de empezar.
- Ramas actuales: `nucleo-sin-interfaz` (Daniel), `feat/vendors` (Juan). La asignación real vive en `~/.team/ramas.tsv`.
- **Después de cada cambio verificado** (corre, o pasa su prueba): commit + `git push -u origin HEAD` **a tu rama**, con la bitácora de tu componente al día (§9). Así nada se pierde y los demás ven tu avance.
- Hooks activos (`~/.team/hooks`), que bloquean:
  - commits sin identidad, en `main` o en ramas que no son tuyas;
  - push a `main` o a la rama de otra persona.
- Integrar a `main` = Pull Request en GitHub (`gh pr create`), revisado por otra persona, merge con **squash**. Integra al menos 2 veces al día para no acumular conflictos.
- **Antes de cada push, revisa `main`:**
  ```bash
  git fetch origin
  git log --oneline HEAD..origin/main            # ¿qué entró a main que tu rama no tiene?
  git diff HEAD...origin/main --stat -- schemas/ docs/componentes/ .env.example AGENTS.md
  git merge origin/main                          # si entró algo, intégralo y vuelve a probar
  ```
  Presta atención a los cambios en `schemas/`, en las bitácoras (§9), en `.env.example` y en este archivo: pueden obligarte a ajustar tu código antes de subirlo. Se integra con **merge, no con rebase**: tu rama ya está en GitHub, y un rebase obligaría a hacer force-push, que está prohibido.
- Antes de abrir PR: lo mismo (`git fetch origin && git merge origin/main`), con las pruebas en verde después del merge. Los conflictos los resuelve quien abre el PR.
- Commits pequeños con prefijo: `feat:`, `fix:`, `data:`, `docs:`, `refactor:`, `chore:`, `test:`.
- **Nunca** subir `.env`, llaves, tokens, PDFs reales con datos personales ni volcados grandes de datos. `~/.config/gh` (el token de Daniel) no se copia ni se imprime.

## 4. Estructura del repositorio

Sigue la guía (Paso 0). Quien cree una carpeta respeta esta forma:

```text
.
├── AGENTS.md / CLAUDE.md        # esta guía (CLAUDE.md solo apunta aquí)
├── README.md                    # cómo levantar y correr la demo
├── docker-compose.yml           # PostgreSQL 16 + ClickHouse + Anvil + API + UI
├── .env.example                 # TODAS las variables necesarias, sin valores secretos
├── contracts/                   # Smart contracts Solidity (¡no son esquemas de datos!)
├── schemas/                     # Contratos de datos entre módulos (JSON Schema + ejemplo)
├── sql/                         # postgres_init.sql, clickhouse_init.sql
├── scripts/                     # ingesta, seed del escenario demo, pruebas de estrés
├── backend/
│   ├── main.py                  # FastAPI
│   ├── services/                # lógica de negocio (funciones puras cuando se pueda)
│   └── routers/                 # endpoints HTTP, delgados
├── frontend/                    # 5 pantallas
├── data/
│   ├── SOURCES.md               # registro obligatorio de fuentes
│   ├── raw/                     # descargas tal cual (en .gitignore salvo muestras pequeñas)
│   ├── processed/               # salidas de scripts
│   └── demo/                    # fixtures pequeños y versionados para la demo offline
└── docs/
    └── componentes/             # bitácora por componente (§9)
```

## 5. Stack (acordado; no cambiar sin anotarlo en §11)

| Capa | Tecnología |
|---|---|
| Transaccional (cupos, reservas, duplicados exactos) | PostgreSQL 16 |
| Analítica (SECOP a valor presente, 3W/4W, smurfing, cuadre) | ClickHouse |
| Backend + motores fuzzy/IA | Python 3.11 + FastAPI, `numpy`, `scikit-learn`, `web3.py` |
| Libro mayor inmutable | Solidity en **Anvil local** (demo) / Polygon Amoy (opcional) |
| Frontend | Next.js + React + Tailwind + Recharts/Leaflet |
| Listas restrictivas | App **CumplimientoPRO** (`github.com/dacal1103/CumplimientoPro`), integrada **solo** por el adaptador `backend/services/restrictive_lists.py` |

Puertos fijos: Postgres `5432`, ClickHouse `8123`/`9000`, Anvil `8545`, API `8000`, frontend `3000`.

Estilo: Python con `ruff format` + `ruff check`, y type hints en las funciones públicas; JS/TS con `prettier`. Dependencias siempre declaradas (`backend/requirements.txt`, `frontend/package.json`).

## 6. Fuentes de datos

- Toda fuente se registra en [`data/SOURCES.md`](data/SOURCES.md): dataset, URL, uso, quién la agregó y cuándo se descargó.
- **Datos reales primero** (datos.gov.co). Lo simulado (DIAN CUFE, RUB, capital RUES) vive en módulos `*_mock.py` y se etiqueta siempre como `"simulado": true` en la respuesta. No se mezclan datos reales con inventados sin marcarlos.
- `data/raw/` es inmutable: para limpiar se escribe un script que lee de `raw/` y escribe en `processed/` o en ClickHouse.
- Archivos > 20 MB no van a git; se documenta en `SOURCES.md` el comando para descargarlos.
- La demo debe poder correr **sin internet**: se guarda una muestra pequeña en `data/demo/`, junto con el caché de GEE.
- **Ley 1581 (datos personales):** no se guarda PII en blockchain, logs ni fixtures. En cadena solo van hashes. Cédulas y nombres de personas naturales, solo de forma anonimizada o con datos ficticios.

## 7. Contratos de entradas y salidas

Para que los módulos encajen sin sorpresas:

- Todo dato que cruce entre módulos (respuesta de un servicio, payload de un endpoint, evento del outbox) tiene un contrato en `schemas/<nombre>.schema.json` y un ejemplo válido en `schemas/<nombre>.example.json`.
- Cambiar un contrato = PR que menciona a los dueños de los módulos afectados. **No se rompe un contrato en silencio.**
- Los endpoints siguen la lista de la guía (§7.1). Para agregar uno, regístralo primero aquí o en la guía.

### Convenciones comunes

| Tema | Convención |
|---|---|
| Nombres de campos | `snake_case`, en español como en la guía (`monto_asignado`, `municipio_divipola`) |
| Dinero | Entero `BIGINT` en **pesos COP** (sin decimales ni floats). La conversión a `amountCents` (×100) se hace **solo** en `blockchain_anchor.py` |
| Fechas | ISO 8601 con zona: `2026-08-10T14:30:00-05:00` |
| Municipio | Código DIVIPOLA de 5 dígitos como **string** (`"05001"`); el nombre va aparte |
| NIT | String de solo dígitos, sin DV ni puntos (`"900123456"`); el DV va en `nit_dv` si hace falta |
| IDs | String (UUID o el id de la fuente) |
| Hashes | SHA-256 en hex minúscula; en Solidity `bytes32`/keccak256 según el contrato |
| Archivos de texto | UTF-8; CSV con `,` y encabezado |
| Errores API | `{"error": {"code": "HARD_BLOCK", "message": "...", "details": {...}}}` |

### Vocabulario canónico (usar exactamente estos valores)

- Tipo de actor: `PUBLICO`, `FONDO_MILAGRO`, `ONG`, `PRIVADO`
- Tipo de aporte: `GENERAL`, `DIRIGIDO`
- Estado de necesidad: `PENDIENTE`, `VERIFICADA_UNGRD`
- Modo de tope: `FUZZY_AUTO`, `MANUAL_OVERRIDE`
- Estado de rubro: `ACTIVE`, `BLOCKED_CAP`, `FROZEN_DEFICIT`, `COMPLETED`
- Estado de asignación: `RESERVED`, `PARTIAL`, `CLOSED`, `CANCELLED`
- Semáforo: `PASS` (<40), `SOFT_ALERT_AUDIT` (40–69), `HARD_BLOCK` (≥70 o regla dura)
- Riesgo de proveedor: `BAJO`, `MEDIO`, `ALTO`
- Eventos del ledger: `NEED_UPDATE`, `CAP_CHANGE`, `VENDOR_VET`, `ALLOCATION`, `RECEIPT_GEE`, `DISBURSEMENT`

El primer contrato ya está definido: [`schemas/restrictive_lists_result.schema.json`](schemas/restrictive_lists_result.schema.json), que es la salida del adaptador de CumplimientoPRO.

## 8. Configuración

- Toda variable nueva se agrega a `.env.example` con un comentario, en el mismo PR que la usa.
- Los servicios leen la configuración **solo** de variables de entorno; nada de URLs ni llaves quemadas en el código.

## 9. Bitácoras de componentes (coherencia entre piezas)

Cada componente tiene una bitácora en [`docs/componentes/<componente>.md`](docs/componentes/README.md) (plantilla: `_plantilla.md`). Dice qué hace la pieza, **qué expone, qué consume y en qué versión**, qué cambió en cada commit y qué falta coordinar. Es la forma en que cada persona (y su agente) sabe cómo va el resto sin leer todo su código.

**Reglas:**
1. **Cada uno actualiza solo su bitácora**, y lo hace **en el mismo commit** que cambia el código: estado, última actualización (fecha + commit), interfaces si cambiaron y una línea en "Cambios por versión". Un cambio que altera lo que otros usan se marca **⚠️ ROMPE** y dice a quién afecta.
2. **Antes de empezar y antes de cada push**, lee la bitácora **más reciente** de los componentes con los que tu pieza interactúa (los que consumes y los que te consumen). La más reciente suele estar en la rama del otro, no en `main`:
   ```bash
   git fetch origin
   git show origin/<rama>:docs/componentes/<componente>.md
   git log origin/main..origin/<rama> --oneline
   ```
3. **Verifica la coherencia** con lo que leíste: nombres de campos, esquemas en `schemas/`, firmas de funciones, endpoints, tablas y variables de entorno. Si no cuadra:
   - si el ajuste es tuyo, hazlo antes del push;
   - si es del otro, anótalo en **"Coordinación pendiente"** de tu bitácora y avísale. **No edites código ni bitácoras ajenas.**
4. En "Interfaces que consume" anota la **versión que asumes** (commit o esquema). Así se nota cuando el otro avanza y tú quedas desfasado.
5. Un componente nuevo crea su bitácora desde la plantilla y se agrega a la tabla de `docs/componentes/README.md`.

## 10. Reglas para agentes de IA

Si eres un agente trabajando en este repo:

1. Lee este archivo y la guía de construcción antes de escribir código. Identifica de qué bloque (§2) es la persona con la que trabajas y **quédate en esos archivos**.
2. Antes de nada corre `quien-soy`. Trabaja **solo** en `~/ws/<usuario>` y en las ramas de esa persona; nunca en `~/hackathon-govtech` ni en `main`. Si `quien-soy` falla, detente y pide a la persona que se registre.
   - **Después de cada cambio verificado** (lo ejecutaste o pasó su prueba), haz commit y `git push -u origin HEAD` a la rama de la persona, sin esperar a que lo pida. Nada sin verificar se sube.
   - **Antes de cada push**, revisa `main` (§3: `git fetch`, `git log HEAD..origin/main` y `git merge origin/main` si entró algo, y vuelve a probar) y aplica §9: lee las bitácoras más recientes de los componentes relacionados, verifica la coherencia y actualiza la bitácora de tu componente en el mismo commit.
   - Nunca hagas merge a `main`, force-push, `--no-verify`, ni push a ramas de otros.
3. Respeta `schemas/`, el vocabulario canónico y las convenciones de §7. Si necesitas cambiar un contrato, **propónlo a la persona**; no lo cambies en silencio.
4. **No inventes datos, endpoints de datos.gov.co, resultados ni fuentes.** Si algo falta, déjalo como `TODO` explícito o en un `*_mock.py` marcado como simulado.
5. Registra en `data/SOURCES.md` toda fuente nueva, y en `.env.example` toda variable nueva.
6. No cambies el stack (§5) ni agregues dependencias pesadas sin anotarlo en §11.
7. No metas PII en blockchain, logs, fixtures ni commits.
8. Antes de proponer un PR, verifica que tu módulo corre (aunque sea un `curl` o un test mínimo) y di cómo probarlo.
9. Si descubres una decisión que debería ser común, propón agregarla a §11.

## 11. Registro de decisiones

| Fecha | Decisión | Quién |
|---|---|---|
| 2026-12-12 | Repo común + esta guía. Arquitectura y stack según `docs/guia_construccion_app_emergencia.md` | Equipo |
| 2026-12-12 | Esquemas de datos en `schemas/`; `contracts/` queda solo para Solidity | Equipo |
| 2026-12-12 | Dinero en pesos COP enteros (`BIGINT`); solo el ledger usa centavos | Equipo (confirmar: la propuesta habla de centavos) |
| 2026-12-12 | VM compartida: identidad por llave SSH, carpeta `~/ws/<usuario>` y ramas con dueño (`<usuario>/*` o asignadas en `~/.team/ramas.tsv`); push tras cada cambio verificado | Equipo |
| 2026-12-12 | Bitácora por componente en `docs/componentes/`; se lee (rama del otro) y se actualiza antes de cada push | Equipo |
| 2026-12-12 | Listas restrictivas = CumplimientoPRO, integrada vía adaptador con salida estandarizada | Equipo |
| 2026-12-12 | El clon base se sincroniza solo con `origin/main` (cron + fast-forward). Antes de cada push se revisa `main` y se integra con merge (no rebase, para no hacer force-push) | Equipo |
