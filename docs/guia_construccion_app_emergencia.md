# Guía Paso a Paso de Construcción — Plataforma de Control Previo del Gasto en Emergencias (**PNUD · SIGOB + ClickHouse**)

> **Objetivo de la aplicación:** Poner en una misma plataforma el gasto de la emergencia de todos los actores (UNGRD, Fondo Milagro, entidades públicas, ONG y privados) con **control previo ex-ante** antes de asignar y girar recursos, cubriendo los 100 % de los criterios del reto (`Impacto 30 %`, `Solución Técnica 25 %`, `Innovación 20 %`, `Viabilidad 15 %`, `Pitch 10 %`).

---

## Arquitectura General y Flujo de la Aplicación

```mermaid
flowchart TD
    UI["Frontend Web (5 Pantallas + Mapa 3W/4W + Grafico Control)"] --> API["Backend Orquestador (FastAPI)"]
    API --> PG["PostgreSQL 16 (Plano ACID: Actores, Cupos %, Reservas, 3-Way Match, Duplicado Exacto)"]
    API --> CH["ClickHouse (Plano OLAP: SECOP II VP, Clustering, UNGRD 2343-nuqp, RUES c82u-588k, 3W/4W, Smurfing)"]
    API --> RESTR["Tu App de Listas Restrictivas (Copy-Paste: Vinculantes vs No Vinculantes)"]
    API --> IA["Modulo IA (Extractor PDF/XML + Priorizacion Fuzzy + Riesgo Fuzzy)"]
    API --> SIM["Adaptadores Simulados (DIAN CUFE + RUB Beneficiarios Finales + Capital RUES)"]
    API --> GEE["Google Earth Engine / Dynamic World (Solo Obras Civiles)"]
    PG -->|"Outbox Idempotente (<200ms)"| CH
    PG -->|"Capa Transversal: Solo Hashes (0 PII - Ley 1581)"| BC["Libro Mayor Inmutable (Blockchain PoS: Polygon Amoy / Anvil EVM)"]
    BC -.->|"Verificacion de Inmutabilidad"| UI
```

---

## Paso 0 — Stack Tecnológico y Estructura del Repositorio

### Stack recomendado para construir rápido y sin fricción
* **Base transaccional (control duro de cupos):** PostgreSQL 16 (`SELECT ... FOR UPDATE`, cero sobregiros).
* **Base analítica (protagonista del reto):** ClickHouse (datos reales de `datos.gov.co`, clustering a Valor Presente, duplicados, *smurfing* 72 h, solapamiento 3W/4W y cuadre en vivo).
* **Backend + Motores IA/Fuzzy:** Python 3.11 + **FastAPI** (fácil para conectar tu app de restrictivas, `numpy`/`scikit-learn`, extractor PDF/XML y `web3.py`).
* **Libro Mayor Inmutable (transversal):** Smart Contract `EmergencyAuditLedger.sol` en **Solidity** desplegado en **Anvil local** (para demo a prueba de Wi-Fi) con configuración lista para testnet **Polygon Amoy (Proof of Stake)**.
* **Frontend:** **Next.js / React + Tailwind + Recharts/Leaflet** (o **Streamlit** si priorizas velocidad extrema).

### Estructura de carpetas del proyecto
```text
emergencia-control-previo/
├── docker-compose.yml                # PostgreSQL 16 + ClickHouse + Anvil EVM + API + UI
├── .env.example                      # Claves API (LLM extractor, GEE, RPC Polygon/Anvil)
├── contracts/
│   └── EmergencyAuditLedger.sol      # Smart Contract transversal (solo hashes, 0 PII)
├── sql/
│   ├── postgres_init.sql             # Tablas ACID, funciones de cupo % y FROZEN_DEFICIT
│   └── clickhouse_init.sql           # Tablas MergeTree: UNGRD, RUES, SECOP II, eventos
├── scripts/
│   ├── ingest_datos_gov.py           # Ingesta LIVE desde datos.gov.co -> ClickHouse
│   ├── seed_demo_scenario.py         # Precarga Sismo 10 ago (Fondo Milagro + casos demo)
│   └── stress_test_concurrency.py    # Prueba en vivo: 50 solicitudes concurrentes al tope
├── backend/
│   ├── main.py                       # FastAPI entrypoint
│   ├── services/
│   │   ├── budget_engine.py          # Priorizacion Fuzzy + Water-Filling Cero-Colas + FROZEN_DEFICIT
│   │   ├── restrictive_lists.py      # <-- AQUI PEGAS TU APP DE LISTAS RESTRICTIVAS
│   │   ├── vendor_vetting.py         # RUES real + RUB simulado + SECOP II + Tope por proveedor
│   │   ├── price_benchmark.py        # SECOP II a Valor Presente (IPC/ICCP) + Clustering + SPC + Fuzzy
│   │   ├── doc_extractor.py          # Extraccion IA de RUT y Facturas (PDF/Imagen/XML UBL 2.1)
│   │   ├── dian_mock.py              # Simulador oficial de validacion CUFE DIAN
│   │   ├── dynamic_world.py          # Verificacion satelital GEE (solo Obras Civiles)
│   │   ├── blockchain_anchor.py      # Worker transversal: sella hashes en Blockchain PoS
│   │   └── outbox_sync.py            # Worker PostgreSQL -> ClickHouse (cero deriva)
│   └── routers/
│       ├── actors_needs.py           # Actores, aportes (general/dirigido) y necesidades vivas
│       ├── caps.py                   # Rubros, porcentajes Fuzzy/manuales y recálculo
│       ├── vendors.py                # Inscripción y validación de proveedores
│       ├── allocations.py            # Asignación pre-contratación (compuerta ex-ante)
│       ├── invoices.py               # Facturas parciales, constancia recibido, Dynamic World y giro
│       └── dashboard.py              # Cuadre por rubro, mapa 3W/4W y verificación PoS
└── frontend/                         # 5 pantallas del ciclo completo
```

