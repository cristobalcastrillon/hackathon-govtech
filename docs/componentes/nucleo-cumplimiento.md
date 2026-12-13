# Componente: Núcleo CumplimientoPRO

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.
>
> _Estado inicial redactado al crear la bitácora, a partir del commit `dc32244`. El dueño debe confirmarlo._

| Campo | Valor |
|---|---|
| Dueño | daniel |
| Rama(s) | `nucleo-sin-interfaz` (núcleo sin interfaz) · `proveedores` (app web completa en `cumplimientopro/`) |
| Bloque (AGENTS.md §2) | apoyo a B3 |
| Estado | 🟢 usable por otros (en rama, no en main) |
| Última actualización | 2026-12-12 · rama `proveedores` (app web completa) |

## Qué hace
Lógica de debida diligencia de CumplimientoPRO como librería y CLI, sin la app web, en `nucleo/`: 19 fuentes (listas, APIs y portales con captcha), motor con caché de 3 días y flujo empresa + representantes.

**App web completa (rama `proveedores`, carpeta `cumplimientopro/`):** la aplicación Flask original con su interfaz (sin logos ni historial de git). Es la que llama el adaptador de Proveedores por HTTP. Diferencias con el original:
- IA configurable por entorno: `LLM_PROVIDER=gemini` usa la API de Gemini compatible con OpenAI.
- `CUMPI_MODO_LIBRE=1`: cualquier cuenta consulta sin plan y sin descontar cupo (pruebas/demos).
- `CUMPI_SUPERADMINS`: los correos de superadministrador salen del entorno, no del código.
- Listas (OFAC, ONU, BID, DIAN): si se consulta con documento y un registro coincide solo por nombre pero en la lista tiene **otro** número de identificación, se descarta como homónimo (`homonimos_descartados`, `homonimos`, `detalle`) y la fuente queda `limpio`. Si el registro no trae número, sigue como coincidencia por nombre.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función | `cumplimiento.consultar(datos, fuentes=None, ...)` | `informe["resultados"]` (uno por fuente) + `informe["nivel_riesgo"]` | sí |
| función | `cumplimiento.consultar_empresa(datos_empresa, representantes=None, ...)` | empresa + representantes | sí |
| función | `cumplimiento.consultar_fuente(fuente_id, datos)` | un resultado | sí |
| CLI | `python -m cumplimiento {fuentes,estado,descargar,consultar,empresa,documento}` | | sí |
| HTTP (app web) | `POST /login`, `POST /api/analizar`, `GET /api/job/<id>` | resultados con `lista_id`, `estado`, `encontrados`, `registros`; nuevos y opcionales: `homonimos_descartados`, `homonimos`, `alias_coincidente` | sí |

Cada resultado trae: `fuente` (id: `onu`, `procuraduria`, `contraloria`, `ofac`…), `fuente_nombre`, `estado` (`limpio` · `coincidencia` · `coincidencia_nombre` · `no_consultada` · `omitida`), `encontrados`, `registros`, y `error` o `motivo` cuando aplica. Aún no hay esquema en `schemas/`.

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| Portales y listas oficiales (externas) | ver `nucleo/README.md` | — |

## Configuración
`OPENAI_API_KEY`, `TWOCAPTCHA_API_KEY`, `BDME_USUARIO`, `BDME_PASSWORD`, opcionales `COLOMBIA_PROXY`, `BM_API_KEY`, `INHABILIDADES_EMPRESA`, `INHABILIDADES_NIT`, `CUMPLI_DATOS`. Dependencias pesadas: Playwright, OpenAI, pandas (ver `nucleo/pyproject.toml`). Aún no están en `.env.example`.

App web: variables en `cumplimientopro/.env.example` (`CUMPI_SECRET` obligatoria; IA con `LLM_PROVIDER`, `GEMINI_API_KEY`, `LLM_MODEL*`; `CUMPI_MODO_LIBRE`, `CUMPI_SUPERADMINS`). Las listas descargadas van en las carpetas `bases OFAC/`, `Bases ONU/`, etc., que no se suben a git.

## Cómo probarlo
```bash
cd nucleo && pip install -e ".[pruebas]" && python -m pytest
```
App web (en la VM corre en el puerto 5055; se entra con un túnel `ssh -L 5055:localhost:5055 equipo@<ip>`):
```bash
cd cumplimientopro/web && pip install -r ../requirements.txt && CUMPI_SECRET=<16+ caracteres> gunicorn -b 0.0.0.0:5055 app:app
```

## Cambios por versión (más reciente arriba)
- 2026-12-13 — Integración con la API de Croma (`api.croma.run`): consultas oficiales (Procuraduría, Registraduría, RUES, Contraloría, Policía, BDME, PEP, Rama Judicial, Supersociedades) por `cumplimientopro/src/croma_client.py`, variables `CROMA_*` en `cumplimientopro/.env.example`, ajustes en bots, buscador, libro, macheo y pantallas, y pruebas de auditoría de regresiones. Estos cambios aparecieron sin commit en la carpeta (03:44, autor sin identificar) y se guardaron a pedido de Daniel.
- rama `proveedores` 2026-12-12 — app web completa en `cumplimientopro/`: IA solo Gemini por entorno, modo libre sin planes, superadmins por entorno, descarte de homónimos con otro documento en OFAC/ONU/BID/DIAN. Cambio **compatible** con el adaptador de Proveedores (solo agrega campos).
- `dc32244` 2026-12-12 — núcleo completo copiado a este repo en `nucleo/`.

## Coordinación pendiente
- ⚠️ **Croma es un tercero:** con `CROMA_API_KEY` puesta, nombres y números de documento salen hacia `api.croma.run`. Revisar con el equipo si cumple la Ley 1581 (AGENTS.md §6) antes de usarlo en la demo.
- Con **Proveedores** (juan): el adaptador espera `lista_id` y habla HTTP con la app web; el núcleo usa `fuente` y se importa como librería. La app web completa ya está en la rama `proveedores` (revisado contra `70aa371` de `feat/vendors`: mismos endpoints y estados). Con `CUMPI_MODO_LIBRE=1` las consultas del adaptador no gastan cupo.
- **Licencia:** el repo del hackathon es MIT y el adaptador de Juan dice que CumplimientoPRO es propietario. Confirmar que el código de `nucleo/` puede publicarse bajo MIT o separarlo.

## Pendientes
- [ ] Esquema del resultado en `schemas/` + ejemplo.
- [ ] Variables en el `.env.example` de la raíz (las de la app web están en `cumplimientopro/.env.example`).
