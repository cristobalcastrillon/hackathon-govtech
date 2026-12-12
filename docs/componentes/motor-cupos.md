# Componente: Motor de cupos

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | daniel |
| Rama(s) | `daniel/motor-cupos` (sale de `proveedores`) |
| Bloque (AGENTS.md §2) | B2 |
| Estado | 🟡 en progreso: motor, libro de eventos, API y pantalla listos dentro de la app de proveedores; falta el router FastAPI y el paso a Postgres |
| Última actualización | 2026-12-12 · `feat: motor de cupos con prioridad difusa, libro de eventos y pantalla /cupos` |

## Qué hace
Reparte el presupuesto de la emergencia entre rubros y controla que ninguna compra pase el cupo de su rubro.

- **Prioridad difusa (Sugeno, reglas R1–R9).** Entradas: brecha relativa (lo que falta frente a la necesidad), urgencia, severidad y vulnerabilidad. Salida: puntaje 0–100 y banda P1–P4. Cada resultado dice qué reglas se activaron y cuánto.
- **Reparto con techo (water-filling).** Lo ya obligado se respeta. La plata libre se reparte con peso `(puntaje/100)^k × lo que falta`, y ningún rubro recibe más de lo que le falta. Lo que nadie necesita queda en una reserva visible. Los redondeos usan restos mayores (Hamilton), así que todo suma al peso exacto.
- **Parámetros:** exponente `k` (1–4), pisos por rubro (% del total, p. ej. para salud y agua) y `fase_pct` (qué parte de la necesidad se busca cubrir en este horizonte).
- **Recálculo por eventos y con aprobación.** Una compra nunca cambia los porcentajes. Los cambian solo un aporte o retiro, una necesidad verificada o un cambio de parámetros, y únicamente cuando el coordinador aprueba la propuesta. También hay ajuste manual (`MANUAL_OVERRIDE`) con motivo obligatorio.
- **Estados de rubro:**
  - `ACTIVE`: tiene cupo disponible.
  - `BLOCKED_CAP`: cupo lleno.
  - `FROZEN_DEFICIT`: lo obligado supera el tope. No se cancela nada, solo se impiden reservas nuevas.
  - `COMPLETED`: la necesidad está cubierta.
- **Libro de eventos** (SQLite, cadena de hashes SHA-256). El estado se reconstruye reproduciendo los eventos. Cada evento guarda usuario, fecha, `tipo_ledger` y hash, así que una alteración rompe la verificación. Las escrituras usan `BEGIN IMMEDIATE`: con 40 reservas concurrentes entran exactamente las que caben.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función pura | `backend.services.budget_engine.evaluar_prioridad(brecha, urgencia, severidad, vulnerabilidad)` | `{puntaje, banda, cubierta, entradas, pertenencias, reglas[]}` | sí |
| función pura | `budget_engine.proponer_cupos(rubros: list[RubroEntrada], total_general, Parametros)` | por rubro: `tope, general, agregado, piso, pct_total, pct_plata_libre, prioridad, estado`; Σ general + reserva = total_general | sí |
| clase | `backend.services.cupos_libro.Libro(ruta_db, ruta_base, ruta_demo=None, exigir_doble_validacion=False)` | métodos abajo; errores `ErrorCupo` | no (falta esquema) |
| método | `Libro.reservar({rubro_id, monto, descripcion, proveedor_nit?, municipio_divipola?}, usuario)` | **compuerta de cupo para B4**. Si no cabe: `HARD_BLOCK` (409) con `details.disponible/pedido/faltante` | no |
| método | `Libro.cerrar_reserva(asignacion_id, {monto_final}, usuario)` | el remanente vuelve al cupo del rubro (`AUTO_SWEEP`); `monto_final = 0` cancela | no |
| método | `Libro.vista()` / `Libro.eventos(limite, libro)` / `Libro.verificar_cadena()` | vista con totales, rubros (vigente y propuesta), actores, asignaciones, necesidades y recálculo sugerido | no |
| tabla | `cupos_eventos` (SQLite, `CUPOS_DB_PATH`) | `libro, seq, creado, tipo, tipo_ledger, usuario, payload, prev_hash, hash` | no |
| eventos | `tipo_ledger` ∈ `CAP_CHANGE`, `NEED_UPDATE`, `ALLOCATION` | vocabulario canónico §7 | sí |
| HTTP (Flask, app de proveedores) | `GET /cupos`, `GET /api/caps`, `GET /api/caps/eventos`, `POST /api/caps/recalculate`, `POST /api/caps/parametros`, `POST /api/caps/reservas`, `POST /api/caps/reservas/{id}/cerrar`, `POST /api/caps/libros`, `POST /api/actors/contributions`, `POST /api/actors/withdrawals`, `POST /api/needs`, `PATCH /api/needs/{id}/verify` | errores `{"error": {"code", "message", "details"}}`; dinero en pesos COP enteros (se aceptan como texto) | no |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| Datos base (Daniel) | `data/diagnostico_actual_sismo_2026.json`: presupuesto, actores, rubros y variables difusas (en millones COP) | commit `e40e748` |
| App web CumplimientoPRO (`proveedores`) | `login_required`, `get_current_user()` (devuelve `(usuario: dict, empresa)`), `MODO_LIBRE`, `SUPERADMIN_EMAILS`, verificación de origen en `/api/*` | `origin/proveedores` `13fd69c` |