---

## Paso 1 — Levantar Infraestructura e Ingerir Datos Reales de Colombia en ClickHouse

### 1.1 Servicios base (`docker-compose.yml`)
Levanta 3 contenedores de datos en un solo comando:
* `postgres:16-alpine` (puerto `5432`) — control ACID de cupos, reservas y duplicados exactos.
* `clickhouse/clickhouse-server:latest` (puertos `8123` HTTP y `9000` nativo) — analítica en sub-segundos.
* `ghcr.io/foundry-rs/foundry` ejecutando `anvil` (puerto `8545`) — nodo EVM instantáneo para anclaje inmutable en vivo (intercambiable por URL RPC de Polygon Amoy PoS en `.env`).

### 1.2 Ingesta real desde `datos.gov.co` (`scripts/ingest_datos_gov.py`)
Usa los **6 endpoints oficiales verificados en vivo (`HTTP 200 OK`)** para poblar ClickHouse antes de la demo:

| Tabla en ClickHouse | Dataset `datos.gov.co` | Endpoint SODA API | Uso en la App |
| :--- | :--- | :--- | :--- |
| `ch_ungrd_needs` | **Emergencias UNGRD V2** | `https://www.datos.gov.co/resource/2343-nuqp.json` | Libro inicial de necesidades (`viv_destru`, `viv_aver`, `acued`, `c_salud`, `c_educat`, `vias`, `familias`, apoyos ya entregados). |
| `ch_rues_entities` | **RUES Personas Naturales/Jurídicas** | `https://www.datos.gov.co/resource/c82u-588k.json` | Existencia legal real, `estado_matricula`, `fecha_matricula` y `cod_ciiu_act_econ_pri`. |
| `ch_divipola` | **DIVIPOLA Municipios** | `https://www.datos.gov.co/resource/pqwj-3fi4.json` | Llave municipal `cod_mpio` + `latitud`/`longitud` para mapa 3W/4W y Google Earth. |
| `ch_secop_vendors` | **SECOP II Proveedores** | `https://www.datos.gov.co/resource/qmzu-gj57.json` | Perfil del proveedor y atributos 1-hop (`telefono`, `correo`). |
| `ch_secop_contracts` | **SECOP II Contratos** | `https://www.datos.gov.co/resource/jbjy-vk9h.json` | Historial estatal del proveedor + base histórica para **Clustering a Valor Presente (VP)**. |
| `ch_secop_sanctions` | **SECOP II Multas y Sanciones** | `https://www.datos.gov.co/resource/it5q-hg94.json` | Incumplimientos, multas y garantías ejecutadas. |

### 1.3 Vista clasificadora de contratos del sismo (cierra requisito explícito del reto)
Crea en ClickHouse la vista `v_secop_contratos_sismo` filtrando `ch_secop_contracts` por:
* `fecha_de_firma >= '2026-08-10'`
* `departamento IN (16 departamentos de la declaratoria)`
* Coincidencia en `objeto_del_contrato` o `justificacion_modalidad` con: `sismo`, `terremoto`, `calamidad`, `emergencia`, `Ley 1523`, `UNGRD`, `Fondo Milagro`, `albergue`, `reconstrucción`.
* Además, incluye una tabla `ch_dane_indices (anio_mes, ipc, iccp)` para traer cualquier contrato histórico a **Valor Presente** en SQL nativo.

---

## Paso 2 — Libro de Necesidades, Priorización Fuzzy y Motor de Cupos Dinámicos Cero-Colas (Criterio de Mayor Peso)

