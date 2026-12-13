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
- 2026-12-13 — `juan/forseti-postulante` trae `juan/forseti-v2` (que ya trae `daniel/motor-cupos`). Reporte: se conserva el diseño nuevo y el detalle desplegable muestra lo que encontró Croma en RUES y Supersociedades (sin la etiqueta de origen). Postulación: el aviso de «enviada» incluye la explicación de fallas y los botones «Volver a enviar» / «Corregir mis datos» (PR #18); al reabrir sale del modo lectura. `#paso-estado` queda como ancla al final de la página para la lista de procesos de `proyectos_postulacion.js` (Daniel). Dashboard de Match: usa `urlSegura` y desactiva «Postularme» mientras responde.
- 2026-12-13 — rama `juan/forseti-postulante` (sale de `juan/forseti-v2`): **reporte** de debida diligencia rehecho (`reporte.html` + `static/reporte-v2.css`): el veredicto de riesgo, las cifras y el análisis van arriba; el detalle queda por sujeto en listas desplegables, sin la URL de cada fuente ni el nombre del sujeto repetido en cada fila, y sin la vista duplicada por categoría (el análisis financiero pasa a `_reporte_financiero.html`, sin cambios). **Postulación**: pasos con ícono y navegables (Cuenta, Empresa, Representantes, Revisión y envío); una vez enviada se recorren en solo lectura; la pantalla de «enviada» pasa a ser un aviso arriba y, al enviar, un modal animado lleva al dashboard. **Menú hamburguesa** del postulante (`_menu_postulante.html`) en postulación, /proveedores y /macheo. «Proyectos que le encajan» pasa a **Proyectos con Match**; /macheo es un dashboard con filtros por puntaje, departamento, municipio, grupo de proyectos y texto, con el estado de la postulación arriba. Sin cambios de API ni de datos.
- 2026-12-13 — `juan/forseti-v2` trae `daniel/motor-cupos` (PR #18 de Cristóbal, Croma, capacidad financiera y lista de procesos en la postulación). Conflicto en `macheo.js`: se toma la lógica de Daniel (botón desactivado mientras se postula) con el texto «actividad». Los textos visibles nuevos de `proyectos_postulacion.js` pasan de «libro mayor» a «actividad».
- 2026-12-13 — rama `juan/forseti-v2` (sale de `juan/forseti-oscuro`): isotipo F de Forseti (`templates/_logo.html`) en landing, módulos, login, postulación y admin; «Libro mayor» pasa a **Actividad** en los textos visibles (rutas `/libro` sin cambio); la landing quita la consola `forseti libro verificar`, sus CTA llevan a registrarse (`/postulacion`) o ingresar (`/login`), y el héroe trae un mapa propio de los procesos de SECOP II del sismo por municipio (`scripts/generar_mapa_sismo.py` → `static/img/mapa-sismo.svg`, desde `data/demo/secop_procesos_sismo.json`) sobre un degradado verde con grano. Las páginas /gobierno, /nacion y /proveedores pasan a relato tipo landing: stepper de 4 pasos con estado, cifra real de `/api/inicio` y acción; el detalle con gráficos queda debajo. Sin cambios de API ni de datos.
- 2026-12-13 — rama `juan/forseti-oscuro` (sale de `daniel/motor-cupos`): trae el modo oscuro del PR #12 (login, postulación, admin, reporte) y lo extiende a los módulos (/nacion, /gobierno, /proveedores, /cupos, /libro, /macheo). Mismo recoloreo por propiedad sobre `cupos.css`, `inicio.css` e `inicio.js`; `tema-oscuro.css` se enlaza en `cupos.html`, `libro.html`, `macheo.html` y `modulo.html` y redefine sus variables (`--brd`, `--morado`, `--verde`, `--s-*`…). Paletas de gráficos más visibles en fondo negro. Solo estilo: no cambian rutas, lógica ni contratos.
- 2026-12-13 — `juan/forseti-landing`: trae `c870719` de Daniel (módulos /proveedores, /gobierno, /nacion) y rehace la entrada `/` en oscuro, con estructura tipo landing de producto: encabezado grande con la propuesta de valor, consola del libro mayor en vivo, banda de cifras, tres pilares, los 4 pasos, las tarjetas de módulo de Daniel, cierre y pie. Hoja propia `static/landing.css` (solo la carga `inicio.html`); en `inicio.js` solo cambia `pintarSelector` y se agrega `etapas4`. Las páginas de módulo no cambian (siguen con su flujo de 8 etapas). Inspirado en el estilo de neon.com, sin copiar su contenido, código ni imágenes.
- 2026-12-13 — rama `juan/forseti-landing` (sale de `daniel/motor-cupos`): el producto pasa a llamarse **Forseti** en toda la app web (títulos, barra, login, postulación, admin, reporte y docstrings; no cambian carpetas, variables `CUMPI_*` ni rutas). La landing `/` se simplifica: mensaje centrado en la propuesta de valor, tres pilares (Prioriza, Verifica, Rinde cuentas) y el flujo pasa de 8 etapas a 4 pasos (Priorizar, Publicar proyectos, Verificar proveedores, Reservar y pagar). Solo texto y estilo: `/api/inicio` no cambia.
- 2026-12-13 — rama `juan/cumplimientopro-estilo-stripe` (PR #12): el tema pasa a **modo oscuro** (fondo negro, botón principal blanco, acento verde neón). `tema-stripe.css` se reemplaza por `static/tema-oscuro.css`. Los colores de `style.css`, `reporte.css`, `app.js` y las plantillas quedan como tokens `--o-*` según la propiedad (fondo, texto o borde). El reporte vuelve a ser claro al imprimirlo (`@media print`). Solo estilo.
- 2026-12-12 — rama `juan/cumplimientopro-estilo-stripe` (sale de `proveedores`): tema visual inspirado en Stripe para la app web de CumplimientoPRO. Nuevo `cumplimientopro/web/static/tema-stripe.css` enlazado en las 9 plantillas, y paleta azul/amarillo cambiada a navy/morado en `style.css`, `reporte.css`, `app.js` y plantillas. Solo estilo: no cambia rutas, lógica ni contratos.
- `70aa371` 2026-12-12 — adaptador con modos `demo` y `cumplimientopro`, fixtures y pruebas.

## Coordinación pendiente
- Con **Motor de cupos** (daniel): `backend/tests/test_macheo.py::test_modulos_por_grupo_y_entrada` busca el texto «Proyectos que le encajan» en /macheo. La pestaña ahora se llama «Proyectos con Match»; mientras él actualiza su prueba, el subtítulo de /macheo conserva esa frase. Además, `macheo.recomendar` devuelve los mejores (30 + hasta 15 por grupo): el dashboard filtra sobre esos. Si se quieren filtrar todos, falta un parámetro en su API.
- Con **Motor de cupos** (daniel): `juan/forseti-oscuro` recolorea `cupos.css`, `inicio.css`, `inicio.js` y `macheo.js`, que son suyos. Si él sigue cambiando colores ahí, habrá conflictos: se resuelven tomando su versión y repitiendo el recoloreo.
- Con **Motor de cupos** (daniel, `daniel/motor-cupos`): `juan/forseti-landing` cambia su `inicio.html`, `inicio.js`, `inicio.css`, `_nav.html` y el nombre en las plantillas de `cumplimientopro/web/`. Falta su visto bueno. El cambio de nombre también toca archivos de `proveedores` (login, postulación, admin, reporte).
- Con **Núcleo CumplimientoPRO** (daniel, `proveedores`): la rama `juan/cumplimientopro-estilo-stripe` cambia archivos de `cumplimientopro/web/` que son suyos. Falta su visto bueno antes de integrarla. Si Daniel sigue tocando esos CSS o plantillas, habrá conflictos de colores al hacer rebase.
- Con **Núcleo CumplimientoPRO** (daniel, `nucleo-sin-interfaz`): el núcleo reemplaza la app web como librería (`cumplimiento.consultar` / `consultar_empresa`). Sus resultados identifican la lista con `fuente`, no con `lista_id`: el adaptador actual los dejaría todos como `no_consultada`. Falta decidir si se agrega un modo `nucleo` y quién lo hace.
- Con **Núcleo CumplimientoPRO**: `consultar_empresa` cubre empresa + representantes (resuelve el hueco de Contraloría con NIT).

## Pendientes
- [ ] `vendor_vetting.py` y `routers/vendors.py`.
- [ ] Modo `nucleo` en el adaptador (ver coordinación).