## Configuración
Variables (en `cumplimientopro/.env.example`), todas opcionales:

| Variable | Qué es | Por defecto |
|---|---|---|
| `CUPOS_DB_PATH` | base SQLite del libro | `web/cumpi-data/cupos.db` |
| `CUPOS_DIAGNOSTICO` | datos base | `data/diagnostico_actual_sismo_2026.json` |
| `CUPOS_ESCENARIO_DEMO` | guion simulado | `data/demo/cupos_escenario_demo.json` |
| `CUPOS_DOBLE_VALIDACION` | `1` = quien verifica una necesidad debe ser otra persona | `0` |

El motor solo usa la librería estándar de Python (sin dependencias nuevas).

## Cómo probarlo
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests -q   # 36 pruebas: motor, libro, concurrencia y API
```
En la app (con sesión iniciada): `http://<host>:5055/cupos`, o el botón **Cupos** de la barra inferior del menú lateral. Para la demo: «Abrir un libro nuevo → escenario demo». El libro anterior queda guardado.

## Cambios por versión (más reciente arriba)
- 2026-12-12 — Integrado `origin/proveedores` `4d869d7` (tema visual nuevo de la app, NIT desde RUT/cámara). Sin cambios en el motor; el botón **Cupos** toma los colores del tema nuevo.
- 2026-12-12 — Integrado `origin/proveedores` `13fd69c` (IA Vertex, RUT sin IA). Sin cambios en el motor; `.env.example` conserva las variables de ambos lados.
- 2026-12-12 — Primera versión: motor difuso (R1–R9) con reparto con techo, pisos, fase y reserva; libro de eventos con hashes encadenados y concurrencia segura; escenario demo simulado; API y pantalla `/cupos` en la app de proveedores; 36 pruebas.

## Coordinación pendiente
- **Fraude + IA (B4):**
  - `POST /api/allocations` debe llamar a `Libro.reservar` antes de sus demás controles: el `HARD_BLOCK` de cupo va primero.
  - La factura final llama a `Libro.cerrar_reserva` para devolver el remanente.
- **Ledger (B5):** el outbox puede leer `cupos_eventos` (ya trae `tipo_ledger` y hash SHA-256). Los montos van en pesos; pasarlos a centavos le toca a `blockchain_anchor.py`.
- **Infra (B1):**
  - El libro usa SQLite. Al existir Postgres, la misma tabla de eventos se puede mover allá.
  - El `Dockerfile` de `cumplimientopro/` no copia `backend/` ni `data/`. Sin cambiarlo, en Docker la app arranca sin `/cupos` y lo avisa en el log.
- **Esquemas:** proponer `schemas/caps_state.schema.json` (la vista de `GET /api/caps`) en un PR propio, avisando a B4 y B6.
- **Guía §7.1:** registrados los endpoints extra (`GET /api/caps`, eventos, parámetros, reservas, libros, retiros).
- **Propuesta para AGENTS §11** (decisión común, pendiente del equipo):
  - Los topes cambian solo por eventos y con aprobación del coordinador; las compras nunca recalculan.
  - Urgencia, severidad y vulnerabilidad son semillas estimadas mientras no haya fuente EDAN/RUD.
- **Datos base:** el actor `PRIVADOS_ONG_CONSOLIDADO` trae el tipo `PRIVADO_ONG`, que no es canónico. El cargador lo trata como `PRIVADO` y lo advierte. Lo ideal es corregirlo en el JSON (lo hace Daniel, dueño del archivo).

## Pendientes
- [ ] Router FastAPI (`backend/routers/caps.py`, `actors_needs.py`) delgado sobre el mismo `Libro`.
- [ ] Esquema `schemas/caps_state.schema.json` con su ejemplo.
- [ ] Fuente real para urgencia, severidad y vulnerabilidad (hoy son semillas del diagnóstico).
- [ ] Velocidad de ejecución por rubro como entrada del motor (hoy no está en los datos).
- [ ] Prueba de estrés con más hilos (`scripts/stress_test_concurrency.py`).