### 2.1 Modelo transaccional en PostgreSQL (`sql/postgres_init.sql`)
Crea las 6 tablas base con montos en enteros (`BIGINT`, pesos exactos sin errores de redondeo):
1. `actors`: `(actor_id, nombre, tipo ['PUBLICO','FONDO_MILAGRO','ONG','PRIVADO'], rol)`.
2. `budget_contributions`: `(contrib_id, actor_id, monto, tipo ['GENERAL','DIRIGIDO'], rubro_id_nullable, municipio_nullable, created_at)` — separa **aportes generales** (bolsa redistribuible) de **aportes con destinación específica** (*earmarked*).
3. `needs_ledger`: `(need_id, municipio_divipola, rubro_id, descripcion, monto_necesidad, familias_afectadas, severidad_fisica, vulnerabilidad_mpio, estado_validacion ['PENDIENTE','VERIFICADA_UNGRD'], fuzzy_priority_score, updated_at)` — exige **doble validación** (territorio + coordinador/UNGRD) para evitar inflación falsa de necesidades.
4. `budget_rubros`: `(rubro_id, nombre, es_obra_civil, need_total, obligated_total, cap_vigente, pct_sugerido_fuzzy, pct_vigente, modo_tope ['FUZZY_AUTO','MANUAL_OVERRIDE'], status ['ACTIVE','BLOCKED_CAP','FROZEN_DEFICIT','COMPLETED'], budget_epoch, last_event_hash)`.
5. `allocations`: `(alloc_id, actor_id, rubro_id, municipio_divipola, need_id, vendor_nit, allocator_user_id, monto_asignado, monto_facturado_acum, status ['RESERVED','PARTIAL','CLOSED','CANCELLED'], expires_at, fuzzy_alert_score, auditor_override_id, polygon_geojson)`.
6. `outbox_events`: `(event_seq, event_type, entity_id, budget_epoch, payload_json, prev_hash, event_hash, synced_ch, tx_hash_pos)`.

### 2.2 Lógica de Priorización Fuzzy + Water-Filling Cero-Colas (`backend/services/budget_engine.py`)
Construye 3 funciones puras invocadas dentro de transacciones `SELECT ... FOR UPDATE` ordenadas por `rubro_id`:

1. **Priorización Fuzzy de Necesidades (`compute_fuzzy_need_priority`):**
   * Entradas difusas por `(municipio, rubro)`: *Severidad humana* (`familias`, `heridos`), *Daño físico sectorial* (`viv_destru`, `acued`, `c_salud`, `vias`), *Brecha sin cubrir* ($G_{r,m} / N_{r,m}$) y *Vulnerabilidad municipal* (NBI/capacidad fiscal).
   * Salida: puntaje continuo $\pi_{r,m} \in [0, 100]$. Si $G_{r,m} = 0$, $\pi_{r,m} = 0$ (necesidad cubierta).
2. **Recálculo Dinámico Cero-Colas (`recalculate_caps_zero_tail`):**
   * **Aportes dirigidos (`DIRIGIDO`):** acreditan primero su `(rubro, municipio)` reduciendo directamente la brecha $G_{r,m}$.
   * **Aportes generales (`GENERAL`):** se reparten con **Water-Filling iterativo** proporcional a $\pi_r \cdot G_r(t)$, cortando cada rubro en su techo real de necesidad $N_r$ y redistribuyendo el excedente con **redondeo Hamilton** (resto mayor) para garantizar $\sum \text{Tope}_r = T(t)$ **al peso exacto (0 colas)**.
   * **Barrido automático (`AUTO_SWEEP`):** al cerrar una asignación por debajo de lo reservado o vencer un TTL, el remanente vuelve automáticamente a la bolsa libre $F(t)$ y se reasigna a la siguiente necesidad con mayor prioridad Fuzzy.
3. **Override Manual del Coordinador y `FROZEN_DEFICIT` (`apply_manual_percentages` / `handle_budget_outflow`):**
   * El coordinador puede aceptar los porcentajes Fuzzy en 1 clic **o** fijar manualmente $w_r$ (exigiendo motivo y usuario).
   * Si un recorte o cambio de % deja $\text{Obligado}_r > \text{Tope}_r$:
     * **Nunca** cancela contratos firmados ni permite bajar $\text{Tope}_r < \text{Ejecutado}_r$.
     * Pasa el rubro a **`FROZEN_DEFICIT`** (`Disponible = 0`, `Déficit = Obligado - Tope`) y bloquea de forma dura toda nueva asignación hasta reponer fondos o liberar remanentes.

---

## Paso 3 — Validación de Proveedores + Integración de Tu App de Listas Restrictivas

### 3.1 Enchufe directo de tu app existente (`backend/services/restrictive_lists.py`)
Crea una interfaz delgada (*adapter*) donde **copias y pegas tu código actual de listas restrictivas** devolviendo un JSON estandarizado:
```python
# Salida estandarizada desde tu app de listas restrictivas
{
  "documento": "900123456",
  "vinculante_hit": False,          # ONU, SIRI Procuraduria, Contraloria, Caducidad SECOP -> HARD_BLOCK
  "no_vinculante_hits": ["PEP"],    # Senales informativas -> suben puntaje de riesgo
  "fuentes_consultadas": ["ONU", "OFAC", "SIRI", "CONTRALORIA", "SECOP_MULTAS"],
  "evidence_hash": "sha256..."      # Se ancla en el Libro Inmutable (sin PII)
}
```

