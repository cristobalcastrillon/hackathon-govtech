# Componente: Fraude + IA

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | cristobal |
| Rama(s) | `cristobal/sobrecosto` (sale de `daniel/motor-cupos`) |
| Bloque (AGENTS.md §2) | B4 |
| Estado | 🟡 en progreso: **alerta de sobrecosto** lista (precio de referencia a valor presente, gráfico de control, revisión de facturas en el libro y bloqueo del pago). Faltan extractor de facturas, DIAN simulada, duplicados y 3W/4W |
| Última actualización | 2026-12-13 · `feat: alerta de sobrecosto frente a la Tienda Virtual del Estado` |

## Qué hace
Detiene un pago cuando el precio unitario de una factura se sale de lo que el Estado ya pagó por lo mismo.

- **Precio de referencia** (`backend/services/price_benchmark.py`, funciones puras):
  - **Fuente**: ítems de órdenes de compra de la Tienda Virtual del Estado Colombiano (TVEC, `rgxm-mmea`). Trae cantidad y valor por ítem, así que da **precio por unidad**. SECOP II Contratos solo trae el total, sin cantidades.
  - **Base versionada**: `data/demo/precios_referencia_tvec.json`, con 6.400 ítems de bienes de emergencia de 2021 a 2026 (carpas, colchonetas, kits, tejas, tanques, plantas eléctricas…). Sirve sin internet.
  - **Valor presente**: con el IPC anual de Colombia del Banco Mundial (`FP.CPI.TOTL`). Los años sin dato se proyectan con la última variación.
- **Comparables**:
  - misma unidad y mismo producto principal (la primera palabra real de la descripción);
  - medidas compatibles con ±15 % («3x3», «1000l», «5kva»; acepta metros y centímetros);
  - similitud TF-IDF ≥ 0,30;
  - hasta 40 comparables. Con menos de 5, el resultado es `SIN_REFERENCIA`: no bloquea, pero queda a la vista.
- **Gráfico de control** (guía, Paso 4.2):
  - Se calcula sobre el logaritmo del precio: CL = mediana y σ = 1,4826·MAD, con piso 0,15.
  - Límites: UWL = CL·e^(2σ) y UCL = CL·e^(3σ).
  - Puntaje = 30·z − 20, de 0 a 100. Así el semáforo canónico (`PASS` < 40, `SOFT_ALERT_AUDIT` 40–69, `HARD_BLOCK` ≥ 70) cae justo en las líneas.
  - Solo se alerta por encima de la mediana. El sobrecosto estimado, (precio − CL) × cantidad, se cuenta solo con alerta o bloqueo.
  - Si σ > 0,6, la referencia se marca `dispersa` y se pide describir mejor el ítem.
- **En el libro** (eventos en `cupos_libro.py`, `tipo_ledger` `RECEIPT_GEE`):
  - **`PRECIOS_REVISADOS`**:
    - La empresa o la entidad declara los ítems de una factura ya cargada (tipo `FACTURA`).
    - Se guarda el resultado por ítem (CL, UWL, UCL, n, veredicto, explicación) y el sha256 de la base de precios usada. No se guardan los comparables.
    - Una factura se revisa una sola vez y no puede valer más que el contrato.
    - Las descripciones pasan el filtro de datos personales de `_nota`.
  - **`PRECIOS_AVALADOS`**:
    - Lo decide el auditor de la Nación, que no puede ser quien registró la factura, con una observación de al menos 15 caracteres.
    - `SOFT_ALERT_AUDIT` se puede aprobar o rechazar; `HARD_BLOCK` solo se puede rechazar.
  - **Pago** (`registrar_pago`):
    - `HARD_BLOCK` si el contrato tiene una revisión con alerta o bloqueo sin decisión del auditor.
    - También `HARD_BLOCK` si el pago cita una factura bloqueada o rechazada.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función | `price_benchmark.evaluar_factura(ref, items, con_puntos=True)` | `{semaforo, puntaje, items[{descripcion, unidad, cantidad, precio_unitario, valor, veredicto, puntaje, z, referencia{n, cl, uwl, ucl, sigma_log, dispersa, desde, hasta}, sobrecosto_estimado, puntos[]}], valor_total, sobrecosto_estimado, sin_referencia, fuente}` | no (sin esquema en `schemas/` todavía) |
