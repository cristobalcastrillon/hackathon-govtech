# Registro de fuentes de datos

Obligatorio para toda fuente que use el proyecto (ver AGENTS.md §6). Una fila por fuente. Ver el detalle técnico completo de columnas, queries SoQL, gotchas y APIs en [`docs/catalogo_datos_y_apis.md`](../docs/catalogo_datos_y_apis.md).

## Datos reales (datos.gov.co, SODA API — verificados `HTTP 200 OK` el 2026-12-12)

| Tabla destino (ClickHouse) | Dataset | Endpoint | Uso | Agregó | Última descarga |
|---|---|---|---|---|---|
| `ch_secop_contracts` | SECOP II Contratos Electrónicos (87 cols) | https://www.datos.gov.co/resource/jbjy-vk9h.json | Historial estatal, clustering a VP, vínculos 1-hop (banco/rep. legal) y contratos del sismo | Daniel | _pendiente_ |
| `ch_secop_vendors` | SECOP II Proveedores (1,64M filas, 26 cols) | https://www.datos.gov.co/resource/qmzu-gj57.json | Perfil del proveedor y vínculos 1-hop (teléfono/correo/rep. legal) | Daniel | _pendiente_ |
| `ch_secop_sanctions` | SECOP II Multas y Sanciones (590 filas) | https://www.datos.gov.co/resource/it5q-hg94.json | Incumplimientos, multas y garantías ejecutadas | Daniel | _pendiente_ |
| `ch_secop_sanctions` | SECOP I Multas y Sanciones (1.718 filas) | https://www.datos.gov.co/resource/4n4q-k399.json | Histórico sancionatorio complementario | Daniel | _pendiente_ |
| `ch_secop_processes` | SECOP II Procesos (9,13M filas, 52 cols) | https://www.datos.gov.co/resource/p6dx-8zbt.json | Precio base vs. adjudicado y detección de oferente único (opcional) | Daniel | _pendiente_ |
| `ch_rues_entities` | RUES personas naturales/jurídicas (act. 2026-12-11) | https://www.datos.gov.co/resource/c82u-588k.json | Existencia legal real, matrícula, renovación y CIIU | Daniel | _pendiente_ |
| `ch_divipola` | DIVIPOLA municipios (5 cols) | https://www.datos.gov.co/resource/pqwj-3fi4.json | Llave municipal 5 dígitos + lat/lon (3W/4W y GEE) | Daniel | _pendiente_ |
| `ch_sismo26_afectaciones` | Afectaciones TIC/entidades Sismo 10 ago 2026 (170 filas) | https://www.datos.gov.co/resource/dzku-jf96.json | Afectaciones reales reportadas por entidades del sismo 2026 | Daniel | _pendiente_ |
| `ch_sismo26_encuesta` | Encuesta entidades Terremoto 2026 (409 filas) | https://www.datos.gov.co/resource/v3tn-7h59.json | Cobertura municipal y severidad reportada por entidades | Daniel | _pendiente_ |
| `ch_ungrd_hist` | Emergencias UNGRD V2 (6.506 filas, **corte 2025-12-31**) | https://www.datos.gov.co/resource/2343-nuqp.json | Referencia histórica de costos FNGRD (*sin registros del sismo 2026*) | Daniel | _pendiente_ |
| `ch_trm_banrep` | TRM histórica BanRep (act. 2026-12-11) | https://www.datos.gov.co/resource/32sa-8pi3.json | Conversión USD/COP (ej. crédito Banco Mundial / donantes) | Daniel | _pendiente_ |
| `ch_dane_indices` | IPC / ICCP (DANE / BanRep) | Vía Croma (BanRep) o CSV oficial en `data/demo/dane_ipc_iccp.csv` | Traer contratos históricos SECOP II a valor presente | Daniel | _pendiente_ |

## Datos oficiales calibrados (versionados en el repo)

| Archivo | Fuentes oficiales | Uso | Agregó | Fecha |
|---|---|---|---|---|
| `data/diagnostico_actual_sismo_2026.json` | PAE UNGRD (\$58,29B), Fondo Milagro (\$15,3B, 77%/23%, bandas P1–P4), *Transparencia Reconstruye* #4 (7 dic 2026: \$401.207M), privados (\$1B) | Diagnóstico inicial vivo y presupuesto actual para el motor de Priorización Fuzzy y cupos cero-colas | Daniel | 2026-12-12 |
| `data/diagnostico_rubros_actual.csv` | Igual que JSON anterior (vista tabular por rubro) | Ingesta directa a Python / ClickHouse | Daniel | 2026-12-12 |

## Otras fuentes reales y APIs externas

| Fuente | Acceso | Uso | Agregó |
|---|---|---|---|
| **Croma API / MCP** (`usecroma.com`, 65 fuentes Colombia) | `https://api.croma.run/mcp` (`Authorization: Bearer $CROMA_API_KEY`) | DIAN CUFE, Supersociedades (capital/accionistas), RUES, SIGEP II, DNP TerriData, BanRep IPC, IGAC avalúos, INVIMA, Procuraduría/Contraloría | Daniel |
| Google Earth Engine · `GOOGLE/DYNAMICWORLD/V1` | API GEE (credenciales en `.env`) + caché offline en `data/demo/` | Verificación satelital de avance físico (solo rubros de obra civil) | Guía |
| CumplimientoPRO (listas restrictivas) | App del equipo (`github.com/dacal1103/CumplimientoPro`), adaptador `restrictive_lists.py` | ONU, OFAC, SIRI, Contraloría, PEP… | Equipo |

## Datos simulados (marcar siempre `"simulado": true` si no se usa Croma API)

| Módulo | Qué simula | Por qué |
|---|---|---|
| `dian_mock.py` | Validación de CUFE DIAN | Fallback si no hay `CROMA_API_KEY` (la DIAN no expone API pública libre) |
| RUB (en `vendor_vetting.py`) | Beneficiarios finales | Fallback si no hay `CROMA_API_KEY` (Supersociedades/RUB no abiertos) |
| Capital RUES | Patrimonio del proveedor | Fallback si no hay `CROMA_API_KEY` (no viene en `c82u-588k`) |