### 3.2 Flujo completo de perfilamiento y Tope Progresivo (`backend/services/vendor_vetting.py`)
Al inscribir o consultar un proveedor (subiendo su RUT para extracción IA sin digitar):
1. **Existencia Legal (RUES real `ch_rues_entities`):** valida `estado_matricula == 'ACTIVA'`, extrae `fecha_matricula` y `cod_ciiu_act_econ_pri`. Si no existe o está cancelada $\implies$ **`HARD_BLOCK`**.
2. **Beneficiarios Finales (RUB simulado):** obtiene socios/beneficiarios finales y **pasa tanto al proveedor como a cada beneficiario final por tu app de listas restrictivas**. Cualquier hit vinculante $\implies$ **`HARD_BLOCK`**. Además consulta en ClickHouse vínculos 1-hop (`mismo beneficiario final / cuenta bancaria / teléfono / correo`).
3. **Historial Estatal (SECOP II en ClickHouse):** calcula contratos ejecutados, monto acumulado, tasa de adiciones y multas en `ch_secop_sanctions`.
4. **Capital vs. Riesgo y Tope Máximo por Proveedor (cumple regla de inscripción abierta):**
   * Si es empresa local recién inscrita o de capital bajo (pero limpia en listas vinculantes), **no se bloquea**: el motor calcula su **Nivel de Riesgo (`BAJO` / `MEDIO` / `ALTO`)** y su **Monto Máximo Permitido**:
     * Obra civil de alto riesgo/cuantía exige `patrimonio >= alpha * monto` + CIIU compatible + trayectoria verificable.
     * Inscripción tardía o baja trayectoria recibe automáticamente un **cupo máximo menor** (protegiendo el presupuesto sin excluir a proveedores de la zona afectada).

---

## Paso 4 — IA Documental, Clustering a Valor Presente, Gráfico de Control, Motor Fuzzy y Facturación

### 4.1 Extracción automática con IA (`backend/services/doc_extractor.py`)
* **Entrada:** PDF/imagen de RUT o Factura, o archivo XML UBL 2.1 de factura electrónica colombiana.
* **Salida:** JSON estructurado (`nit`, `razon_social`, `ciiu`, `cufe`, `numero_factura`, `fecha`, `items[{descripcion, unidad, cantidad, precio_unitario}]`, `total`) precargado en el formulario con nivel de confianza.

### 4.2 Compuerta Pre-Asignación en ClickHouse (`backend/services/price_benchmark.py` — `<50 ms`)
Antes de comprometer presupuesto en una solicitud de contratación:
1. **Reglas duras (`HARD_BLOCK`):**
   * ¿El rubro está en `ACTIVE` y `monto <= Disponible_rubro`?
   * ¿`monto <= Monto_Maximo_Proveedor`?
2. **Cruce Territorial 3W/4W (Anti-duplicidad entre actores):**
   * ClickHouse suma lo asignado por **todos los actores** para `(municipio_divipola, rubro_id)`. Si supera la necesidad $N_{r,m}$, lanza **alerta de solapamiento territorial** mostrando qué entidad ya está atendiendo ese municipio.
3. **Clustering / Similitud a Valor Presente (VP) + Gráfico de Control (SPC):**
   * Filtra contratos comparables en `ch_secop_contracts` (mismo `UNSPSC`/rubro + similitud coseno de objeto + departamento/escala), los normaliza por unidad (`$/m²`, `$/kit`, `$/hora`) y los trae a **Valor Presente**:
     $$V_{\text{VP}} = V_t \cdot \frac{I_{\text{hoy}}}{I_t}$$
   * Calcula **Mediana ($\text{CL}$)** y **MAD ($\sigma_{\text{MAD}} = 1.4826 \cdot \text{MAD}$)** devolviendo a la UI los puntos del clúster + las líneas del **Gráfico de Control** ($\text{CL}$, $\text{UWL} = \text{CL} + 2\sigma_{\text{MAD}}$, $\text{UCL} = \text{CL} + 3\sigma_{\text{MAD}}$).
4. **Motor Fuzzy de Alerta (`0–100`):**
   * Cruza 3 variables difusas: *(Desviación de precio VP en el Gráfico de Control)* × *(Riesgo proveedor: capital, antigüedad, CIIU, multas, vínculos 1-hop)* × *(Señal de duplicidad / solapamiento 3W)*.
   * Decide el semáforo explicable: **`PASS` (<40)**, **`SOFT_ALERT_AUDIT` (40–69, requiere aval motivado de auditor independiente)** o **`HARD_BLOCK` (>=70 o regla dura)**.

