# Catálogo Maestro de Datos, APIs y Endpoints Verificados — **RECON-GUARD**

> **Fecha de verificación en vivo:** 12 de diciembre de 2026  
> **Alineación:** `AGENTS.md` (§5, §6 y §7) · `data/SOURCES.md` · Escenario Sismo 10 de agosto de 2026  
> **Principio rector:** *Datos reales primero; cero endpoints inventados; todo dato simulado se marca explícitamente con `"simulado": true`; cero PII en blockchain (Ley 1581 de 2012).*

---

## 1. APIs Oficiales de Colombia (`datos.gov.co` — SODA API, `HTTP 200 OK` Verificadas en Vivo)

Todas aceptan parámetros SoQL estándar (`$limit`, `$offset`, `$where`, `$select`, `$order`) y cabecera opcional `X-App-Token: <SOCRATA_APP_TOKEN>` (recomendada para ingesta masiva sin *throttling*).

### 1.1 SECOP II — Contratos Electrónicos (`jbjy-vk9h`)
* **Endpoint:** `https://www.datos.gov.co/resource/jbjy-vk9h.json`
* **Columnas totales verificadas:** 87
* **Tabla destino ClickHouse:** `ch_secop_contracts`
* **Uso en RECON-GUARD:**
  1. **Historial estatal del proveedor** (contratos ejecutados, pagos, adiciones `dias_adicionados`, estado).
  2. **Clustering / Similitud a Valor Presente (VP)** + **Gráfico de Control (Mediana/MAD)** para alertas de sobrecosto.
  3. **Detección real 1-hop de empresas vinculadas / colusión** usando representante legal (`identificaci_n_representante_legal`) y cuenta bancaria (`nombre_del_banco`, `n_mero_de_cuenta`) — *cero mock necesario para vínculos entre proveedores estatales*.
  4. **Aislamiento de contratos del sismo** (`fecha_de_firma >= '2026-08-10'` + 16 departamentos + texto `objeto_del_contrato`).
* **Columnas clave verificadas (nombres exactos en el JSON):**
  * Entidad y territorio: `nombre_entidad`, `nit_entidad`, `departamento`, `ciudad`, `orden`, `sector`, `codigo_entidad`
  * Contrato: `id_contrato`, `referencia_del_contrato`, `proceso_de_compra`, `estado_contrato`, `codigo_de_categoria_principal` (UNSPSC), `objeto_del_contrato`, `descripcion_del_proceso`, `tipo_de_contrato`, `modalidad_de_contratacion`, `justificacion_modalidad_de`, `fecha_de_firma`, `fecha_de_inicio_del_contrato`, `fecha_de_fin_del_contrato`, `duraci_n_del_contrato`, `dias_adicionados`, `direcci_n_de_ejecuci_n_del_contrato`, `urlproceso`
  * Proveedor y representante legal: `documento_proveedor` (NIT), `tipodocproveedor`, `proveedor_adjudicado`, `codigo_proveedor`, `es_grupo`, `es_pyme`, `nombre_representante_legal`, `identificaci_n_representante_legal`, `domicilio_representante_legal`
  * Cuenta bancaria y actores internos: `nombre_del_banco`, `tipo_de_cuenta`, `n_mero_de_cuenta`, `nombre_ordenador_del_gasto`, `n_mero_de_documento_ordenador_del_gasto`, `nombre_supervisor`, `n_mero_de_documento_supervisor`, `nombre_ordenador_de_pago`
  * Valores financieros: `valor_del_contrato`, `valor_de_pago_adelantado`, `valor_facturado`, `valor_pagado`, `valor_pendiente_de_pago`, `valor_pendiente_de_ejecucion`, `saldo_cdp`, `origen_de_los_recursos`
