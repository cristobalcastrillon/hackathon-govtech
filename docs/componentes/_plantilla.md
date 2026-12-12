# Componente: <nombre>

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | <usuario> |
| Rama(s) | `<rama>` |
| Bloque (AGENTS.md §2) | B? |
| Estado | 🔴 no iniciado · 🟡 en progreso · 🟢 usable por otros · ✅ integrado en main |
| Última actualización | AAAA-MM-DD · commit `<hash corto>` |

## Qué hace
Una o dos frases.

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