### 4.3 Facturación Parcial, DIAN CUFE Simulado y Constancia de Recibido (`routers/invoices.py`)
Soporta **N facturas parciales por asignación** (vital para obras civiles por hitos) y **notas crédito**:
1. **Validación DIAN simulada (`dian_mock.py`):** verifica estructura del `CUFE`, coincidencia de NIT emisor/adquiriente, total y estado `VALIDADA_DIAN`.
2. **Duplicados exactos y difusos:**
   * PostgreSQL `UNIQUE (vendor_nit, invoice_number_norm)` y `UNIQUE (cufe)` y `UNIQUE (receipt_sha256)` $\implies$ bloqueo duro inmediato (`0 lag`).
   * ClickHouse busca cuasi-duplicados (`jaroWinklerSimilarity >= 0.88` / `ngramDistance`) y *smurfing* en ventana móvil de **72 horas**.
3. **Constancia de Recibido y *Three-Way Match*:**
   * Regla dura de segregación: `allocator_user_id != receiver_user_id`.
   * Exige constancia adjunta (`foto/acta + GPS + timestamp + SHA-256`).
   * Invariante acumulada: $\sum \text{Facturas} - \sum \text{NotasCrédito} \le \text{MontoAsignado}$.
   * Al marcar la asignación como `CLOSED`, cualquier remanente no facturado se barre automáticamente (`AUTO_SWEEP`) a la bolsa libre.

---

## Paso 5 — Monitoreo Satelital con Google Earth Engine + Dynamic World (Solo Obras Civiles)

Implementado en `backend/services/dynamic_world.py` y activado **únicamente cuando `rubro.es_obra_civil == True`** (Vivienda, Albergues, Acueductos/Plantas, Vías, Sedes Educativas):
1. Al crear la asignación de obra civil, se registra el **polígono GeoJSON** (o coordenadas del municipio/predio).
2. Antes de aprobar un pago por hito/avance de obra, el servicio consulta la colección **`GOOGLE/DYNAMICWORLD/V1`** en GEE sobre el polígono comparando:
   * **Ventana base (pre-obra):** mediana de probabilidades `built`, `bare`, `water`, `flooded_vegetation` (30 días previos).
   * **Ventana actual (hito reportado):** mediana de los últimos 15–30 días libres de nubes.
3. Calcula $\Delta P(\text{built})$ y $\Delta P(\text{bare})$:
   * Si se factura avance físico importante pero no existe cambio detectable de suelo/construcción en el polígono $\implies$ levanta **alerta satelital de obra sin avance** en el expediente y adjunta el enlace/miniatura satelital + `sat_evidence_hash` al Libro Inmutable.
   * *(Respaldo para la demo en vivo: cachea 2 polígonos reales precomputados de la zona del sismo en JSON/PNG para no depender de latencia de GEE durante el video).*

---

## Paso 6 — Capa Transversal: Libro Mayor Inmutable en Blockchain PoS (Sin PII — Ley 1581)

### 6.1 Smart Contract ligero (`contracts/EmergencyAuditLedger.sol`)
Contrato mínimo (~50 líneas en Solidity) compatible con **Polygon Amoy (Proof of Stake)** y **Anvil local**. **Jamás almacena nombres, cédulas, NITs en texto claro ni PDFs** (100 % cumplimiento **Ley 1581 de 2012**):

```solidity
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

contract EmergencyAuditLedger {
    struct AuditRecord {
        uint64  epoch;
        bytes32 eventTypeHash;   // keccak256("NEED_UPDATE" | "CAP_CHANGE" | "VENDOR_VET" | "ALLOCATION" | "RECEIPT_GEE" | "DISBURSEMENT")
        bytes32 entityRefHash;   // keccak256(rubro_id + municipio + alloc_id)
        bytes32 payloadHash;     // SHA-256 del payload completo (sin PII)
        bytes32 prevRecordHash;  // Encadenamiento inmutable
        uint256 amountCents;
        uint64  timestamp;
    }

    address public immutable coordinator;
    bytes32 public headHash;
    uint256 public recordCount;
    mapping(uint256 => AuditRecord) public records;

    event RecordAnchored(
        uint256 indexed seq,
        uint64  indexed epoch,
        bytes32 indexed eventTypeHash,
        bytes32 payloadHash,
        uint256 amountCents
    );

    constructor() { coordinator = msg.sender; }

    function anchorRecord(
        uint64  epoch,
        bytes32 eventTypeHash,
        bytes32 entityRefHash,
        bytes32 payloadHash,
        uint256 amountCents
    ) external returns (uint256 seq) {
        require(msg.sender == coordinator, "ONLY_COORDINATOR");
        seq = ++recordCount;
        bytes32 nextHead = keccak256(abi.encodePacked(headHash, seq, epoch, eventTypeHash, payloadHash, amountCents));
        records[seq] = AuditRecord(epoch, eventTypeHash, entityRefHash, payloadHash, headHash, amountCents, uint64(block.timestamp));
        headHash = nextHead;
        emit RecordAnchored(seq, epoch, eventTypeHash, payloadHash, amountCents);
    }
}
```