| función | `price_benchmark.referencia_compartida()` | base cargada una vez por proceso | sí |
| operación del libro | `Libro.revisar_precios({contrato_id, nit?, documento, items})` / `Libro.avalar_precios({contrato_id, revision_id, decision, observacion})` | eventos `PRECIOS_REVISADOS` / `PRECIOS_AVALADOS`; estado en `contratos[id].revisiones_precio` | no |
| endpoint | `POST /api/precios/consultar` `{items}` | consulta sin escribir en el libro, con los puntos del gráfico | no |
| endpoint | `GET /api/precios/fuente` | metadatos de la base (fuente, sha256, IPC, parámetros) | no |
| endpoint | `POST /api/ejecucion/contrato/<id>/precios` y `/precios/aval` | devuelven el detalle del contrato con `revisiones_precio` | no |
| pantalla | `/precios` (Gobierno y Nación) | consulta con gráfico de control | — |
| pantalla | `/portal` y `/ejecucion` → pestaña Finanzas → «Precios de las facturas» | revisión y aval | — |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| `motor-cupos` (rama `daniel/motor-cupos`) | libro, contratos, documentos `FACTURA`, `registrar_pago`, `_nota` (filtro de datos personales), `_entidad_del_contrato`, pestañas del contrato en `ejecucion.js` | commit `ad167ce` |
| datos.gov.co | TVEC `rgxm-mmea` (sin el campo `solicitante`) | descarga 2026-12-13 |
| Banco Mundial | `FP.CPI.TOTL` Colombia | 2010–2025 (actualizado 2026-11-11) |

## Configuración
- No necesita variables de entorno. La base vive en `data/demo/precios_referencia_tvec.json` (1,3 MB).
- Para regenerarla (≈1 min, con red): `python -m scripts.precios_referencia [--desde 2021]`.

## Cómo probarlo
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests/test_price_benchmark.py backend/tests/test_precios_contrato.py backend/tests/test_precios_web.py -q
```
En la app: «Precios de referencia» → «Usar un ejemplo» → «Comparar precios». Sale una carpa 3x3 a $9 M bloqueada (mediana $3,18 M), un kit de aseo a $95 mil en alerta y un tanque de 1.000 l a $900 mil normal.

## Cambios por versión (más reciente arriba)
- 2026-12-13 — alerta de sobrecosto: `price_benchmark.py`, base TVEC + IPC, eventos `PRECIOS_REVISADOS`/`PRECIOS_AVALADOS`, bloqueo del pago, `/precios` y la sección en la pestaña Finanzas del contrato.
  - **Cambia para `motor-cupos`:** `registrar_pago` ahora puede responder `HARD_BLOCK` por precios. Se agregan permisos `revisar_precios` (las tres agrupaciones) y `avalar_precios` (Nación), y la pestaña «Precios de referencia» en los módulos de Gobierno y Nación.

## Coordinación pendiente
- Con `motor-cupos` (daniel):
  - Este cambio toca archivos de B2: `cupos_libro.py`, `ejecucion_web.py`, `ejecucion.js`, `cupos_web.py` e `inicio_web.py`. Va por PR a `daniel/motor-cupos` para que lo revise.
  - Falta decidir si todo pago debe citar una factura revisada. Hoy un pago sin factura pasa si no hay revisiones pendientes.
  - Falta decidir si el gasto reportado (`GASTO_REPORTADO`) debe pasar también por la revisión de precios.
- Con B1 (datos): llevar la base a ClickHouse cuando exista; hoy es un JSON versionado.

## Pendientes
- [ ] Leer los ítems de la factura con IA (`doc_extractor.py`) en vez de escribirlos a mano.
- [ ] DIAN simulada por CUFE (`dian_mock.py`) y facturas duplicadas (CUFE, NIT + número, casi duplicados).
- [ ] Precios de obra civil (por m², APU), que la TVEC no cubre.
- [ ] Alerta 3W/4W: dos entidades comprando lo mismo en el mismo municipio.
- [ ] Esquema `schemas/price_benchmark_result.schema.json`.