* **Queries listos para usar:**
  ```bash
  # Contratos del sismo (desde 10 ago 2026 en departamentos foco)
  curl -G "https://www.datos.gov.co/resource/jbjy-vk9h.json" \
    --data-urlencode "\$where=fecha_de_firma >= '2026-08-10T00:00:00' AND (departamento IN ('Valle del Cauca','Chocó','Risaralda','Caldas','Quindío'))" \
    --data-urlencode "\$limit=500"

  # Historial estatal por NIT (sin DV)
  curl -G "https://www.datos.gov.co/resource/jbjy-vk9h.json" \
    --data-urlencode "documento_proveedor=900123456" \
    --data-urlencode "\$limit=100"
  ```
* **Gotcha técnico verificado:** No ejecutes `$select=count(*)` sin `$where` en `jbjy-vk9h` (es multimillonario y da timeout). Filtra siempre por `fecha_de_firma`, `departamento` o `codigo_de_categoria_principal`.

---

### 1.2 SECOP II — Proveedores Registrados (`qmzu-gj57`)
* **Endpoint:** `https://www.datos.gov.co/resource/qmzu-gj57.json`
* **Registros verificados:** `1.642.605` · **Columnas:** 26
* **Tabla destino ClickHouse:** `ch_secop_vendors`
* **Uso en RECON-GUARD:** Perfil base del proveedor, antigüedad en SECOP (`fecha_creacion`), categoría principal, tamaño (`espyme`, `tama_o_entidad`), y **atributos 1-hop** (`telefono`, `correo`, `direccion`, `n_mero_doc_representante_legal`, `telefono_representante_legal`, `correo_representante_legal`).
* **Columnas verificadas:** `codigo`, `nombre`, `nit`, `es_entidad`, `es_grupo`, `esta_activa`, `fecha_creacion`, `codigo_categoria_principal`, `descripcion_categoria_principal`, `telefono`, `fax`, `correo`, `direccion`, `pais`, `departamento`, `municipio`, `sitio_web`, `tipo_empresa`, `nombre_representante_legal`, `tipo_doc_representante_legal`, `n_mero_doc_representante_legal`, `telefono_representante_legal`, `correo_representante_legal`, `espyme`, `ubicacion`, `tama_o_entidad`.
* **Query listo:**
  ```bash
  curl -G "https://www.datos.gov.co/resource/qmzu-gj57.json" \
    --data-urlencode "\$where=nit='900123456'" --data-urlencode "\$limit=10"
  ```

---

### 1.3 SECOP II — Multas y Sanciones (`it5q-hg94`) y SECOP I — Multas (`4n4q-k399`)
* **Endpoints:**
  * SECOP II: `https://www.datos.gov.co/resource/it5q-hg94.json` (**590 registros**, 18 columnas)
  * SECOP I: `https://www.datos.gov.co/resource/4n4q-k399.json` (**1.718 registros**, 14 columnas)
* **Tabla destino ClickHouse:** `ch_secop_sanctions`
* **Uso en RECON-GUARD:** Ingesta completa (caben en `< 2 segundos` completos!), complementa a **CumplimientoPRO** para detectar multas, incumplimientos y garantías ejecutadas.
* **Columnas SECOP II (`it5q-hg94`):** `id_proceso`, `referencia_proceso`, `id_contrato`, `codigo_entidad_creadora`, `nombre_entidad_creadora`, `as_codigo_proveedor_objeto`, `nombre_proveedor_objeto_de`, `valor`, `valor_pagado`, `fecha_evento`, `aplico_garantias`, `numero_de_acto`, `tipo_de_sancion`, `descripcion_otro_tipo_de`, `estado`, `tipo`, `numero_de_version`, `fecha_carga`.
* **Columnas SECOP I (`4n4q-k399`):** `nombre_entidad`, `nit_entidad`, `nivel`, `orden`, `municipio`, `numero_de_resolucion`, `documento_contratista`, `nombre_contratista`, `numero_de_contrato`, `valor_sancion`, `fecha_de_publicacion`, `fecha_de_firmeza`, `fecha_de_cargue`, `ruta_de_proceso`.
* **Descarga completa en 1 llamada:**
  ```bash
  curl "https://www.datos.gov.co/resource/it5q-hg94.json?\$limit=5000" -o data/raw/secop2_multas.json
  curl "https://www.datos.gov.co/resource/4n4q-k399.json?\$limit=5000" -o data/raw/secop1_multas.json
  ```