### 6.2 Cómo opera transversalmente (`blockchain_anchor.py` + `outbox_sync.py`)
Cada evento de la tabla `outbox_events` de PostgreSQL dispara dos acciones idempotentes en paralelo:
1. Inserta el evento inmutable en **ClickHouse** (`recon.budget_ledger_events`) para analítica y cuadre en `<200 ms`.
2. Envía el hash del evento a `anchorRecord(...)` en el **Smart Contract PoS** y guarda el `tx_hash` devuelto.
3. En la UI, cualquier usuario o auditor hace clic en **"Verificar Inmutabilidad"** y el sistema comprueba al instante: `head_hash(PostgreSQL) === head_hash(ClickHouse) === headHash(Blockchain PoS)`.

---

## Paso 7 — Contrato de API, Pantallas UI y Cronograma de Construcción

### 7.1 Endpoints mínimos del Backend (FastAPI)
* `POST /api/actors/contributions` — Registra aporte `GENERAL` o `DIRIGIDO` de un actor y dispara recálculo cero-colas.
* `POST /api/needs` / `PATCH /api/needs/{id}/verify` — Registra/verifica necesidad EDAN (`2343-nuqp`) y recalcula prioridades Fuzzy.
* `POST /api/caps/recalculate` — Aplica porcentajes sugeridos Fuzzy o override manual (activando `FROZEN_DEFICIT` si aplica).
* Extra del motor de cupos (B2, ver `docs/componentes/motor-cupos.md`):
  * `GET /api/caps`: estado de cupos vigentes y propuesta difusa.
  * `GET /api/caps/eventos`: libro de eventos con verificación de la cadena de hashes.
  * `POST /api/caps/parametros`: exponente, pisos y fase del motor.
  * `POST /api/caps/reservas` y `POST /api/caps/reservas/{id}/cerrar`: reservar cupo y devolver el remanente.
  * `POST /api/caps/libros`: abrir un libro nuevo, con los datos base o el escenario demo.
  * `POST /api/actors/withdrawals`: retiro de un aporte.
  * `GET /api/caps/eventos?tipo=&tipo_ledger=&entidad=&excluir=`: filtros del libro mayor (`entidad` = `proyecto:<id>`, `rubro:<id>`, `asignacion:<id>`…).
  * `GET /api/proyectos` y `GET /api/proyectos/{id}`: procesos de SECOP II del sismo (`p6dx-8zbt`) con su rubro, reservas e historia en el libro.
  * `POST /api/proyectos/actualizar-secop`: baja de datos.gov.co los procesos del sismo y registra en el libro lo nuevo o cambiado, más un evento con el hash de lo descargado.
  * `POST /api/proyectos/sincronizar`: lo mismo sin internet, releyendo la última copia guardada.
  * `POST /api/proyectos/{id}/clasificar`: reclasificación manual de rubro, con motivo.
  * `GET /api/grupos/yo`, `GET /api/grupos` y `POST /api/grupos`: grupo del usuario (GOBIERNO, NACION o PROVEEDOR), miembros y asignación. Cada ruta de escritura exige el grupo que dice `PERMISOS`; sin grupo, solo consulta (403 `FORBIDDEN`).
  * `GET /api/proyectos?grupo=` y `GET /api/caps/eventos?grupo=`: separar por grupo.
  * `GET /` (entrada: se elige el módulo y se ve el flujo completo), `GET /proveedores`, `GET /gobierno` y `GET /nacion` (un módulo por grupo, con su barra y sus pestañas), `GET /entrar` (destino del login, por grupo) y `GET /api/inicio` (público, solo cifras agregadas).
  * Macheo proveedor → proyecto (pantalla `/macheo`):
    * `GET /api/macheo/yo`: para la empresa que entró, su debida diligencia, su perfil según datos abiertos, sus grupos de proyectos y los proyectos recomendados con el porqué.
    * `GET /api/macheo/yo/proyectos` y `GET /api/macheo/yo/proyecto/{id}`: lo que ve la empresa en su postulación al terminar la verificación. Trae su validación (Cámara de Comercio, capacidad financiera con sus indicadores, SECOP II, listas), los segmentos financieros por precio base y todos los procesos abiertos, del que más le encaja al que menos. El segundo da el porqué de un proceso. `POST /api/macheo/postular` rechaza lo que pasa la capacidad financiera de la empresa.
    * `POST /api/macheo/postular {proyecto_id}`: la empresa se postula; queda `PROVEEDOR_POSTULADO` (`VENDOR_VET`) con su puntaje.
    * `GET /api/macheo/proveedores`, `GET /api/macheo/proveedor/{nit}` y `POST /api/macheo/proveedor/{nit}/evaluar`: vista de la Nación y re-evaluación.
    * `GET /api/macheo/proyecto/{id}`: proveedores habilitados que encajan con un proceso, y los postulados (Gobierno y Nación).
  * `POST /api/caps/reservas` acepta `proyecto_id`: toma rubro y municipio del proceso y bloquea si se pasa del precio base.
  * Ejecución de contratos y PMO (pantallas `/portal` para la empresa y `/ejecucion` para Gobierno y Nación):
    * `GET /api/ejecucion/yo`: contratos de la empresa que entró, con su PMO, y sus postulaciones con su situación.
    * `GET /api/ejecucion/contratos`: cartera de la entidad, avances y cierres por auditar, contratos y procesos por adjudicar con sus postulantes.
    * `GET /api/ejecucion/contrato/{id}`: detalle con hitos, documentos, avances, estados y gastos que reporta la empresa, pagos, cierre, PMO (presupuesto, consumo, gastado, SPI, alertas), curva S, Gantt y seguimiento con hash. La empresa solo ve los suyos.
    * `POST /api/ejecucion/aval {proyecto_id, nit, decision, observacion}`: la Nación avala o no la postulación de una empresa con alertas (`SOFT_ALERT_AUDIT`); sin aval no se adjudica.
    * `POST /api/ejecucion/adjudicar {proyecto_id, nit, valor?, plazo_dias?, fecha_inicio?, hitos?}`: reserva el cupo y crea el contrato.
    * `POST /api/ejecucion/contrato/{id}/documentos` (multipart `archivo`, `tipo_documento`, `hito_id?`) y `GET /api/ejecucion/documento/{sha256}`: soportes; al libro va solo el hash.
    * `POST /api/ejecucion/contrato/{id}/avance`, `/auditar`, `/pago`, `/cierre` y `/finalizar`: la empresa reporta y pide el cierre; la entidad audita, paga hasta lo menor entre lo aprobado y lo recibido, y finaliza.
    * `POST /api/ejecucion/contrato/{id}/recibido {valor, fecha?, hito_id?, descripcion, documentos, gps{lat, lon, fuente?}}`: constancia de recibido (equivale a `POST /api/allocations/{id}/deliveries` de §4.3.3). La firma Gobierno o Nación, nunca quien adjudicó el contrato; lleva un acta o fotos ya cargadas y la ubicación (al libro va redondeada, con la huella SHA-256 del punto exacto).
    * `POST /api/ejecucion/contrato/{id}/estado {semaforo, corte?, resumen, logros?, problemas?, pct_estimado?, documentos?}`: la empresa reporta cómo va el proyecto (historial que ve la entidad).
    * `POST /api/ejecucion/contrato/{id}/gasto {concepto, monto, fecha?, descripcion, hito_id?, documentos}`: la empresa reporta lo que lleva gastado, con factura o soporte ya cargado.
    * `POST /api/ejecucion/fraccionamiento/aval {proyecto_id, nit, decision, observacion, valor?}`: la Nación avala o no un posible fraccionamiento (la misma entidad le da a la misma empresa contratos de lo mismo en 30 días y juntos pasan la mínima cuantía, la menor cuantía o el RUP). Sin aval no se adjudica, y quien avaló no adjudica.
    * `GET /api/ejecucion/conciliacion`: cuadre por rubro, contrato y factura (lo asignado no pasa el tope, lo facturado no pasa lo contratado, lo pagado no pasa lo facturado, lo aprobado ni lo recibido), con las facturas cruzadas con la DIAN (simulada), RUES por Croma y las demás facturas del libro. Equivale a `GET /api/dashboard/reconciliation` sin ClickHouse. Solo Gobierno (procesos territoriales) y Nación.
    * `GET /api/ejecucion/verificar?hash={sha256}|cufe={cufe}`: dice si un archivo (por su huella, calculada en el navegador) o una factura (por su CUFE) ya está en el libro, en qué contrato y evento, con el estado de la cadena. Otra empresa solo sabe que ya está.
  * Explorador de la cadena (pantalla `/nacion`; Nación y administradores; sin correos, nombres ni cédulas):
    * `GET /api/explorador?n&hasta&ledger&sin_secop`: últimos eventos (hash, hash anterior, tipo de libro mayor, grupo, monto, confirmaciones) y, en la primera página, las cifras de la cadena (altura, íntegra, último hash).
    * `GET /api/explorador/buscar?q=`: número de evento, hash o su comienzo, NIT, contrato, proceso de SECOP II o CUFE → a dónde ir.
    * `GET /api/explorador/evento/{seq}`, `GET /api/explorador/objeto/{contrato|proceso}/{id}` y `GET /api/explorador/proveedor/{nit}` (+ `/secop`): un evento con sus vecinos; un contrato o proceso con su historia; la ficha del proveedor con su expediente, la debida diligencia por lista y sujeto, SECOP II y RUES.
    * `GET /explorador/proveedor/{nit}/documento/{rut|camara_comercio|reporte|captura/{id}}`: abre el documento después de dejar `DOCUMENTO_CONSULTADO` en el libro (una vez por persona, documento y día).
