# Registro de fuentes de datos

Obligatorio para toda fuente que use el proyecto (ver AGENTS.md §6). Una fila por fuente.

## Datos reales (datos.gov.co, SODA API)

| Tabla destino (ClickHouse) | Dataset | Endpoint | Uso | Agregó | Última descarga |
|---|---|---|---|---|---|
| `ch_ungrd_needs` | Emergencias UNGRD V2 | https://www.datos.gov.co/resource/2343-nuqp.json | Libro inicial de necesidades | Guía | _pendiente_ |
| `ch_rues_entities` | RUES personas naturales/jurídicas | https://www.datos.gov.co/resource/c82u-588k.json | Existencia legal, matrícula, CIIU | Guía | _pendiente_ |
| `ch_divipola` | DIVIPOLA municipios | https://www.datos.gov.co/resource/pqwj-3fi4.json | Llave municipal + lat/lon. B2 la usa para ubicar los procesos de SECOP II | Guía · daniel | 2026-12-12 (`scripts/descargar_procesos_secop.py`, a `data/raw/`) |
| _(B2: `data/demo/secop_procesos_sismo.json`)_ | SECOP II Procesos de Contratación | https://www.datos.gov.co/resource/p6dx-8zbt.json | Proyectos del libro mayor: procesos publicados desde el 2026-08-10 que nombran el sismo, o calamidad/urgencia manifiesta en Chocó, Valle, Risaralda, Caldas y Quindío. Sin nombre del procedimiento, proveedor ni adjudicador (datos personales); sin contratos de servicios profesionales o de apoyo a la gestión | daniel | 2026-12-12: 1.908 descargados → 897 proyectos (`scripts/descargar_procesos_secop.py`). En la app, el botón «Actualizar desde SECOP II» de `/libro` vuelve a bajarlo (copia en `web/cumpi-data/`, fuera de git) |
| `ch_secop_vendors` | SECOP II Proveedores | https://www.datos.gov.co/resource/qmzu-gj57.json | Perfil y vínculos 1-hop | Guía | _pendiente_ |
| `ch_secop_contracts` | SECOP II Contratos | https://www.datos.gov.co/resource/jbjy-vk9h.json | Historial + clustering a VP | Guía | _pendiente_ |
| `ch_secop_sanctions` | SECOP II Multas y Sanciones | https://www.datos.gov.co/resource/it5q-hg94.json | Incumplimientos y multas | Guía | _pendiente_ |
| `ch_dane_indices` | IPC / ICCP (DANE) | _TBD: definir URL_ | Traer valores a valor presente | — | _pendiente_ |

## Otras fuentes reales

| Fuente | Acceso | Uso | Agregó |
|---|---|---|---|
| Google Earth Engine · `GOOGLE/DYNAMICWORLD/V1` | API GEE (credenciales en `.env`) | Avance de obras civiles | Guía |
| CumplimientoPRO (listas restrictivas) | App del equipo, adaptador `restrictive_lists.py` | ONU, OFAC, SIRI, Contraloría, PEP… | Equipo |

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