---

### 1.4 SECOP II — Procesos de Contratación (`p6dx-8zbt`)
* **Endpoint:** `https://www.datos.gov.co/resource/p6dx-8zbt.json`
* **Registros verificados:** `9.136.465` · **Columnas:** 52
* **Tabla destino ClickHouse:** `ch_secop_processes` *(opcional / complemento de precios base y competencia)*
* **Uso en RECON-GUARD:** Comparar `precio_base` vs. `valor_total_adjudicacion`, detectar oferente único (`proveedores_unicos_con = 1`) y modalidad directa (`modalidad_de_contratacion`, `justificaci_n_modalidad_de`).
* **Columnas clave:** `entidad`, `nit_entidad`, `departamento_entidad`, `ciudad_entidad`, `id_del_proceso`, `id_contrato`, `precio_base`, `valor_total_adjudicacion`, `modalidad_de_contratacion`, `justificaci_n_modalidad_de`, `proveedores_invitados`, `proveedores_unicos_con`, `nit_del_proveedor_adjudicado`, `codigo_principal_de_categoria`, `tipo_de_contrato`, `estado_resumen`.

---

### 1.5 RUES — Personas Naturales, Jurídicas y ESAL (`c82u-588k`)
* **Endpoint:** `https://www.datos.gov.co/resource/c82u-588k.json` *(actualizado `2026-12-11`)*
* **Columnas verificadas (22):** `codigo_camara`, `camara_comercio`, `matricula`, `inscripcion_proponente`, `razon_social`, `codigo_clase_identificacion`, `clase_identificacion`, `numero_identificacion`, `cod_ciiu_act_econ_pri`, `fecha_matricula`, `ultimo_ano_renovado`, `fecha_vigencia`, `fecha_cancelacion`, `codigo_tipo_sociedad`, `tipo_sociedad`, `codigo_organizacion_juridica`, `organizacion_juridica`, `codigo_categoria_matricula`, `categoria_matricula`, `codigo_estado_matricula`, `estado_matricula`, `fecha_actualizacion`.
* **Tabla destino ClickHouse:** `ch_rues_entities`
* **Uso en RECON-GUARD:** Existencia legal real (`estado_matricula`), antigüedad (`fecha_matricula`), renovación mercantil (`ultimo_ano_renovado`) y objeto social (`cod_ciiu_act_econ_pri`).
* **Query listo:**
  ```bash
  curl -G "https://www.datos.gov.co/resource/c82u-588k.json" \
    --data-urlencode "numero_identificacion=900123456" --data-urlencode "\$limit=5"
  ```
* **Gotcha técnico:** Dataset muy grande — no hagas `count(*)` sin filtro; filtra por `numero_identificacion` o descarga por cámara de comercio (`camara_comercio` de Valle, Chocó, Risaralda, Caldas, Quindío).

---

### 1.6 DIVIPOLA — Municipios con Coordenadas (`pqwj-3fi4`)
* **Endpoint:** `https://www.datos.gov.co/resource/pqwj-3fi4.json`
* **Columnas verificadas (5):** `iddepto`, `idmupio` (código 5 dígitos), `nommpio`, `mpiolatitud`, `mpiolongitud`.
* **Tabla destino ClickHouse:** `ch_divipola`
* **Uso en RECON-GUARD:** Llave canónica de municipio (string de 5 dígitos según `AGENTS.md §7`), mapa 3W/4W multiactor y coordenadas base para polígonos de Google Earth Engine.
* **Descarga completa (1.122 municipios):**
  ```bash
  curl "https://www.datos.gov.co/resource/pqwj-3fi4.json?\$limit=2000" -o data/raw/divipola_municipios.json
  ```

---