* `POST /api/docs/extract` — Extractor IA de RUT o Factura PDF/XML.
* `POST /api/vendors/validate` — Ejecuta tu app de restrictivas + RUES real (`c82u-588k`) + RUB simulado + SECOP II $\to$ devuelve riesgo y cupo máximo del proveedor.
* `POST /api/allocations` — Compuerta pre-asignación (cupo rubro + tope proveedor + 3W/4W + Clustering VP + Gráfico Control + Fuzzy).
* `POST /api/allocations/{id}/deliveries` — Carga constancia de recibido (`asignador != receptor`, hash SHA-256) + dispara Dynamic World si es Obra Civil.
* `POST /api/allocations/{id}/invoices` — Carga factura (CUFE DIAN simulado, duplicados, *smurfing* 72 h, cuadre $\le$ asignado) y ejecuta giro / liberación de remanente.
* `GET /api/dashboard/reconciliation` — Cuadre en vivo por rubro desde ClickHouse + mapa 3W/4W + badge de verificación `PG === CH === Blockchain PoS`.

### 7.2 Las 5 Pantallas Mínimas de la Interfaz (orientadas al video de 90 segundos)
1. **Tablero de Actores, Necesidades y Cupos Dinámicos:** muestra la bolsa total $T(t)$ (público + privado), tabla de rubros con `% Sugerido Fuzzy` vs. `% Vigente`, botones *"Simular nuevo aporte"* y *"Cambiar %"* (viendo en vivo `ACTIVE` $\to$ `BLOCKED_CAP` $\to$ `FROZEN_DEFICIT` sin colas).
2. **Validador de Proveedores:** sube RUT (IA extrae) $\to$ muestra semáforo de **tu app de restrictivas** + **RUES real** + **Beneficiarios Finales (RUB)** + **Historial SECOP II** + **Monto Máximo Asignado**.
3. **Asignación con Control Previo:** formulario de contratación $\to$ muestra en tiempo real el **Gráfico de Control (SECOP II a Valor Presente)**, el **Score Fuzzy explicable** y la **alerta 3W/4W** si otro actor ya cubre ese municipio.
4. **Factura, Recibido y Obra Civil Satelital:** sube Factura (IA + CUFE DIAN simulado) + Constancia de Recibido (+ vista comparativa **Dynamic World** si es obra civil) $\to$ bloquea duplicados/excesos y libera remanentes.
5. **Cuadre Permanente y Auditoría Inmutable:** tabla de cuadre exacto por rubro en ClickHouse + línea de tiempo de `tx_hash` verificados contra el **Smart Contract PoS** (`0 deriva`).

