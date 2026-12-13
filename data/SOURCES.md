# Registro de fuentes de datos

Obligatorio para toda fuente que use el proyecto (ver AGENTS.md §6). Una fila por fuente.

## Datos reales (datos.gov.co, SODA API)

| Tabla destino (ClickHouse) | Dataset | Endpoint | Uso | Agregó | Última descarga |
|---|---|---|---|---|---|
| `ch_ungrd_needs` | Emergencias UNGRD V2 | https://www.datos.gov.co/resource/2343-nuqp.json | Libro inicial de necesidades | Guía | _pendiente_ |
| `ch_rues_entities` | RUES personas naturales/jurídicas | https://www.datos.gov.co/resource/c82u-588k.json | Existencia legal, matrícula, CIIU. B2 (macheo) la consulta en vivo por NIT: hasta 4 CIIU, estado y renovación de la matrícula, inscripción como proponente; sin columnas del representante y sin filas de personas naturales | Guía · daniel | 2026-12-13 (en vivo por NIT; `scripts/aprender_afinidad_ciiu_unspsc.py`) |
| `ch_divipola` | DIVIPOLA municipios | https://www.datos.gov.co/resource/pqwj-3fi4.json | Llave municipal + lat/lon. B2 la usa para ubicar los procesos de SECOP II | Guía · daniel | 2026-12-12 (`scripts/descargar_procesos_secop.py`, a `data/raw/`) |
| _(B2: `data/demo/secop_procesos_sismo.json`)_ | SECOP II Procesos de Contratación | https://www.datos.gov.co/resource/p6dx-8zbt.json | Proyectos del libro mayor: procesos publicados desde el 2026-08-10 que nombran el sismo, o calamidad/urgencia manifiesta en Chocó, Valle, Risaralda, Caldas y Quindío. Sin nombre del procedimiento, proveedor ni adjudicador (datos personales); sin contratos de servicios profesionales o de apoyo a la gestión | daniel | 2026-12-12: 1.908 descargados → 897 proyectos (`scripts/descargar_procesos_secop.py`). En la app, el botón «Actualizar desde SECOP II» de `/libro` vuelve a bajarlo (copia en `web/cumpi-data/`, fuera de git) |
| _(B2: `data/demo/afinidad_ciiu_unspsc.json`)_ | SECOP II Contratos × RUES (agregado) | `jbjy-vk9h` + `c82u-588k` + `qmzu-gj57` | Afinidad CIIU → familia UNSPSC del macheo: para cada CIIU, contratos y empresas por familia (solo pares con 2+ empresas, sin NIT) | daniel | 2026-12-13 (`scripts/aprender_afinidad_ciiu_unspsc.py`, desde 2024-01-01: 38.786 contratos con CIIU, 325 CIIU) |
| `ch_secop_vendors` | SECOP II Proveedores | https://www.datos.gov.co/resource/qmzu-gj57.json | Perfil y vínculos 1-hop. B2 (macheo): categoría UNSPSC principal del proveedor y nombres en español de las familias UNSPSC (sin contactos) | Guía · daniel | 2026-12-13 (en vivo por NIT) |
| `ch_secop_contracts` | SECOP II Contratos | https://www.datos.gov.co/resource/jbjy-vk9h.json | Historial + clustering a VP. B2 (macheo): contratos de un NIT (UNSPSC, valor, lugar) y, agregados, qué familias UNSPSC contratan las empresas de cada CIIU | Guía · daniel | 2026-12-13 (en vivo por NIT; 54.226 contratos 2024–2026 de los 5 departamentos para la afinidad) |
| `ch_secop_sanctions` | SECOP II Multas y Sanciones | https://www.datos.gov.co/resource/it5q-hg94.json | Incumplimientos y multas. B2 (macheo): multas y cláusulas penales del NIT como alerta (590 registros; no trae caducidades) | Guía · daniel | 2026-12-13 (en vivo por NIT) |
| _(B4: `data/demo/precios_referencia_tvec.json`)_ | Tienda Virtual del Estado Colombiano · órdenes de compra | https://www.datos.gov.co/resource/rgxm-mmea.json | Precio unitario de referencia para la alerta de sobrecosto: ítems (descripción, unidad, cantidad, valor) de órdenes que nombran bienes de emergencia. No se pide el campo `solicitante` (nombre de persona) ni se guarda el proveedor | cristobal | 2026-12-13: 4.452 órdenes 2021–2026 → 6.400 ítems (`scripts/precios_referencia.py`) |
| `ch_dane_indices` | IPC / ICCP (DANE) | _TBD: definir URL_ | Traer valores a valor presente | — | _pendiente_ |

## Otras fuentes reales

| Fuente | Acceso | Uso | Agregó |
|---|---|---|---|
| Google Earth Engine · `GOOGLE/DYNAMICWORLD/V1` | API GEE (credenciales en `.env`) | Avance de obras civiles | Guía |
| CumplimientoPRO (listas restrictivas) | App del equipo, adaptador `restrictive_lists.py` | ONU, OFAC, SIRI, Contraloría, PEP… | Equipo |
| geoBoundaries · Colombia ADM1 (gbOpen, límites departamentales del IGAC, 2024, CC BY 4.0) | https://www.geoboundaries.org/api/current/gbOpen/COL/ADM1/ (geojson sha256 `d4d1dc21…f9a345f0`) | Mapa plano de la página de inicio: `scripts/mapa_colombia.py` lo proyecta y simplifica en `cumplimientopro/web/static/mapa/colombia-departamentos.json` (33 departamentos, 70 KB; el crudo no va a git). Se cita en el pie del mapa | juan (2026-12-13) |
| Banco Mundial · `FP.CPI.TOTL` (IPC anual de Colombia, 2010 = 100) | https://api.worldbank.org/v2/country/COL/indicator/FP.CPI.TOTL | Llevar precios de la TVEC a valor presente (B4), mientras no haya URL del DANE para `ch_dane_indices`. Va dentro de `data/demo/precios_referencia_tvec.json` | cristobal |

## Datos base del escenario (curados por el equipo)

| Archivo | Qué contiene | Fuentes que cita | Uso | Agregó |
|---|---|---|---|---|
| `data/diagnostico_actual_sismo_2026.json` (+ `diagnostico_rubros_actual.csv`) | Presupuesto (Fondo Milagro, PGN, Fonvivienda, privados/ONG), 6 rubros con necesidad PAE, obligado y cupo de política, variables difusas | PAE Nacional UNGRD, Decreto Legislativo 1379/2026, 4.º Informe Transparencia Reconstruye, compromisos privados estimados | Estado inicial del motor de cupos (B2) | daniel (`e40e748`) |

Las cifras totales vienen de las fuentes citadas. El desglose de los rubros menores y las variables urgencia, severidad y vulnerabilidad están calibrados como **semilla editable**, no medidos; la pantalla `/cupos` lo advierte.

## Datos simulados (marcar siempre `"simulado": true`)

| Módulo | Qué simula | Por qué |
|---|---|---|
| `dian_mock.py` | Validación de CUFE DIAN | No hay API pública |
| RUB (en `vendor_vetting.py`) | Beneficiarios finales | Registro no público |
| Capital RUES | Patrimonio del proveedor | No está en el dataset abierto |
| `data/demo/cupos_escenario_demo.json` | Reservas, una necesidad tardía y un aporte de cooperación sobre los datos base (cada evento queda con `simulado: true`) | Mostrar en la demo cómo cambian los cupos cuando un rubro avanza |