### 1.7 Datos Reales del Sismo 10 de agosto 2026 (`dzku-jf96` y `v3tn-7h59`) + Histórico UNGRD (`2343-nuqp`)
* **Afectaciones y Recuperación Sismo 10 de agosto 2026 (MinTIC):**
  * `dzku-jf96`: `https://www.datos.gov.co/resource/dzku-jf96.json` (**170 registros**, 58 columnas, act. `2026-11-23`)
  * `v3tn-7h59`: `https://www.datos.gov.co/resource/v3tn-7h59.json` (**409 registros**, 37 columnas, act. `2026-09-08`)
  * Columnas clave: `seleccione_el_departamento`, `seleccione_el_municipio_del`, `seleccione_tipo_de_entidad`, `razon_social_nombre_de_la`, `cu_l_es_el_nivel_general`, `en_qu_reas_requiere_apoyo`, `la_emergencia_afect_la`.
* **Emergencias UNGRD V2 (`2343-nuqp`):**
  * `https://www.datos.gov.co/resource/2343-nuqp.json` (**6.506 registros**, 61 columnas).
  * **⚠️ Nota crítica verificada en vivo:** solo contiene eventos hasta **`2025-12-31`** (`0` filas del sismo de agosto de 2026). Útil como **referencia histórica de costos unitarios de asistencia humanitaria FNGRD** (`valor_asistencia_humanitaria`, `valor_agua_y_saneamiento`, `valor_obras_de_emergencia`, `valor_subsidios_de_arriendo`), mientras el diagnóstico 2026 vive en `data/diagnostico_actual_sismo_2026.json`.

---

### 1.8 TRM Histórica BanRep (`32sa-8pi3`) e Índices IPC/ICCP (Valor Presente)
* **TRM Oficial (act. `2026-12-11`):** `https://www.datos.gov.co/resource/32sa-8pi3.json` (y `mcec-87by` histórico).
* **IPC / ICCP para Valor Presente:** En `datos.gov.co` no hay un SODA nacional vigente de IPC 2018–2026 (solo series históricas de Cali hasta 2016).
  * **Camino real #1 (si hay API Key de Croma):** fuente **Banco de la República** en `usecroma.com` (series oficiales de inflación e IPC).
  * **Camino real #2 (offline / sin Croma):** tabla semilla `ch_dane_indices` (CSV pequeño en `data/demo/dane_ipc_iccp.csv` con series anuales/mensuales oficiales DANE 2018–2026).

---

### 1.9 Datasets útiles que devolvieron `403 Forbidden` sin token (no usar en ingesta anónima)
* `t4a6-bsnm` / `79hx-ewiv` (*Evaluación satelital de daños Cali Sismo 2026*, act. 2026-11-25)
* `m4ak-b836` (*Índice de Desempeño Fiscal municipal*, act. 2026-11-27)
* `mwd7-iuxc` (*NBI por municipio*, DANE)
* *(Si se requieren, descargar manualmente como CSV desde el navegador en `datos.gov.co` o consultar vía Croma `DNP TerriData` / `DANE`).*

---

## 2. API / MCP de Croma (`usecroma.com` — 65 Fuentes Oficiales de Colombia)

Croma (anfitrión de la hackatón) expone sus 65 fuentes oficiales de Colombia vía API / MCP:
* **Servidor MCP / Core API:** `https://api.croma.run/mcp`
* **Autenticación:** `Authorization: Bearer $CROMA_API_KEY` (declarar `CROMA_API_KEY` en `.env.example`, nunca commitear el valor).
* **Fuentes de Croma de máximo impacto para RECON-GUARD (reemplazan mocks si el equipo activa API Key):**

