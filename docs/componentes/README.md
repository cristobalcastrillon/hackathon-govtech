# Bitácoras de componentes

Una por componente (AGENTS.md §9). Es la memoria compartida entre personas y
agentes de IA: qué hace cada pieza, qué expone, qué consume, en qué versión
va y qué cambió.

| Componente | Bitácora | Dueño | Rama(s) |
|---|---|---|---|
| Infra + datos (B1) | [infra-datos.md](infra-datos.md) | _TBD_ | — |
| Motor de cupos (B2) | [motor-cupos.md](motor-cupos.md) | daniel | `daniel/motor-cupos` |
| Proveedores / listas restrictivas (B3) | [proveedores.md](proveedores.md) | juan | `feat/vendors` |
| Núcleo CumplimientoPRO | [nucleo-cumplimiento.md](nucleo-cumplimiento.md) | daniel | `nucleo-sin-interfaz`, `proveedores` |
| Fraude + IA (B4) | [fraude-ia.md](fraude-ia.md) | cristobal | 🟡 alerta de sobrecosto |
| Ledger + satélite (B5) | [ledger-satelite.md](ledger-satelite.md) | _TBD_ | — |
| Frontend (B6) | [frontend.md](frontend.md) | _TBD_ | — |

Plantilla: [_plantilla.md](_plantilla.md).

## Leer la versión más reciente (no la de `main`)

La bitácora de otro componente suele estar más nueva en **su rama** que en `main`:

```bash
git fetch origin
git show origin/<rama>:docs/componentes/<componente>.md
git log origin/main..origin/<rama> --oneline   # qué cambió en esa rama y aún no está en main
```