### 7.3 Plan de construcción sugerido (orden estricto para no quedarse sin MVP)
1. **Bloque 1 (Prioridad Máxima — 3 h):** `docker-compose.yml` + `postgres_init.sql` + `clickhouse_init.sql` + `ingest_datos_gov.py` (cargando `2343-nuqp`, `c82u-588k`, `pqwj-3fi4`, `qmzu-gj57`, `jbjy-vk9h`, `it5q-hg94`).
2. **Bloque 2 (El punto difícil — 3 h):** `budget_engine.py` (Priorización Fuzzy + Water-Filling cero-colas + `FROZEN_DEFICIT` + aportes generales/dirigidos) + prueba de concurrencia.
3. **Bloque 3 (Tu ventaja rápida — 2 h):** Copiar y pegar tu app en `restrictive_lists.py` + `vendor_vetting.py` (RUES real + RUB simulado + tope proveedor).
4. **Bloque 4 (Fraude & IA — 3 h):** `price_benchmark.py` (SECOP II a VP + Gráfico de Control + Fuzzy + 3W/4W) + `doc_extractor.py` + `dian_mock.py` + facturas parciales + recibido.
5. **Bloque 5 (Capa Transversal + Diferenciador — 2 h):** `EmergencyAuditLedger.sol` en Anvil/Polygon Amoy (`blockchain_anchor.py`) + `dynamic_world.py` (1 polígono real de obra civil pre-verificado).
6. **Bloque 6 (Frontend + Video de 1–1,5 min — 3 h):** Conectar las 5 vistas limpias y grabar el recorrido continuo: *Aporte multi-actor $\to$ Recálculo % y `FROZEN_DEFICIT` $\to$ Proveedor (Restrictivas + RUES + Tope) $\to$ Alerta de sobrecosto en Gráfico de Control VP + duplicado bloqueado $\to$ Factura + Recibido + Dynamic World $\to$ Cuadre en vivo verificado en Blockchain PoS*.