| Fuente en Croma | Llave de consulta | Qué reemplaza o potencia en RECON-GUARD |
| :--- | :--- | :--- |
| **DIAN (Facturas electrónicas)** | `CUFE` | Reemplaza `dian_mock.py` por verificación fiscal real de CUFE. |
| **Supersociedades + Baranda Virtual** | `NIT` | **Estados financieros anuales (capital/patrimonio real)** + **accionistas y administradores (beneficiarios finales reales)** — reemplaza los mocks de capital y RUB. |
| **RUES** | `NIT` o nombre | Matrícula, CIIU y representantes legales en vivo. |
| **Procuraduría + Contraloría + Policía + Contaduría + Rama Judicial + OFAC** | `NIT` o `cédula` | Complementa a **CumplimientoPRO** en listas vinculantes y deudores morosos del Estado. |
| **SIGEP II** | Nombre / entidad | Detección de **conflictos de interés** entre ordenadores del gasto y representantes de proveedores. |
| **DNP TerriData (1.750 indicadores) + DANE** | `cod_mpio` (DIVIPOLA) | Pobreza, salud, educación y **finanzas públicas municipales** reales para la **Priorización Fuzzy**. |
| **Banco de la República** | Serie (`inflación`, `TRM`) | **IPC / Inflación oficial** para traer contratos SECOP II a Valor Presente. |
| **IGAC (Catastro + 31M Transacciones)** | Municipio / predio / coords | **Mediana real de precios de vivienda por municipio** + coordenadas para **Dynamic World**. |
| **INVIMA** | Producto / registro sanitario | Validación sanitaria en compras del rubro **Salud / Alimentos** (alerta por registro vencido). |
| **SECOP** | Entidad / proveedor / contrato | Consulta unificada directa sin paginación Socrata. |

---

## 3. Datos Calibrados Locales del Diagnóstico Sismo 2026 (Ya Versionados en el Repo)

Como `fondomilagro.co` está hoy en pantalla *"Muy pronto"* y `portal.gestiondelriesgo.gov.co/pae/` está en `502 Bad Gateway`, ya compilamos las **cifras oficiales verificadas** (PAE UNGRD \$58,29B, Decreto 1379 Fondo Milagro ~\$15,3B 77%/23% bandas `P1–P4`, 4.º Informe *Transparencia Reconstruye* al 7 dic 2026 con 1.871 contratos = \$401.207M y 84 % directos, +\$1B privados) en:

* **`data/diagnostico_actual_sismo_2026.json`** — Estructura completa (actores aportantes `GENERAL`/`DIRIGIDO`, 6 rubros con necesidad PAE, obligado actual, brecha pendiente, variables Fuzzy, sub-gastos y 10 nodos territoriales DIVIPOLA).
* **`data/diagnostico_rubros_actual.csv`** — Tabla plana lista para `pandas.read_csv()` o `clickhouse-client --query="INSERT INTO ... FORMAT CSVWithNames"`.

> **Nota de unidad monetaria (`AGENTS.md §7`):** estos dos archivos semilla expresan montos en `cop_m` (millones de pesos COP) para legibilidad; al cargarlos a PostgreSQL/ClickHouse se multiplican por `1_000_000` para almacenar **pesos COP enteros (`BIGINT`)**, cumpliendo estrictamente `AGENTS.md §7`.

---

## 4. Integraciones Propias y Externas

| Módulo / Servicio | Acceso / Endpoint | Contrato / Regla | Variable en `.env.example` |
| :--- | :--- | :--- | :--- |
| **CumplimientoPRO** (listas restrictivas) | Repo `github.com/dacal1103/CumplimientoPro` vía `backend/services/restrictive_lists.py` | Debe cumplir `schemas/restrictive_lists_result.schema.json` (separa `vinculante_hit` vs `no_vinculante_hits`). | `CUMPLIMIENTO_PRO_URL` (si va como servicio) |
| **Google Earth Engine — Dynamic World** | Colección `GOOGLE/DYNAMICWORLD/V1` (Sentinel-2, 10 m) | Solo para rubros con `es_obra_civil = true`. Guardar caché offline de 2 polígonos reales en `data/demo/gee_cache/` para la demo sin internet. | `GEE_SERVICE_ACCOUNT`, `GEE_PRIVATE_KEY_PATH` |
| **Extractor IA de Documentos** | API LLM multimodal (Gemini / OpenAI) + parser XML UBL 2.1 nativo | Extrae NIT, CIIU, CUFE, ítems, unidad, cantidad y total de RUT/Facturas sin digitar. | `LLM_API_KEY`, `LLM_MODEL` |
| **Libro Mayor Inmutable (Blockchain PoS)** | **Anvil local** (`http://anvil:8545`) para demo offline / **Polygon Amoy PoS** (`RPC_URL`) opcional | Contrato `contracts/EmergencyAuditLedger.sol`. **Solo hashes (`bytes32`) y montos en `amountCents` ($\times 100$)** — prohibido PII (Ley 1581). | `BLOCKCHAIN_RPC_URL`, `LEDGER_CONTRACT_ADDRESS`, `COORDINATOR_PRIVATE_KEY` |

