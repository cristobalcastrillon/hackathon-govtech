# Componente: Fraude + IA

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | cristobal |
| Rama(s) | `cristobal/sobrecosto` (sale de `daniel/motor-cupos`) |
| Bloque (AGENTS.md §2) | B4 |
| Estado | 🟡 en progreso: listos la **alerta de sobrecosto** (precio de referencia a valor presente y gráfico de control), la **lectura automática de la factura** (XML UBL 2.1 sin IA; PDF o foto con la IA de la app), la **DIAN simulada** por CUFE y los **duplicados exactos**; todo queda en el libro y bloquea el pago. Faltan los cuasi-duplicados y *smurfing*, la constancia de recibido y 3W/4W |
| Última actualización | 2026-12-13 · `feat: lectura automática de la factura y DIAN simulada` (sobre `c893043` de `daniel/motor-cupos`, que ya trae el PR #22) |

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

- **Lectura de la factura** (`backend/services/doc_extractor.py`, guía Paso 4.1):
  - **XML UBL 2.1**: la factura electrónica de verdad, sola o dentro del `AttachedDocument`. Se lee sin IA y con confianza 1: número, CUFE, fecha y hora, NIT y razón social del emisor, NIT del comprador, subtotal, IVA/INC/ICA, total e ítems. Las unidades UN/ECE se traducen a las del módulo de precios.
  - **PDF con texto**: reglas para CUFE, NIT, número, fecha, subtotal y total. Si hay IA, ella propone los ítems (se le manda el texto, no el archivo).
  - **Foto o PDF escaneado**: solo con IA (visión).
  - La IA entra como función inyectada (`llm(prompt, media)`). En la web es la misma de la app (`llm_client`); sin clave, se leen solo el XML y el encabezado del PDF.
  - Un XML con `DOCTYPE` o entidades se rechaza.
- **DIAN simulada** (`backend/services/dian_mock.py`, guía Paso 4.3; todo marcado `"simulado": true`):
  - Recalcula el CUFE con la fórmula del anexo técnico (SHA-384 de número, fecha, hora, valores, impuestos 01/04/03, total, NIT emisor, NIT comprador, clave técnica y ambiente). La **clave técnica es simulada**: se deriva del NIT del emisor, así que solo validan las facturas de prueba que genera el mismo módulo (`emitir_factura_simulada`).
  - Comprueba que el emisor sea la empresa del contrato, que el comprador sea la entidad (`entidad_nit` del proceso SECOP II; si falta, queda sin comparar) y que subtotal + impuestos = total.
  - Estados: `VALIDADA_DIAN`, `RECHAZADA_DIAN` (lleva a `HARD_BLOCK`) y `NO_VERIFICABLE` (sin XML; lleva a `SOFT_ALERT_AUDIT`, pide aval).
- **Revisión de la factura en el libro**: el semáforo es el peor entre el precio, la DIAN y el cuadre de los ítems.
  - El encabezado (CUFE, número, totales) lo lee el **servidor** del archivo guardado; el navegador solo manda los ítems.
  - Con XML, los ítems deben sumar el subtotal de la factura (si no, `VALIDATION`). Con PDF, si no cuadran, la factura pasa a alerta.
  - **Duplicado exacto** en cualquier contrato (mismo CUFE, o mismo número normalizado de la misma empresa) → `HARD_BLOCK` y no se registra.
  - El libro guarda número, CUFE, fecha, subtotal, total, cómo se leyó y el resultado de la DIAN. **No** guarda NIT ni razón social: el emisor es la empresa del contrato y el comprador su entidad.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función | `price_benchmark.evaluar_factura(ref, items, con_puntos=True)` | `{semaforo, puntaje, items[{descripcion, unidad, cantidad, precio_unitario, valor, veredicto, puntaje, z, referencia{n, cl, uwl, ucl, sigma_log, dispersa, desde, hasta}, sobrecosto_estimado, puntos[]}], valor_total, sobrecosto_estimado, sin_referencia, fuente}` | no (sin esquema en `schemas/` todavía) |
| función | `price_benchmark.referencia_compartida()` | base cargada una vez por proceso | sí |
| operación del libro | `Libro.revisar_precios({contrato_id, nit?, documento, items})` / `Libro.avalar_precios({contrato_id, revision_id, decision, observacion})` | eventos `PRECIOS_REVISADOS` / `PRECIOS_AVALADOS`; estado en `contratos[id].revisiones_precio` | no |
| endpoint | `POST /api/precios/consultar` `{items}` | consulta sin escribir en el libro, con los puntos del gráfico | no |
| endpoint | `GET /api/precios/fuente` | metadatos de la base (fuente, sha256, IPC, parámetros) | no |
| endpoint | `POST /api/ejecucion/contrato/<id>/precios` y `/precios/aval` | devuelven el detalle del contrato con `revisiones_precio` (ahora con `semaforo_precio`, `motivos`, `factura` y `dian`) | no |
| endpoint | `POST /api/ejecucion/contrato/<id>/factura/leer` `{documento}` | `{fuente, factura{…, items}, confianza, avisos, dian, ia_disponible}`; no escribe en el libro | no |
| endpoint | `GET /api/ejecucion/contrato/<id>/factura-prueba[?sobrecosto=1]` | XML UBL de prueba (DIAN simulada) a nombre de la empresa y la entidad del contrato | no |
| función | `doc_extractor.extraer_factura(datos, mime, llm=None)` / `dian_mock.validar(factura, nit_emisor, nit_adquiriente)` / `dian_mock.emitir_factura_simulada(...)` | ver arriba | no |
| pantalla | `/precios` (Gobierno y Nación) | consulta con gráfico de control | — |
| pantalla | `/portal` y `/ejecucion` → pestaña Finanzas → «Precios de las facturas» | revisión y aval | — |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| `motor-cupos` (rama `daniel/motor-cupos`) | libro, contratos, documentos `FACTURA`, `registrar_pago`, `_nota` (filtro de datos personales), `_entidad_del_contrato`, carga de documentos (`_verificar_archivo`, `carpeta_documentos`), pestañas del contrato en `ejecucion.js` | commit `c893043` |
| App CumplimientoPRO | `llm_client.GenerativeModel` (IA de la app) | la de `c893043` |
| datos.gov.co | TVEC `rgxm-mmea` (sin el campo `solicitante`) | descarga 2026-12-13 |
| Banco Mundial | `FP.CPI.TOTL` Colombia | 2010–2025 (actualizado 2026-11-11) |

## Configuración
- La base de precios vive en `data/demo/precios_referencia_tvec.json` (1,3 MB).
- La lectura con IA usa las variables que ya tiene la app (`LLM_PROVIDER` y su clave). `FACTURAS_IA=0` la apaga: se leen solo los XML y el encabezado de los PDF (`cumplimientopro/.env.example`).
- Para regenerarla (≈1 min, con red): `python -m scripts.precios_referencia [--desde 2021]`.

## Cómo probarlo
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests/test_price_benchmark.py backend/tests/test_precios_contrato.py backend/tests/test_precios_web.py -q
```
Factura, DIAN y duplicados:
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests/test_doc_extractor.py backend/tests/test_precios_contrato.py backend/tests/test_precios_web.py -q
```
En la app, contrato → pestaña Finanzas → «Facturas: DIAN y precios»:
1. Descargue «Factura de prueba» o «Factura de prueba con sobrecosto».
2. Cárguela en Documentos como Factura.
3. Pulse «Leer la factura» y luego «Revisar la factura».

En la app: «Precios de referencia» → «Usar un ejemplo» → «Comparar precios». Sale una carpa 3x3 a $9 M bloqueada (mediana $3,18 M), un kit de aseo a $95 mil en alerta y un tanque de 1.000 l a $900 mil normal.

## Cambios por versión (más reciente arriba)
- 2026-12-13 — voz del video con ElevenLabs (`video/escenario/generar_voz.py`, clave solo en el entorno) y locuciones versionadas en `video/remotion/public/voz/`; el video final dura 85,5 s.
- 2026-12-13 — video de la demo (`video/`): instancia de demostración que recorre el ciclo completo con datos reales de SECOP II y una empresa ficticia (`servidor_video.py`, puerto 5090), capturas con Playwright, guion para ElevenLabs, prompt maestro (producción, clips con Computer Use / Browser Use, publicación) y proyecto de Remotion. No cambia código de la app ni interfaces.
- 2026-12-13 — lectura automática de la factura (`doc_extractor.py`), DIAN simulada (`dian_mock.py`), duplicados exactos y factura de prueba descargable.
  - **Cambia para `motor-cupos`:**
    - La carga de documentos acepta `.xml` (`application/xml`).
    - `PRECIOS_REVISADOS` trae `semaforo_precio`, `motivos`, `factura` y `dian`. `semaforo` ahora combina precio, DIAN y cuadre.
    - **Una factura sin XML ya no pasa sola: pide el aval del auditor.**
    - La revisión puede responder `HARD_BLOCK` por duplicado.
- 2026-12-13 — alerta de sobrecosto: `price_benchmark.py`, base TVEC + IPC, eventos `PRECIOS_REVISADOS`/`PRECIOS_AVALADOS`, bloqueo del pago, `/precios` y la sección en la pestaña Finanzas del contrato.
  - **Cambia para `motor-cupos`:** `registrar_pago` ahora puede responder `HARD_BLOCK` por precios. Se agregan permisos `revisar_precios` (las tres agrupaciones) y `avalar_precios` (Nación), y la pestaña «Precios de referencia» en los módulos de Gobierno y Nación.

## Coordinación pendiente
- Con `motor-cupos` (daniel):
  - La alerta de sobrecosto ya entró a `daniel/motor-cupos` (PR #22).
  - La lectura de factura y la DIAN simulada vuelven a tocar archivos de B2 (`cupos_libro.py`, `ejecucion_web.py`, `ejecucion.js`, `ejecucion.html`). Van por un PR nuevo para que los revise.
  - Falta decidir si el gasto reportado (`GASTO_REPORTADO`) debe exigir una factura revisada (hoy acepta cualquier soporte).
  - Falta decidir si todo pago debe citar una factura revisada. Hoy un pago sin factura pasa si no hay revisiones pendientes.
- Con B1 (datos): llevar la base a ClickHouse cuando exista; hoy es un JSON versionado.

## Pendientes
- [x] Leer los ítems de la factura (`doc_extractor.py`): XML sin IA; PDF o foto con IA.
- [x] DIAN simulada por CUFE (`dian_mock.py`) y duplicados exactos (CUFE; NIT + número).
- [ ] Cuasi-duplicados (similitud de número y valor) y *smurfing* en 72 h.
- [ ] Notas crédito y constancia de recibido (*three-way match*).
- [ ] Un XML real de un facturador no valida con la DIAN simulada (la clave técnica es simulada): para producción, consultar el CUFE en el servicio de la DIAN.
- [ ] Precios de obra civil (por m², APU), que la TVEC no cubre.
- [ ] Alerta 3W/4W: dos entidades comprando lo mismo en el mismo municipio.
- [ ] Esquema `schemas/price_benchmark_result.schema.json`.
