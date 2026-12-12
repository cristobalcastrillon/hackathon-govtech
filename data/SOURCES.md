# Registro de fuentes de datos

Obligatorio para toda fuente que use el proyecto (ver AGENTS.md §6). Una fila por fuente.

## Datos reales (datos.gov.co, SODA API)

| Tabla destino (ClickHouse) | Dataset | Endpoint | Uso | Agregó | Última descarga |
|---|---|---|---|---|---|
| `ch_ungrd_needs` | Emergencias UNGRD V2 | https://www.datos.gov.co/resource/2343-nuqp.json | Libro inicial de necesidades | Guía | _pendiente_ |
| `ch_rues_entities` | RUES personas naturales/jurídicas | https://www.datos.gov.co/resource/c82u-588k.json | Existencia legal, matrícula, CIIU | Guía | _pendiente_ |
| `ch_divipola` | DIVIPOLA municipios | https://www.datos.gov.co/resource/pqwj-3fi4.json | Llave municipal + lat/lon | Guía | _pendiente_ |
| `ch_secop_vendors` | SECOP II Proveedores | https://www.datos.gov.co/resource/qmzu-gj57.json | Perfil y vínculos 1-hop | Guía | _pendiente_ |
| `ch_secop_contracts` | SECOP II Contratos | https://www.datos.gov.co/resource/jbjy-vk9h.json | Historial + clustering a VP | Guía | _pendiente_ |
| `ch_secop_sanctions` | SECOP II Multas y Sanciones | https://www.datos.gov.co/resource/it5q-hg94.json | Incumplimientos y multas | Guía | _pendiente_ |
| `ch_dane_indices` | IPC / ICCP (DANE) | _TBD: definir URL_ | Traer valores a valor presente | — | _pendiente_ |

## Otras fuentes reales

| Fuente | Acceso | Uso | Agregó |
|---|---|---|---|
| Google Earth Engine · `GOOGLE/DYNAMICWORLD/V1` | API GEE (credenciales en `.env`) | Avance de obras civiles | Guía |
| CumplimientoPRO (listas restrictivas) | App del equipo por HTTP (`RESTRICTIVE_LISTS_MODE=cumplimientopro`), adaptador `backend/services/restrictive_lists.py` | Vinculantes: ONU, SIRI (Procuraduría), Contraloría. Informativas: OFAC, PEP, DIAN ficticios, Banco Mundial, BID, UE | Equipo |

## Datos simulados (marcar siempre `"simulado": true`)

| Módulo | Qué simula | Por qué |
|---|---|---|
| `dian_mock.py` | Validación de CUFE DIAN | No hay API pública |
| RUB (en `vendor_vetting.py`) | Beneficiarios finales | Registro no público |
| Capital RUES | Patrimonio del proveedor | No está en el dataset abierto |
| `data/demo/restrictive_lists.json` (modo `demo` de `restrictive_lists.py`) | Respuestas de CumplimientoPRO para documentos ficticios `999000001`–`999000005` y un caso por defecto | La demo debe correr sin internet; los portales con captcha tardan minutos |