---

## 5. Servicios Simulados Obligatorios (Si no se usa Croma API)

Según `AGENTS.md §6`, toda respuesta simulada **debe incluir `"simulado": true`** y vivir en su módulo `*_mock.py`:

1. **`backend/services/dian_mock.py`:** Valida formato de CUFE (SHA-384 de 96 hex), coherencia NIT emisor/adquiriente, total y estado fiscal (`VALIDADA_DIAN`, `ANULADA`, `NO_ENCONTRADA`), con tabla de fixtures en `data/demo/dian_cufes.json`.
2. **`backend/services/rub_mock.py` (o dentro de `vendor_vetting.py`):** Devuelve lista de beneficiarios finales por NIT (incluyendo casos de demo donde un sancionado se oculta tras una empresa nueva o 2 empresas comparten beneficiario final).
3. **Capital / Patrimonio RUES (`rues_capital_mock.py`):** Complementa los datos reales de `c82u-588k` con patrimonio/activos declarados para validar capacidad financiera en obras civiles costosas.

---

## 6. Resumen de Endpoints Internos de nuestra API (`FastAPI`, puerto `8000`)

| Método y Ruta | Módulo dueño | Función principal | Fuentes que consume |
| :--- | :---: | :--- | :--- |
| `POST /api/actors/contributions` | B2 | Registra aporte `GENERAL` o `DIRIGIDO` y dispara recálculo cero-colas | PostgreSQL + Outbox $\to$ CH + PoS |
| `GET /api/needs` · `POST /api/needs` · `PATCH /api/needs/{id}/verify` | B2 | Lista viva de necesidades, verificación doble y score Fuzzy (`P1–P4`) | `diagnostico_actual_sismo_2026.json` + PG |
| `POST /api/caps/recalculate` | B2 | Aplica % Fuzzy automático o override manual (con `FROZEN_DEFICIT`) | PostgreSQL + ClickHouse + PoS |
| `POST /api/docs/extract` | B4 | Extrae RUT / Factura PDF o XML UBL 2.1 con IA | `doc_extractor.py` |
| `POST /api/vendors/validate` | B3 | Valida listas restrictivas + RUES + RUB + SECOP II $\to$ riesgo y tope | CumplimientoPRO + `c82u-588k` + `qmzu-gj57` + `it5q-hg94` + Croma/mocks |
| `POST /api/allocations` | B4 | Compuerta pre-asignación: cupo rubro + tope proveedor + 3W/4W + VP/SPC/Fuzzy | PostgreSQL + `ch_secop_contracts` + PoS |
| `POST /api/allocations/{id}/deliveries` | B4/B5 | Constancia de recibido (`asignador != receptor`, SHA-256) + Dynamic World si obra civil | PostgreSQL + GEE/caché + PoS |
| `POST /api/allocations/{id}/invoices` | B4 | Factura parcial/total, CUFE DIAN, duplicados, *smurfing* 72 h, giro y liberación de remanente | PostgreSQL + ClickHouse + DIAN/Croma + PoS |
| `GET /api/dashboard/reconciliation` | B6 | Cuadre instantáneo por rubro, mapa 3W/4W y check `PG === CH === PoS` | ClickHouse + PostgreSQL + Anvil/PoS |
