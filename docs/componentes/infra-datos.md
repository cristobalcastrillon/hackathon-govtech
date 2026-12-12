# Componente: Infra + datos

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | _TBD_ |
| Rama(s) | — |
| Bloque (AGENTS.md §2) | B1 |
| Estado | 🔴 no iniciado |
| Última actualización | 2026-12-12 · creación de la bitácora |

## Qué hace
docker-compose (PostgreSQL 16, ClickHouse, Anvil), esquemas SQL e ingesta de datos.gov.co. Nota: en main ya existen `data/diagnostico_actual_sismo_2026.json` y `data/diagnostico_rubros_actual.csv` (commit `e40e748`, Daniel) sin dueño de componente asignado.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función / endpoint / tabla / archivo | `...` | `schemas/<x>.schema.json` o descripción | sí / no |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| `<componente>` (rama `<rama>`) | `...` | commit `<hash>` / esquema tal |

## Configuración
Variables de entorno, archivos de datos y servicios que necesita.

## Cómo probarlo
Comando(s) concretos.

## Cambios por versión (más reciente arriba)
- `<hash>` AAAA-MM-DD — qué cambió. **⚠️ ROMPE:** qué se rompe para quién (si aplica).

## Coordinación pendiente
- Con `<componente>`: qué hay que alinear y quién lo hace.

## Pendientes
- [ ] ...
