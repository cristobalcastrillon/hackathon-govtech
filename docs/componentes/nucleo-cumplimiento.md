# Componente: Núcleo CumplimientoPRO

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.
>
> _Estado inicial redactado al crear la bitácora, a partir del commit `dc32244`. El dueño debe confirmarlo._

| Campo | Valor |
|---|---|
| Dueño | daniel |
| Rama(s) | `nucleo-sin-interfaz` (también existe en `dacal1103/CumplimientoPro`) |
| Bloque (AGENTS.md §2) | apoyo a B3 |
| Estado | 🟢 usable por otros (en rama, no en main) |
| Última actualización | 2026-12-12 · commit `dc32244` |

## Qué hace
Lógica de debida diligencia de CumplimientoPRO como librería y CLI, sin la app web, en `nucleo/`: 19 fuentes (listas, APIs y portales con captcha), motor con caché de 3 días y flujo empresa + representantes.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función | `cumplimiento.consultar(datos, fuentes=None, ...)` | `informe["resultados"]` (uno por fuente) + `informe["nivel_riesgo"]` | sí |
| función | `cumplimiento.consultar_empresa(datos_empresa, representantes=None, ...)` | empresa + representantes | sí |
| función | `cumplimiento.consultar_fuente(fuente_id, datos)` | un resultado | sí |
| CLI | `python -m cumplimiento {fuentes,estado,descargar,consultar,empresa,documento}` | | sí |

Cada resultado trae: `fuente` (id: `onu`, `procuraduria`, `contraloria`, `ofac`…), `fuente_nombre`, `estado` (`limpio` · `coincidencia` · `coincidencia_nombre` · `no_consultada` · `omitida`), `encontrados`, `registros`, y `error` o `motivo` cuando aplica. Aún no hay esquema en `schemas/`.

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| Portales y listas oficiales (externas) | ver `nucleo/README.md` | — |

## Configuración
`OPENAI_API_KEY`, `TWOCAPTCHA_API_KEY`, `BDME_USUARIO`, `BDME_PASSWORD`, opcionales `COLOMBIA_PROXY`, `BM_API_KEY`, `INHABILIDADES_EMPRESA`, `INHABILIDADES_NIT`, `CUMPLI_DATOS`. Dependencias pesadas: Playwright, OpenAI, pandas (ver `nucleo/pyproject.toml`). Aún no están en `.env.example`.

## Cómo probarlo
```bash
cd nucleo && pip install -e ".[pruebas]" && python -m pytest
```

## Cambios por versión (más reciente arriba)
- `dc32244` 2026-12-12 — núcleo completo copiado a este repo en `nucleo/`.

## Coordinación pendiente
- Con **Proveedores** (juan): el adaptador espera `lista_id` y habla HTTP con la app web; el núcleo usa `fuente` y se importa como librería.
- **Licencia:** el repo del hackathon es MIT y el adaptador de Juan dice que CumplimientoPRO es propietario. Confirmar que el código de `nucleo/` puede publicarse bajo MIT o separarlo.

## Pendientes
- [ ] Esquema del resultado en `schemas/` + ejemplo.
- [ ] Variables en `.env.example`.
