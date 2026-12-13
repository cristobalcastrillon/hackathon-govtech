# Componente: Proveedores / listas restrictivas

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.
>
> _Estado inicial redactado al crear la bitácora, a partir del commit `70aa371`. El dueño debe confirmarlo._

| Campo | Valor |
|---|---|
| Dueño | juan |
| Rama(s) | `feat/vendors` |
| Bloque (AGENTS.md §2) | B3 |
| Estado | 🟡 en progreso (adaptador listo; falta `vendor_vetting.py` y router) |
| Última actualización | 2026-12-12 · commit `70aa371` |

## Qué hace
Adaptador único hacia CumplimientoPRO: consulta listas restrictivas de un documento y devuelve el resultado estandarizado que usa la validación de proveedores.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función | `backend.services.restrictive_lists.consultar(documento, nombre, tipo_documento="NIT", listas=None, secop=None)` | `schemas/restrictive_lists_result.schema.json` | sí |
| función | `consultar_con_evidencia(...)` → `(resultado, evidencia)` | evidencia = JSON cuyo SHA-256 es `evidence_hash` | sí |
| función | `fuentes_vinculantes_faltantes(resultado)` | lista de vinculantes no cubiertas | sí |
| excepción | `ConsultaIncompleta` | se lanza si una fuente vinculante no se pudo consultar | sí |
| dataclass | `SancionesSecop(caducidad, multas)` | lo calcula quien llama desde `ch_secop_sanctions` | sí |

Vinculantes (→ `HARD_BLOCK`): `ONU`, `SIRI`, `CONTRALORIA`, `SECOP_CADUCIDAD`.

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| App web CumplimientoPRO (externa, HTTP) | `/login`, `/api/analizar`, `/api/job/<id>`; resultados con `lista_id` | rama `main` de `dacal1103/CumplimientoPro` |
| Infra + datos (B1) | `ch_secop_sanctions` para construir `SancionesSecop` | aún no existe |

## Configuración
`RESTRICTIVE_LISTS_MODE` (`demo` por defecto | `cumplimientopro`), `RESTRICTIVE_LISTS_DEMO_FILE`, `CUMPLIMIENTOPRO_URL`, `CUMPLIMIENTOPRO_EMAIL`, `CUMPLIMIENTOPRO_PASSWORD`, `CUMPLIMIENTOPRO_LISTAS`, `CUMPLIMIENTOPRO_TIMEOUT_S`. Fixtures: `data/demo/restrictive_lists.json`.

## Cómo probarlo
```bash
pip install -r backend/requirements.txt && python -m pytest backend/tests/test_restrictive_lists.py
```

## Cambios por versión (más reciente arriba)
- 2026-12-13 — misma rama: el tema pasa a **modo oscuro** (fondo negro, botón principal blanco, acento verde neón). `tema-stripe.css` se reemplaza por `static/tema-oscuro.css`. Los colores de `style.css`, `reporte.css`, `app.js` y las plantillas quedan como tokens `--o-*` según la propiedad (fondo, texto o borde). El reporte vuelve a ser claro al imprimirlo (`@media print`). Solo estilo.
- 2026-12-12 — rama `juan/cumplimientopro-estilo-stripe` (sale de `proveedores`): tema visual inspirado en Stripe para la app web de CumplimientoPRO. Nuevo `cumplimientopro/web/static/tema-stripe.css` enlazado en las 9 plantillas, y paleta azul/amarillo cambiada a navy/morado en `style.css`, `reporte.css`, `app.js` y plantillas. Solo estilo: no cambia rutas, lógica ni contratos.
- `70aa371` 2026-12-12 — adaptador con modos `demo` y `cumplimientopro`, fixtures y pruebas.

## Coordinación pendiente
- Con **Núcleo CumplimientoPRO** (daniel, `proveedores`): la rama `juan/cumplimientopro-estilo-stripe` cambia archivos de `cumplimientopro/web/` que son suyos. Falta su visto bueno antes de integrarla. Si Daniel sigue tocando esos CSS o plantillas, habrá conflictos de colores al hacer rebase.
- Con **Núcleo CumplimientoPRO** (daniel, `nucleo-sin-interfaz`): el núcleo reemplaza la app web como librería (`cumplimiento.consultar` / `consultar_empresa`). Sus resultados identifican la lista con `fuente`, no con `lista_id`: el adaptador actual los dejaría todos como `no_consultada`. Falta decidir si se agrega un modo `nucleo` y quién lo hace.
- Con **Núcleo CumplimientoPRO**: `consultar_empresa` cubre empresa + representantes (resuelve el hueco de Contraloría con NIT).

## Pendientes
- [ ] `vendor_vetting.py` y `routers/vendors.py`.
- [ ] Modo `nucleo` en el adaptador (ver coordinación).
