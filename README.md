# RECON-GUARD · Control previo del gasto en emergencias

Prototipo para el reto **«Gasto de la emergencia»** de la Hackathon GovTech (PNUD). El escenario es el **sismo del 10 de agosto de 2026**, con daños en Chocó, Valle del Cauca, Risaralda y Caldas.

La plataforma reúne en un solo lugar la plata de la emergencia (Fondo Milagro, presupuesto nacional, Fonvivienda, privados y ONG), lo que se necesita y lo que se contrata. Antes de reservar, adjudicar o pagar, aplica **controles previos**: no espera a la auditoría de después. Cada decisión queda en un **libro mayor inmutable** encadenado con SHA-256, que cualquiera puede verificar.

> **Estado:** prototipo funcional, construido como un módulo de la app web CumplimientoPRO (Flask). Usa datos reales de SECOP II, RUES y la Tienda Virtual del Estado. Lo que no tiene fuente pública (validación DIAN del CUFE, beneficiarios finales) está **simulado y marcado** como tal. Ver [Qué falta](#qué-falta).

---

## El recorrido completo

```mermaid
flowchart LR
    A[Aportes y necesidades] --> B[Topes por rubro<br/>prioridad difusa]
    B --> C[Procesos de<br/>SECOP II]
    C --> D[Debida diligencia<br/>y macheo del proveedor]
    D --> E[Postulación<br/>y aval del auditor]
    E --> F[Adjudicación<br/>reserva el cupo]
    F --> G[Avance auditado,<br/>estado y gasto]
    G --> H[Factura: lectura,<br/>DIAN y precio]
    H --> I[Constancia<br/>de recibido]
    I --> J[Pago: cruce<br/>de tres vías]
    J --> K[Cierre y liberación<br/>del cupo]
    L[(Libro mayor<br/>SHA-256)]
    A & B & D & F & G & H & I & J & K -.-> L
```

1. **La Nación** registra los aportes y aprueba los topes por rubro. **Los gobiernos territoriales** reportan necesidades.
2. Un **motor de prioridad difusa** reparte la plata entre los seis rubros (vivienda y albergues, educación, salud, agua y saneamiento, vías y energía, reactivación productiva) según la brecha, la urgencia, la severidad y la vulnerabilidad.
3. Los **procesos de contratación reales** del sismo llegan de SECOP II y se clasifican por rubro.
4. **Las empresas** se registran, pasan la debida diligencia (listas restrictivas, RUES, SECOP) y ven los procesos que les encajan, con un puntaje explicable.
5. La entidad **adjudica** solo a una empresa habilitada y con capacidad. El cupo del rubro se reserva en ese momento.
6. Durante la ejecución, la empresa reporta avance, estado y gasto. La entidad audita.
7. Cada **factura** se lee sola y se valida:
   - contra la DIAN (simulada);
   - contra los precios que el Estado ya pagó por lo mismo;
   - contra facturas duplicadas o parecidas;
   - contra el valor del contrato y el avance.
8. Una entidad distinta de quien adjudicó firma la **constancia de recibido**, con acta o fotos y ubicación.
9. **Solo se paga lo menor entre lo aprobado y lo recibido**, contra una factura validada. Al cerrar, lo que sobra vuelve al cupo del rubro.

---

## Qué hace, por módulo

La entrada (`/`) pregunta «¿Cómo desea entrar?» y lleva a uno de tres módulos. Cada usuario pertenece a un grupo, y el servidor hace cumplir lo que cada grupo puede hacer.

### Nación (UNGRD, Fondo Milagro, ministerios) · `/nacion`
- **Topes por rubro** (`/cupos`):
  - aportes y retiros;
  - necesidades verificadas;
  - recálculo con aprobación;
  - ajuste manual con motivo.

  Estados de rubro: `ACTIVE`, `BLOCKED_CAP`, `FROZEN_DEFICIT` y `COMPLETED`.
- **Tablero del Estado** (`/estado`):
  - alertas, plata comprometida y pagada;
  - prioridades por completitud, con la explicación del motor difuso;
  - proyectos, proveedores y facturas por pagar.
- **Proveedores postulados** (`/macheo`): debida diligencia, puntaje y aval de postulaciones en alerta.
- **Contratos y PMO** (`/ejecucion`): adjudicar, auditar avances, pagar y cerrar, en todos los procesos. Incluye los paneles de **conciliación** e **integridad del libro**.
- **Auditor**: avala o rechaza lo que queda en alerta (postulaciones, facturas, posibles fraccionamientos).

### Gobierno territorial (alcaldías y gobernaciones) · `/gobierno`
- Reporta **necesidades** y propone el rubro de sus proyectos.
- **Procesos y actividad** (`/libro`): procesos de SECOP II, eventos del libro y botón «Actualizar desde SECOP II».
- **Contratos y PMO**: lo mismo que la Nación, solo en sus procesos territoriales.
- **Precios de referencia** (`/precios`): antes de comprar, compara un precio con lo que pagó el Estado.

### Proveedores (empresas) · `/proveedores`
- **Mi postulación** (`/postulacion`): registro y debida diligencia automática.
  - Listas: ONU, OFAC, Procuraduría, Contraloría, Policía, PEP y otras.
  - Además, RUES, SECOP y capacidad financiera.
- **Proyectos con Match** (`/macheo`): procesos abiertos que le encajan, con un puntaje 0–100 explicado.
  - Pesos: actividad 40 %, experiencia 25 %, objeto social 20 %, cercanía 15 %.
  - Solo puede postularse a lo que su capacidad cubre.
- **Mis contratos** (`/portal`): subir documentos y facturas, reportar avance, estado y gasto, y pedir el cierre.

### Cada contrato, en pestañas
Resumen · Cronograma (Gantt) · Estado · Finanzas · Recibido · Facturas · Documentos · Historial.

La PMO muestra:
- valor ganado, pagado y por ejecutar;
- % físico y financiero;
- índice de cumplimiento del cronograma (SPI);
- semáforo `AL_DIA` / `EN_RIESGO` / `ATRASADO`;
- curva S y alertas en texto.

---

## Controles previos

Cada control tiene una regla y una consecuencia. `HARD_BLOCK` detiene la operación. `SOFT_ALERT_AUDIT` la deja esperando el aval motivado de un auditor de la Nación. El semáforo es el canónico del equipo: `PASS` < 40, `SOFT_ALERT_AUDIT` 40–69 y `HARD_BLOCK` ≥ 70 o regla dura.

| Momento | Control | Qué evita | Resultado |
|---|---|---|---|
| Reserva | Cupo del rubro y precio base del proceso | Comprometer más de lo que hay | `HARD_BLOCK` |
| Proveedor | Listas vinculantes (ONU, SIRI, Contraloría), matrícula RUES no activa | Contratar con sancionados o empresas inexistentes | `HARD_BLOCK` |
| Proveedor | Listas no vinculantes, multas SECOP, empresa creada después del sismo | Riesgo sin revisar | `SOFT_ALERT_AUDIT` |
| Postulación y adjudicación | Capacidad financiera y **capacidad residual** (Decreto 1082 de 2015) | Que una empresa entre a más de lo que puede atender | `HARD_BLOCK` |
| Adjudicación | **Proceso publicado dos veces** en SECOP II | Contratar dos veces lo mismo | `HARD_BLOCK` |
| Adjudicación | **Fraccionamiento**: contratos de la misma entidad, empresa y objeto en 30 días que juntos pasan la mínima o la menor cuantía | Partir una compra para saltarse la modalidad | `HARD_BLOCK` hasta el aval de la Nación |
| Documentos | El mismo archivo (SHA-256) en dos contratos | Reusar soportes | `HARD_BLOCK` |
| Avance | Quien reporta no audita su propio avance | Autoaprobación | `FORBIDDEN` |
| Factura | **DIAN simulada**: CUFE recalculado, emisor, comprador y total | Facturas alteradas o de otro emisor | `HARD_BLOCK` (sin XML: alerta) |
| Factura | **Sobrecosto**: precio unitario frente a compras de la Tienda Virtual del Estado, a valor presente, con gráfico de control | Pagar por encima del mercado | `SOFT_ALERT_AUDIT` / `HARD_BLOCK` |
| Factura | **Duplicada** (mismo CUFE, o mismo número de la misma empresa) | Cobrar dos veces | `HARD_BLOCK` |
| Factura | **Parecida** (otro prefijo, valor a ±3 %, mismos ítems en otro contrato…) | Duplicados disfrazados | `SOFT_ALERT_AUDIT` |
| Factura | Emisor contra RUES (por Croma) | Facturas de empresas canceladas | `HARD_BLOCK` / alerta |
| Factura | Facturado sobre el valor del contrato; cobro por delante del avance | Cobrar lo que no se ha hecho | `HARD_BLOCK` / `SOFT_ALERT_AUDIT` |
| Recibido | Quien adjudicó no firma el recibido; un soporte por constancia; ubicación obligatoria | Recibidos de papel | `HARD_BLOCK` |
| Pago | Tope = mín(avance aprobado, recibido) − pagado; contra factura validada y sin alertas pendientes | Pagar sin obra, sin recibido o sin factura limpia | `HARD_BLOCK` |
| Siempre | **Conciliación** por rubro, contrato y factura | Diferencias que nadie ve | Alerta en el panel |

Cada intento bloqueado queda registrado en el libro (`BLOQUEO_REGISTRADO`), sin correos.

---

## El libro mayor

- **Un solo libro para todo el flujo**: cupos, proyectos, proveedores, contratos, documentos, facturas, recibidos y pagos. El estado se reconstruye reproduciendo los eventos. Cada evento guarda el hash del anterior, así que una alteración rompe la verificación (`/libro`).
- Cada evento lleva su tipo canónico (`tipo_ledger`): `NEED_UPDATE`, `CAP_CHANGE`, `VENDOR_VET`, `ALLOCATION`, `RECEIPT_GEE` y `DISBURSEMENT`.
- **Sin datos personales** (Ley 1581):
  - al libro van hashes, cifras y decisiones; de los documentos, solo su SHA-256;
  - las notas libres rechazan correos, teléfonos y números de documento;
  - la ubicación del recibido se redondea a ~1 km.
- **Verificador** (`GET /api/ejecucion/verificar?hash=|cufe=`): dice si un archivo o una factura está en el libro y en qué evento. La huella se calcula en el navegador y el archivo nunca se sube.
- Las escrituras son atómicas. Con 40 reservas concurrentes entran exactamente las que caben.

---

## Inteligencia de la solución

| Pieza | Cómo funciona | Archivo |
|---|---|---|
| Prioridad de rubros | Lógica difusa (Sugeno, reglas R1–R9). Reparto con techo (*water-filling*) y redondeo de Hamilton, para que todo sume al peso exacto | `backend/services/budget_engine.py` |
| Macheo proveedor → proceso | Afinidad CIIU→UNSPSC aprendida de 54.226 contratos reales, TF-IDF del objeto social y k-means esférico para agrupar procesos | `backend/services/macheo.py` |
| Precio de referencia | 6.400 ítems de órdenes de la Tienda Virtual del Estado (2021–2026) llevados a pesos de hoy con el IPC. Comparables por unidad, producto, medidas y TF-IDF. Gráfico de control robusto (mediana, σ = 1,4826·MAD) | `backend/services/price_benchmark.py` |
| Lectura de facturas | XML UBL 2.1 sin IA. PDF o foto con la IA configurada en la app; una persona confirma | `backend/services/doc_extractor.py` |
| DIAN simulada | CUFE con la fórmula del anexo técnico (SHA-384) y clave técnica simulada. Genera facturas de prueba | `backend/services/dian_mock.py` |
| Integridad y conciliación | Duplicados, fraccionamiento, capacidad residual, facturas parecidas y cuadre por rubro, contrato y factura | `backend/services/integridad.py`, `conciliacion.py` |
| PMO | Valor ganado, SPI, curva S, Gantt y alertas | `backend/services/pmo.py` |

---

## Datos

**Reales** (registrados en [data/SOURCES.md](data/SOURCES.md)):

| Fuente | Uso |
|---|---|
| SECOP II · Procesos de Contratación (`p6dx-8zbt`) | Los procesos del sismo: 897 al 2026-12-12 |
| SECOP II · Contratos, Proveedores y Multas + RUES | Experiencia, afinidad CIIU→UNSPSC y alertas del proveedor |
| RUES (datos abiertos y Croma) | Matrícula, actividad y capacidad de la empresa |
| Tienda Virtual del Estado · órdenes de compra (`rgxm-mmea`) | Precios unitarios de referencia |
| Banco Mundial · IPC de Colombia (`FP.CPI.TOTL`) | Valor presente |
| Listas restrictivas (ONU, OFAC, DIAN proveedores ficticios, Procuraduría, Contraloría…) | Debida diligencia, vía CumplimientoPRO |
| Diagnóstico del sismo (PAE UNGRD, Decreto Legislativo 1379/2026, informes de transparencia) | Presupuesto y necesidades por rubro |

**Simulados y marcados** (`"simulado": true`):
- validación DIAN del CUFE;
- escenario de demo (`data/demo/cupos_escenario_demo.json`).

La demo funciona **sin internet** con las copias versionadas en `data/demo/`.

---

## Cómo correrla

Requisitos: Python 3.11 o superior.

```bash
git clone https://github.com/cristobalcastrillon/hackathon-govtech.git
cd hackathon-govtech
python3 -m venv .venv && source .venv/bin/activate
pip install -r cumplimientopro/web/requirements.txt
cp cumplimientopro/.env.example cumplimientopro/.env
```

En `cumplimientopro/.env`:
- **Obligatoria:** `CUMPI_SECRET`, de 16 caracteres o más. Se genera con `python -c 'import secrets; print(secrets.token_urlsafe(48))'`.
- **Recomendada:** `CUMPI_SUPERADMINS`, con su correo, para administrar grupos y abrir libros de demo.
- **Opcionales:** `LLM_PROVIDER` y su clave (lectura de facturas en PDF o foto, análisis con IA) y la clave de Croma (RUES en vivo). Ver los comentarios del archivo.

```bash
cd cumplimientopro/web
gunicorn --bind 127.0.0.1:5055 --workers 1 --threads 8 app:app
```

Abra `http://localhost:5055`.

**Para la demo:**
1. Regístrese como empresa en `/postulacion`, o entre con el correo de administrador.
2. En `/cupos`, como administrador, «Libro nuevo con el escenario demo». El libro anterior queda guardado.
3. Como administrador, ponga usuarios en los grupos Gobierno o Nación.
4. En un contrato, pestaña **Facturas**, descargue la **factura de prueba** (o la de sobrecosto), súbala y valídela.

## Pruebas

```bash
python -m pytest backend/tests -q                         # 175 pruebas: motor, libro, macheo, contratos, facturas, DIAN, precios, integridad, concurrencia y API
cd cumplimientopro/web && python -m pytest tests -q       # 124 pruebas de la app web
```

---

## Estructura del repositorio

```text
.
├── AGENTS.md                 # guía común del equipo y de los agentes de IA (léala antes de contribuir)
├── backend/
│   ├── services/             # lógica de negocio, funciones puras: cupos, libro, macheo, PMO, precios, facturas, DIAN, integridad…
│   └── tests/                # pruebas del motor y de la API
├── cumplimientopro/          # app web CumplimientoPRO (Flask): debida diligencia + los módulos de este proyecto
│   └── web/                  # rutas (*_web.py), plantillas y estáticos
├── data/                     # diagnóstico base, copias de demo y registro de fuentes (SOURCES.md)
├── docs/
│   ├── guia_construccion_app_emergencia.md   # arquitectura, pasos y endpoints
│   ├── recon_guard_co_science_proposal.md    # fundamento, ecuaciones y guion de demo
│   └── componentes/          # bitácora por componente: qué expone, qué consume y qué cambió
├── schemas/                  # contratos de datos entre módulos (JSON Schema)
└── scripts/                  # descargas de SECOP II y de la TVEC, aprendizaje CIIU→UNSPSC y mapas del sismo
```

## Equipo

| Bloque | Responsable | Bitácora |
|---|---|---|
| B2 · Motor de cupos, libro mayor, contratos y PMO | Daniel | [motor-cupos.md](docs/componentes/motor-cupos.md) |
| B3 · Proveedores y listas restrictivas | Juan | [proveedores.md](docs/componentes/proveedores.md) |
| B4 · Fraude e IA: precios, facturas y DIAN | Cristóbal | [fraude-ia.md](docs/componentes/fraude-ia.md) |
| Núcleo CumplimientoPRO | Daniel | [nucleo-cumplimiento.md](docs/componentes/nucleo-cumplimiento.md) |

## Qué falta

- **Beneficiarios finales**: adaptador simulado del RUB.
- **Arquitectura de la guía**:
  - router FastAPI;
  - PostgreSQL y ClickHouse (hoy SQLite);
  - arranque con `docker compose up`.
- **Bloque B5**: anclaje del libro en blockchain (Anvil/Polygon) y verificación satelital de obras con Dynamic World. Los bloques B1 (infraestructura y datos), B5 y B6 (frontend aparte) no tienen responsable aún.
- **DIAN real**: la DIAN simulada solo valida las facturas de prueba que ella misma genera. En producción habría que consultar el CUFE en el servicio de la DIAN.

## Más documentación

- [AGENTS.md](AGENTS.md): convenciones, vocabulario canónico y flujo de Git del equipo.
- [Guía de construcción](docs/guia_construccion_app_emergencia.md) y [propuesta científica](docs/recon_guard_co_science_proposal.md).
- [Bitácoras por componente](docs/componentes/README.md).
- [CumplimientoPRO](cumplimientopro/README.md): la app de debida diligencia que hospeda los módulos.

Licencia [MIT](LICENSE).
