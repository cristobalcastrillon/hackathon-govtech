# Componente: Motor de cupos

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | daniel |
| Rama(s) | `daniel/motor-cupos` (sale de `proveedores`) |
| Bloque (AGENTS.md §2) | B2 |
| Estado | 🟡 en progreso: motor, libro mayor (cupos + proyectos de SECOP II), API y pantallas `/cupos` y `/libro` listos dentro de la app de proveedores; macheo proveedor → proyecto (`/macheo`) con debida diligencia en el libro (`VENDOR_VET`); entrada (`/`) para elegir el módulo y un módulo por grupo (`/proveedores`, `/gobierno`, `/nacion`) con el diseño de la postulación; en la postulación, al terminar la verificación, la empresa ve su validación, su capacidad financiera (RUES) y todos los procesos abiertos en lista, segmentados por tamaño; solo puede postularse a lo que su capacidad financiera cubre; la entidad adjudica y el contrato se sigue en el libro: portal de la empresa (`/portal`) con documentos, avance por hito y cierre, y «Contratos y PMO» (`/ejecucion`) para auditar, pagar solo lo aprobado y ver presupuesto, consumo y curva S; «Tablero del Estado» (`/estado`) con la plata, las prioridades difusas por completitud, los proyectos, los proveedores (documentos y SARLAFT) y las facturas por pagar en una pantalla; faltan el router FastAPI, el paso a Postgres y usar el adaptador de B3 (ya en `main`) |
| Última actualización | 2026-12-13 · `feat: tablero del Estado con la priorización difusa por completitud` (sobre `451c193`, que trae el PR #21 de Cristóbal) |

## Qué hace
Reparte el presupuesto de la emergencia entre rubros y controla que ninguna compra pase el cupo de su rubro.

- **Prioridad difusa (Sugeno, reglas R1–R9).** Entradas: brecha relativa (lo que falta frente a la necesidad), urgencia, severidad y vulnerabilidad. Salida: puntaje 0–100 y banda P1–P4. Cada resultado dice qué reglas se activaron y cuánto.
- **Reparto con techo (water-filling).** Lo ya obligado se respeta. La plata libre se reparte con peso `(puntaje/100)^k × lo que falta`, y ningún rubro recibe más de lo que le falta. Lo que nadie necesita queda en una reserva visible. Los redondeos usan restos mayores (Hamilton), así que todo suma al peso exacto.
- **Parámetros:** exponente `k` (1–4), pisos por rubro (% del total, p. ej. para salud y agua) y `fase_pct` (qué parte de la necesidad se busca cubrir en este horizonte).
- **Recálculo por eventos y con aprobación.** Una compra nunca cambia los porcentajes. Los cambian solo un aporte o retiro, una necesidad verificada o un cambio de parámetros, y únicamente cuando el coordinador aprueba la propuesta. También hay ajuste manual (`MANUAL_OVERRIDE`) con motivo obligatorio.
- **Estados de rubro:**
  - `ACTIVE`: tiene cupo disponible.
  - `BLOCKED_CAP`: cupo lleno.
  - `FROZEN_DEFICIT`: lo obligado supera el tope. No se cancela nada, solo se impiden reservas nuevas.
  - `COMPLETED`: la necesidad está cubierta.
- **Libro de eventos** (SQLite, cadena de hashes SHA-256). El estado se reconstruye reproduciendo los eventos. Cada evento guarda usuario, fecha, `tipo_ledger` y hash, así que una alteración rompe la verificación. Las escrituras usan `BEGIN IMMEDIATE`: con 40 reservas concurrentes entran exactamente las que caben.
- **Libro mayor: proyectos reales de SECOP II.** El mismo libro guarda los procesos de contratación del sismo (`p6dx-8zbt`), así que prioridades, topes, proyectos y reservas quedan en una sola cadena.
  - `scripts/descargar_procesos_secop.py` descarga los procesos y deja `data/demo/secop_procesos_sismo.json` (897 proyectos al 2026-12-12, $502.194 M de precio base).
  - Cada proceso entra como `PROYECTO_REGISTRADO` con su rubro, según reglas de palabras y segmento UNSPSC (`backend/services/proyectos.py`). Se guarda la evidencia y la versión de las reglas. 552 quedan con rubro y 345 sin rubro, a la espera de reclasificación manual.
  - Al sincronizar, solo lo nuevo o cambiado entra como evento (`PROYECTO_ACTUALIZADO` guarda el antes y el después). Sincronizar dos veces no escribe nada.
  - `PROYECTO_RECLASIFICADO` pide motivo, y la sincronización no lo pisa.
  - Una reserva puede apuntar a un proyecto: toma su rubro y su municipio. Si las reservas del proyecto pasan su precio base, da `HARD_BLOCK`.
  - La historia de cada proyecto, rubro o asignación se filtra por entidad.
  - **Actualizar desde SECOP II** (botón de `/libro`): baja de datos.gov.co, guarda la copia en `web/cumpi-data/` y sincroniza. Cada versión nueva deja un `PROYECTOS_SINCRONIZADOS` con quién, cuándo, el hash de lo descargado y cuántos procesos fueron nuevos, cambiaron o ya no aparecen. Los que ya no aparecen no se borran.
  - En `/libro`, la tabla de necesidad por rubro compara la necesidad y el tope con los procesos publicados en SECOP II. Muestra qué rubros van atrasados en contratación.

- **Tres grupos con permisos** (decisión de Daniel, 2026-12-13):
  - **Gobierno territorial** (`GOBIERNO`): alcaldías y gobernaciones. Reporta necesidades y propone el rubro de sus proyectos.
  - **Nación** (`NACION`): UNGRD, Fondo Milagro y ministerios. Pone la plata, aprueba topes, verifica necesidades, reserva cupo, trae SECOP II y pone usuarios en Gobierno o Proveedores.
  - **Proveedores** (`PROVEEDOR`): pasan la debida diligencia, ven los proyectos que les encajan y se postulan. Una empresa con postulación en la app es Proveedor sin que nadie la asigne.
  - Sin grupo, el usuario solo consulta. Un administrador (`CUMPI_SUPERADMINS`) puede todo y es el único que pone o quita miembros de la Nación.
  - Cada evento que escribe un usuario con grupo lleva `payload.grupo_actor`. Los proyectos toman su grupo del orden de la entidad en SECOP II: 795 de Gobierno (territoriales y corporaciones autónomas) y 102 de la Nación.
  - `/libro` filtra proyectos y eventos por grupo. `/cupos` y `/libro` muestran el grupo del usuario y desactivan lo que no le toca; el servidor lo hace cumplir igual.
  - La tabla `cupos_grupos` guarda quién está en cada grupo, quién lo asignó y cuándo. Solo se agregan filas.

- **Macheo proveedor → proyecto** (`backend/services/macheo.py`, pantalla `/macheo`, pedido de Daniel 2026-12-13):
  1. **Compuertas (debida diligencia).** Sin consulta de listas terminada no se recomienda nada.
     - `HARD_BLOCK`: coincidencia en lista vinculante (ONU, Procuraduría/SIRI, Contraloría; como el adaptador de B3, también si es solo por nombre), matrícula RUES no activa o sin renovar. B3 cuenta además `SECOP_CADUCIDAD` como vinculante, pero el dataset abierto de multas no trae caducidades: aquí las multas de SECOP son solo alerta.
     - `SOFT_ALERT_AUDIT` (se recomienda, pero la postulación necesita aval): listas no vinculantes, multas en SECOP II, empresa matriculada a menos de 90 días del sismo, NIT sin registro en RUES.
  2. **Reglas por proyecto:** abierto; precio base dentro de la capacidad probada (3 × su mayor contrato, mínimo $200 M); obras desde $1.000 M exigen RUP.
  3. **Puntaje 0–100 explicable:** actividad 40 % + experiencia 25 % + objeto social 20 % + cercanía 15 %. Si falta un componente, su peso se reparte entre los demás y se dice. Se recomienda desde 50.
     - Actividad: qué familias UNSPSC contratan en la práctica las empresas con su CIIU. Se aprende de contratos reales SECOP II × RUES (`scripts/aprender_afinidad_ciiu_unspsc.py`: 54.226 contratos 2024–2026 de los 5 departamentos, 38.786 con CIIU, 325 CIIU). Si un CIIU no está, se usa su grupo o su división, con descuento.
     - Experiencia: los UNSPSC de sus propios contratos (clase, familia o segmento).
     - Objeto social: TF-IDF de su objeto social y sus contratos frente a la descripción del proceso.
     - Cercanía: mismo municipio o departamento (favorece al proveedor local).
  4. **Grupos de proyectos:** k-means esférico sobre el texto y la familia UNSPSC (14 grupos, determinista). A cada empresa se le muestra en qué grupos encaja.
  - En el libro: `PROVEEDOR_EVALUADO` (`VENDOR_VET`) cuando la diligencia termina, y de nuevo solo si el resultado cambia; lleva semáforo, riesgo, hallazgos, CIIU, capacidad, `evidence_hash` y versión de reglas. `PROVEEDOR_POSTULADO` (`VENDOR_VET`) guarda proyecto, puntaje y componentes.
  - Sin datos personales: la consulta de listas trae representantes, pero solo la lee `debida_diligencia`, que devuelve listas, estados y un hash. A RUES y SECOP solo se les piden columnas de la empresa.
  - Datos abiertos del NIT en vivo (`backend/services/proveedores_secop.py`), en caché 12 h. En `/libro`, el detalle de un proceso muestra los postulados y los proveedores que encajan (Gobierno y Nación).

- **Entrada y módulos por grupo** (pedido de Daniel 2026-12-13: «son módulos diferentes, no un dash», con el diseño de antes).
  - Todo usa el diseño de la postulación (`tema-stripe.css`): barra navy, acento morado y tarjetas blancas. `cupos.css` toma esa paleta y `inicio.css` trae las piezas de la entrada y los módulos.
  - `GET /` (entrada): «¿Cómo desea entrar?», con tres tarjetas (Proveedores, Gobierno territorial y Nación) que llevan cada una a su módulo, y «Cómo va el flujo» en 8 etapas (aportes → necesidades → topes → SECOP II → debida diligencia → macheo → reserva → factura y satélite). Marca el módulo del grupo del usuario. Enlaza a `/login` y a `/postulacion`.
  - Cada módulo tiene su página de inicio, su barra y sus pestañas (`inicio_web.MODULOS`):
    - **Proveedores** (`/proveedores`): Inicio · Mi postulación (`/postulacion`) · Proyectos con Match (`/macheo`) · Mis contratos (`/portal`).
    - **Gobierno territorial** (`/gobierno`): Inicio · Tablero del Estado (`/estado`) · Necesidades y rubros (`/cupos`) · Procesos y actividad (`/libro`) · Contratos y PMO (`/ejecucion`).
    - **Nación** (`/nacion`): Inicio · Tablero del Estado (`/estado`) · Topes por rubro (`/cupos`) · Actividad (`/libro`) · Proveedores postulados (`/macheo`) · Contratos y PMO (`/ejecucion`).
  - La página de inicio de un módulo va en este orden: qué hace en él (cada tarea dice quién la hace si el usuario no puede), su parte del flujo y sus cifras. Es pública, como `GET /api/inicio`.
  - Las pantallas compartidas (`/cupos`, `/libro`, `/macheo`) salen con la barra y el título del módulo desde el que se abren. Ese módulo se elige así: `?m=` (lo ponen las pestañas), luego el grupo del usuario, luego el último abierto (cookie `cumpi_modulo`) y por último el de la página.
  - `GET /entrar` (destino del login): lleva al módulo del grupo. Una empresa con la postulación en borrador va a `/postulacion`, y quien no tiene grupo va a `/`.
  - `GET /api/inicio` no trae correos, NIT ni nombres de personas o empresas (lo prueba `test_inicio_publico_solo_cifras_agregadas`). `test_modulos_por_grupo_y_entrada` prueba las barras, la cookie y `/entrar`.

- **Ejecución de contratos y PMO** (`backend/services/pmo.py`, `cumplimientopro/web/ejecucion_web.py`, pantallas `/portal` y `/ejecucion`; pedido de Daniel 2026-12-13: «que cada proveedor tenga su portal… subir documentos y auditorías de avance, finalizar el proyecto. Presupuesto y consumo PMO por proyecto»).
  1. **Adjudicar** (Gobierno en sus procesos territoriales, Nación en todos): solo a una empresa que se postuló y sigue habilitada. El libro vuelve a mirar la debida diligencia (`HARD_BLOCK` o pendiente no se adjudican; `SOFT_ALERT_AUDIT` exige un aval escrito) y la capacidad financiera frente al valor del contrato. Reserva el cupo del rubro con la misma regla de `reservar` y escribe `ASIGNACION` + `CONTRATO_ADJUDICADO` (`C-000n`) con valor, plazo, fecha de inicio y hitos (por defecto 20/40/40 %, repartidos en el plazo).
  2. **Documentos:** la empresa o la entidad suben PDF, JPG, PNG, XLSX o DOCX (hasta 15 MB; se revisan los primeros bytes, no solo la extensión). Al libro va solo el SHA-256, el tipo, el hito y el tamaño (`DOCUMENTO_CARGADO`). El nombre del archivo queda en la tabla `cupos_archivos` y el archivo en `web/cumpi-data/documentos_contratos/<sha256>` (fuera de git). La descarga vuelve a calcular el hash y solo la ven la empresa dueña y las entidades.
  3. **Avance auditado:** la empresa reporta el % acumulado de un hito con sus soportes (`AVANCE_REPORTADO`, `V-000n`). La entidad lo aprueba (todo o una parte) o lo rechaza con observación (`AVANCE_AUDITADO`). Quien reporta no audita su propio avance. Solo lo aprobado cuenta como avance.
  4. **Pagos:** `PAGO_REGISTRADO` (`DISBURSEMENT`, `P-000n`). Regla dura: lo pagado nunca pasa del valor aprobado (valor × Σ peso × % aprobado); si pasa, `HARD_BLOCK` con el máximo.
  5. **Cierre:** con todos los hitos al 100 %, la empresa lo pide con soportes (`CIERRE_SOLICITADO`). La entidad lo devuelve con observación (`CIERRE_DEVUELTO`) o lo aprueba. Sin solicitud, finalizar es una terminación anticipada con motivo. Antes de liquidar hay que pagar todo lo aprobado. Al liquidar se cierra la reserva por lo pagado y el resto vuelve al cupo del rubro (`CIERRE_ASIGNACION` + `CONTRATO_FINALIZADO`, estado `CLOSED` o `CANCELLED`). La reserva de un contrato no se cierra por fuera.
  6. **PMO por contrato** (funciones puras de `pmo.py`): valor, valor ganado (aprobado), pagado, aprobado sin pagar, por ejecutar y devuelto al cupo; % físico, % financiero y % planeado a la fecha (lineal entre hitos); SPI = físico ÷ planeado; días de atraso; semáforo `AL_DIA` (SPI ≥ 0,9), `EN_RIESGO` (≥ 0,7), `ATRASADO` (< 0,7 o vencido) o `FINALIZADO`; alertas en texto; curva S (planeado, aprobado y pagado). `cartera` suma todo por empresa o por entidad.
  - `/portal` (empresa): sus contratos con la PMO, sus postulaciones (en evaluación, adjudicada o adjudicada a otra) y el detalle de cada contrato para subir documentos, reportar avance y pedir el cierre. `/ejecucion` (Gobierno y Nación): cartera, cola de avances y cierres por auditar, contratos y procesos por adjudicar con los postulantes (puntaje, debida diligencia y capacidad financiera). El detalle muestra presupuesto y consumo, la curva S (con tabla de datos), hitos, documentos, pagos, cierre y el seguimiento con el hash de cada evento.
  - Sin datos personales: el seguimiento dice «Empresa» o el nombre del grupo, nunca el correo; la empresa no ve correos de la entidad.

- **Tablero del Estado** (`backend/services/tablero_estado.py`, `cumplimientopro/web/estado_web.py`, pantalla `/estado`; pedido de Daniel 2026-12-13: «controlar las prioridades, el presupuesto general, los proyectos actuales, qué proveedores, sus documentos organizados, los PDF y lo de SARLAFT, facturas pendientes por pagar, avance de los proyectos… super fácil de ver, sin listas largas… la priorización de presupuesto por completitud usando fuzzy detrás claramente»).
  - Funciones puras sobre `construir_vista` y el estado del libro; no escribe eventos. Solo Gobierno territorial, Nación y administradores (`GET /api/estado` da 403 a los demás).
  - Cinco bloques, cada uno con lo primero que hay que mirar (5 a 6 tarjetas; el resto detrás de «Ver…»): **alertas** (contratos atrasados, avances por auditar, cierres, pagos pendientes, postulaciones sin aval, proveedores bloqueados, rubros en déficit o con el cupo lleno, recálculo sugerido); **recursos** (presupuesto, comprometido, pagado, disponible y una barra con en qué está cada peso); **prioridades**; **proyectos** (procesos abiertos, por adjudicar, en ejecución, finalizados y los contratos que requieren atención, con aprobado / pagado / planeado); **proveedores** (semáforo SARLAFT del libro, documentos con ✓/✗ y % de completitud documental: RUT, Cámara de Comercio, listas y, si tiene contrato, póliza y acta de inicio); **facturas por pagar** (avance aprobado sin pagar, si hay factura cargada después del último pago y cuántos días lleva esperando; una factura sin avance aprobado sale como «no se puede pagar aún»).
  - **Prioridad por completitud:** completitud = 1 − brecha relativa del motor (lo comprometido frente a la necesidad de la fase). Cada rubro trae su puntaje, banda, el motivo en una frase (la regla que más pesa), los grados de «le falta mucho / va a medias / casi completo», las reglas activadas, la cuenta del promedio ponderado, el % de la plata nueva que le propone el motor y su curva: el puntaje que tendría con la misma urgencia, severidad y vulnerabilidad si su completitud fuera 0, 5… 100 %. «¿Cómo decide el motor?» dibuja los tres conjuntos con los rubros de hoy.
  - Los PDF de la postulación y el reporte de listas siguen la regla de la app de Cristóbal (solo la empresa dueña o un administrador): el tablero da sus enlaces solo a un administrador; los demás ven si el documento está y cómo salió la consulta. Los soportes de contratos los abre cualquier entidad.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función pura | `backend.services.budget_engine.evaluar_prioridad(brecha, urgencia, severidad, vulnerabilidad)` | `{puntaje, banda, cubierta, entradas, pertenencias, reglas[]}` | sí |
| función pura | `budget_engine.proponer_cupos(rubros: list[RubroEntrada], total_general, Parametros)` | por rubro: `tope, general, agregado, piso, pct_total, pct_plata_libre, prioridad, estado`; Σ general + reserva = total_general | sí |
| clase | `backend.services.cupos_libro.Libro(ruta_db, ruta_base, ruta_demo=None, exigir_doble_validacion=False, ruta_proyectos=None)` | métodos abajo; errores `ErrorCupo` | no (falta esquema) |
| método | `Libro.reservar({rubro_id \| proyecto_id, monto, descripcion, proveedor_nit?, municipio_divipola?}, usuario)` | **compuerta de cupo para B4**. Si no cabe: `HARD_BLOCK` (409) con `details.disponible/pedido/faltante`; con proyecto, también `details.precio_base/ya_reservado/exceso` | no |
| constantes y métodos | `cupos_libro.GRUPOS`, `PERMISOS` (operación → grupos), `permisos_de(grupo, admin)`, `grupo_de_orden(orden)`; `Libro.grupo_de(email)`, `Libro.miembros()`, `Libro.asignar_grupo(email, grupo \| None, asignado_por)` | grupos `GOBIERNO`, `NACION`, `PROVEEDOR` | no |
| funciones puras | `backend.services.macheo.debida_diligencia(consulta)`, `compuertas(diligencia, abiertos)`, `perfil(postulacion, abiertos, diligencia)`, `Modelo(proyectos, Afinidad)`, `puntuar`, `reglas_proyecto`, `recomendar`, `listado` (todos los abiertos, sin umbral, con `segmentos`), `candidatos`, `financiero(rues, diligencia)`, `segmento(valor)`, `financieros_consulta(consulta)` | puntaje 0–100 con `componentes{actividad, experiencia, texto, cercania: {s, peso, detalle}}`; financiero `{verificado, apto, ano, activos, pasivos, patrimonio, utilidad, endeudamiento, rentabilidad_patrimonio, indicadores[{clave, valor, regla, cumple, detalle}], capacidad, segmento{id, nombre}, fuente, hash, motivo?}`; segmentos `S1`–`S5` y `SP` (sin precio base); motivos nuevos `SIN_FINANCIEROS`, `FINANCIERO`, `PATRIMONIO`; `VERSION_REGLAS = macheo-2026-12-13.2` | no |
| funciones | `backend.services.proveedores_secop.datos_proveedor(nit)` | `{rues, contratos[], registro_secop, sanciones[], errores}` sin datos personales | no |
| métodos | `Libro.evaluar_proveedor(evaluacion, usuario)` (no escribe si nada cambió), `Libro.postular({nit, proyecto_id, puntaje, componentes, version_reglas}, usuario)`, `Libro.proveedor(nit)` | `HARD_BLOCK` si el proveedor no está habilitado; `CONFLICT` si ya se postuló | no |
| tabla | `cupos_grupos` (SQLite, misma base) | `email, grupo, asignado_por, creado`; la vigente es la última fila por correo | no |
| métodos | `Libro.proyectos(filtros)`, `Libro.proyecto(id)`, `Libro.sincronizar_proyectos(usuario)`, `Libro.reclasificar_proyecto(id, {rubro_id, motivo}, usuario)` | proyecto = campos de `CAMPOS_PROYECTO` + `rubro_id`, `clasificacion`, `reservado` | no |
| funciones puras | `backend.services.proyectos.clasificar(descripcion, unspsc)`, `relacion_sismo`, `es_contrato_personal`, `limpiar_descripcion` | `{rubro_id, confianza (ALTA/MEDIA), puntajes, evidencia, version_reglas}` | no |
| funciones | `backend.services.secop_procesos.descargar(ruta_diagnostico, desde, carpeta_crudos=None)` y `escribir(datos, ruta)` | archivo de proyectos `{simulado, fuente, filtro, conteo, proyectos[]}`; errores `ErrorDescarga` | no |
| método | `Libro.cerrar_reserva(asignacion_id, {monto_final}, usuario)` | el remanente vuelve al cupo del rubro (`AUTO_SWEEP`); `monto_final = 0` cancela | no |
| método | `Libro.vista()` / `Libro.eventos(limite, libro, tipo, tipo_ledger, entidad, excluir)` / `Libro.verificar_cadena()` | vista con totales, rubros (vigente, propuesta y proyectos), actores, asignaciones, necesidades, recálculo sugerido y `ultima_operacion` | no |
| métodos | `Libro.adjudicar({proyecto_id, nit, valor?, plazo_dias?, fecha_inicio?, hitos?[{nombre, peso, fecha?}], aval?}, usuario)`, `cargar_documento({contrato_id, hash, tipo_documento, hito_id?, bytes, mime, nit?}, usuario, nombre)`, `reportar_avance({contrato_id, hito_id, pct, documentos[], nota?, nit})`, `auditar_avance({contrato_id, avance_id, decision, pct_aprobado?, observacion?})`, `registrar_pago({contrato_id, monto, documento?, nota?})`, `solicitar_cierre({contrato_id, documentos[], nota?, nit})`, `finalizar_contrato({contrato_id, decision, observacion?})`, `nombres_archivos(hashes)` | contrato en `Libro.estado()["contratos"][id]`: `valor, plazo_dias, fecha_inicio, fecha_fin, asignacion_id, hitos[], estado, documentos[], avances{}, pagos[], pagado, cierre, finalizado`; errores `HARD_BLOCK` (pago sin auditar, capacidad, diligencia), `CONFLICT`, `FORBIDDEN`, `VALIDATION` | no |
| función pura | `backend.services.tablero_estado.tablero(vista, estado, expedientes=None, hoy=None, limite=5)` | `{recursos, prioridades{rubros[{completitud_pct, puntaje, banda, motivo, completitud_conjuntos, reglas, curva, plata_nueva_pct…}], conjuntos_completitud, bandas}, proyectos, proveedores, facturas, alertas[]}`; sin correos ni ids internos | no |
| funciones puras | `backend.services.pmo.indicadores(contrato, hoy)`, `curva(contrato)`, `cartera(contratos, hoy)`, `plan`, `pct_planeado`, `valor_aprobado` | indicadores `{valor, ganado, pagado, saldo_por_pagar, por_ejecutar, liberado, pct_fisico, pct_financiero, pct_planeado, spi, atraso_dias, semaforo, alertas[]…}`; curva `{plan, fisico, financiero}` como `[[fecha, %]]` | no |
| tabla y carpeta | `cupos_archivos(hash, nombre, creado)` y `web/cumpi-data/documentos_contratos/<sha256>` | nombre del archivo fuera del libro; el archivo se guarda con su hash como nombre | no |
| tabla | `cupos_eventos` (SQLite, `CUPOS_DB_PATH`) | `libro, seq, creado, tipo, tipo_ledger, usuario, payload, prev_hash, hash` | no |
| eventos | `tipo_ledger` ∈ `CAP_CHANGE`, `NEED_UPDATE`, `ALLOCATION` (también `CONTRATO_ADJUDICADO`, `CONTRATO_FINALIZADO`), `VENDOR_VET` (`PROVEEDOR_EVALUADO`, `PROVEEDOR_POSTULADO`), `RECEIPT_GEE` (`DOCUMENTO_CARGADO`, `AVANCE_REPORTADO`, `AVANCE_AUDITADO`, `CIERRE_SOLICITADO`, `CIERRE_DEVUELTO`), `DISBURSEMENT` (`PAGO_REGISTRADO`) | vocabulario canónico §7. Los eventos de proyecto (`PROYECTO_REGISTRADO/ACTUALIZADO/RECLASIFICADO`) van como `NEED_UPDATE` | sí |
| HTTP (Flask, app de proveedores) | `GET /estado`, `GET /api/estado` (Gobierno, Nación y administradores; enlaces a los PDF de la postulación solo para administradores), `GET /portal`, `GET /ejecucion`, `GET /api/ejecucion/yo`, `GET /api/ejecucion/contratos`, `GET /api/ejecucion/contrato/{id}`, `POST /api/ejecucion/adjudicar`, `POST /api/ejecucion/contrato/{id}/documentos` (multipart), `GET /api/ejecucion/documento/{sha256}`, `POST /api/ejecucion/contrato/{id}/avance|auditar|pago|cierre|finalizar`; `GET /cupos`, `GET /libro` (con `?m=gobierno|nacion|proveedores`), `GET /` (entrada), `GET /proveedores`, `GET /gobierno`, `GET /nacion` (módulos, públicos), `GET /entrar` (destino del login), `GET /api/inicio` (público, solo agregados), `GET /macheo`, `GET /api/macheo/yo`, `GET /api/macheo/yo/proyectos` (validación + todos los procesos abiertos; vacía si no está habilitada), `GET /api/macheo/yo/proyecto/{id}` (el porqué de uno), `POST /api/macheo/postular`, `GET /api/macheo/proveedores`, `GET /api/macheo/proveedor/{nit}`, `POST /api/macheo/proveedor/{nit}/evaluar`, `GET /api/macheo/proyecto/{id}`, `GET /api/grupos/yo`, `GET /api/grupos`, `POST /api/grupos`, `GET /api/proyectos` (filtro `grupo`), `GET /api/proyectos/{id}`, `POST /api/proyectos/actualizar-secop` (502 `UPSTREAM` si datos.gov.co no responde), `POST /api/proyectos/sincronizar`, `POST /api/proyectos/{id}/clasificar`, `GET /api/caps`, `GET /api/caps/eventos` (filtros `tipo`, `tipo_ledger`, `entidad`, `excluir`), `POST /api/caps/recalculate`, `POST /api/caps/parametros`, `POST /api/caps/reservas`, `POST /api/caps/reservas/{id}/cerrar`, `POST /api/caps/libros`, `POST /api/actors/contributions`, `POST /api/actors/withdrawals`, `POST /api/needs`, `PATCH /api/needs/{id}/verify` | errores `{"error": {"code", "message", "details"}}`; dinero en pesos COP enteros (se aceptan como texto) | no |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| Datos base (Daniel) | `data/diagnostico_actual_sismo_2026.json`: presupuesto, actores, rubros y variables difusas (en millones COP) | commit `e40e748` |
| datos.gov.co | SECOP II Procesos `p6dx-8zbt` y DIVIPOLA `pqwj-3fi4`, solo al correr el script (la app trabaja sin internet sobre el archivo) | descarga 2026-12-12 |
| datos.gov.co (macheo) | RUES `c82u-588k`, SECOP II Contratos `jbjy-vk9h`, Proveedores `qmzu-gj57` y Multas `it5q-hg94`, en vivo por NIT. Si una fuente falla, el macheo lo anota y sigue | consultas del 2026-12-13 |
| App de postulación (`proveedores`) | `db.get_postulacion`, `db.listar_postulaciones` (NIT, razón social, objeto social, ciudad, estado, `job_id`) y `bus.get_job(job_id)` (`status`, `resultados[]` con `lista_id`, `estado`, `es_empresa`); `app.py` los pasa al blueprint | `origin/proveedores` `fb07c90` |
| Croma (RUES, Cámara de Comercio) | `financieros{ano, activos, pasivos, patrimonio, ingresos, utilidad}` de la empresa, por `proveedores_secop.rues_por_nit` (fuente `croma_rues`) o por la consulta `rues_croma` de la verificación. Sin Croma (sin `CROMA_API_KEY`), RUES de datos.gov.co no trae cifras y ninguna empresa queda apta para postularse | `croma_client.normalizar_rues_empresa` del 2026-12-13 |
| Adaptador de listas (B3, juan) | Criterio de vinculantes (ONU, SIRI, CONTRALORIA) de `restrictive_lists.py`. Ya está en `main` (`70aa371`), pero `macheo` todavía repite ese criterio sobre la consulta de la app | `origin/main` `70aa371` |
| App de postulación (`proveedores`), para el tablero | `cupos_web.crear_blueprint(..., expedientes=)`: `app._expedientes_cupos()` → NIT → `{empresa_id, razon_social, estado, documentos{rut, camara_comercio: {subido}}, job_id, consulta}` (sin rutas, contactos ni representantes); enlaces a `/documentos/{empresa_id}/{tipo}` y `/reporte/{job_id}` | `451c193` |
| App web CumplimientoPRO (`proveedores`) | `login_required`, `get_current_user()` (devuelve `(usuario: dict, empresa)`), `_es_superadmin(usuario)` con `CUMPI_SUPERADMINS` (administradores de los grupos y de los libros), verificación de origen en `/api/*` | `origin/proveedores` `fb07c90` |

## Configuración
Variables (en `cumplimientopro/.env.example`), todas opcionales:

| Variable | Qué es | Por defecto |
|---|---|---|
| `CUPOS_DB_PATH` | base SQLite del libro | `web/cumpi-data/cupos.db` |
| `CUPOS_DIAGNOSTICO` | datos base | `data/diagnostico_actual_sismo_2026.json` |
| `CUPOS_ESCENARIO_DEMO` | guion simulado | `data/demo/cupos_escenario_demo.json` |
| `CUPOS_DOBLE_VALIDACION` | `1` = quien verifica una necesidad debe ser otra persona | `0` |
| `CUPOS_PROYECTOS` | archivo de procesos de SECOP II (`0` = sin proyectos) | la última descarga de `CUPOS_SECOP_DESCARGA` si existe; si no, `data/demo/secop_procesos_sismo.json` |
| `CUPOS_SECOP_DESCARGA` | dónde guarda el botón «Actualizar desde SECOP II» lo que baja | `web/cumpi-data/secop_procesos_sismo.json` |
| `CUPOS_SECOP_DESDE` | fecha mínima de publicación de los procesos | `2026-08-10` |
| `CUPOS_AFINIDAD` | tabla CIIU→UNSPSC del macheo | `data/demo/afinidad_ciiu_unspsc.json` |
| `MACHEO_CACHE_HORAS` | horas que se reusan los datos abiertos de un NIT | `12` |

El motor de cupos solo usa la librería estándar. El macheo usa `numpy` (ya está en el stack y en el entorno de la app); TF-IDF y k-means están escritos a mano, sin `scikit-learn`.

## Cómo probarlo
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests -q   # 99 pruebas: motor, libro, proyectos, grupos, macheo, capacidad financiera, módulos, concurrencia y API
~/.venvs/cumpli/bin/python scripts/aprender_afinidad_ciiu_unspsc.py   # (con internet, ~2 min) vuelve a aprender CIIU→UNSPSC
~/.venvs/cumpli/bin/python scripts/descargar_procesos_secop.py   # (con internet) vuelve a bajar los procesos de SECOP II
```
En la app (con sesión iniciada): `http://<host>:5055/cupos`, o el botón **Cupos** de la barra inferior del menú lateral. El libro mayor está en `/libro`, con enlace desde `/cupos`. En cada rubro de `/cupos`, el enlace «N procesos SECOP II» abre el libro filtrado por ese rubro. Para la demo: «Abrir un libro nuevo → escenario demo». El libro anterior queda guardado.

## Cambios por versión (más reciente arriba)
- 2026-12-13 — **Tablero del Estado** (`/estado`, pestaña nueva en Gobierno territorial y Nación; ver «Tablero del Estado» arriba). Pedido de Daniel: una pantalla simple para seguir la plata, las prioridades, los proyectos, los proveedores con sus documentos y su SARLAFT, y las facturas por pagar, con la priorización difusa por completitud a la vista.
  - Nuevos: `backend/services/tablero_estado.py` (puro), `cumplimientopro/web/estado_web.py`, `templates/estado.html`, `static/estado.js`, `static/estado.css`, `backend/tests/test_tablero_estado.py` (7 pruebas: curva que nunca sube al completarse, orden y explicación de las prioridades, tablero con un contrato, pago que quita la factura, factura sin avance, alerta de aval, permisos y enlaces de administrador).
  - Cambios pequeños: `cupos_web.crear_blueprint` recibe `expedientes` (opcional); `inicio_web.MODULOS` suma la pestaña; ⚠️ `app.py` (archivo de Cristóbal) suma `_expedientes_cupos` y lo pasa al blueprint (20 líneas, sin tocar sus rutas).
  - 113 pruebas del motor y 125 de la web. Revisado en el navegador sobre una copia del libro real con un contrato de ejemplo (escritorio y celular, sin errores de consola).
- 2026-12-13 — Fusión del PR #20 de Juan (Forseti v2, postulación navegable, reporte con el riesgo primero) con los cambios de Antigravity (reintento parcial de fuentes fallidas, fd830aa). En la postulación queda el panel de estado arriba (Juan) con el botón «Reintentar solo las fallidas» (Antigravity); `navegar()` combina el modo lectura de Juan con el candado contra clics dobles.
- 2026-12-13 — **Portal de contratos de la empresa y PMO por contrato** (pedido de Daniel: «que cada proveedor tenga su portal donde se le pueda hacer seguimiento… subir los documentos y auditorías de avance, finalizar el proyecto. Presupuesto y consumo PMO para proyecto»). Va sobre `cb2d259` (PR #20 de Juan: Forseti v2, «Proyectos con Match», «actividad» en los textos), así que los textos nuevos dicen «actividad» y no «libro mayor».
  - Adjudicar, documentos, avance auditado, pagos y cierre quedan en el libro como eventos nuevos (ver «Ejecución de contratos y PMO» arriba). Decisiones por defecto, para revisar con Daniel: la empresa no finaliza sola (pide el cierre y la entidad aprueba o devuelve); se paga solo lo auditado; se adjudica solo a quien se postuló; una empresa con alertas necesita aval escrito al adjudicarla.
  - Pestañas nuevas: «Mis contratos» (Proveedores) y «Contratos y PMO» (Gobierno y Nación). `inicio_web.modulo_para` usa el primer módulo que tenga la página si la Nación no la tiene.
  - Curva S en SVG propio (sin librerías): un solo eje en % del valor; planeado punteado, aprobado `#338ced` y pagado `#e76624` (paleta revisada con el validador de daltonismo sobre el fondo oscuro), mira con tooltip, flechas del teclado y tabla de datos.
  - 104 pruebas del motor (5 nuevas en `test_ejecucion.py`, una de la API completa por HTTP) y 117 de la web; con los archivos sin commit de la carpeta, 124. Revisado en el navegador: adjudicar → subir PDF → reportar → auditar → pagar; pagar de más por la API da 409; sin correos en la página; móvil sin desborde.
- 2026-12-13 — **Capacidad financiera y segmentos: nadie se postula por encima de lo que puede** (pedido de Daniel: «segmentación en base financiera, real y transparente, y que no aplique si no es apto»).
  - Las cifras son las que la empresa reporta a la Cámara de Comercio (RUES por Croma): activos, pasivos, patrimonio y utilidad. Se calculan los indicadores del RUP que esas cifras permiten (Decreto 1082 de 2015): patrimonio mayor que $0, endeudamiento (pasivo / activo) de 70 % o menos y rentabilidad del patrimonio sin pérdidas. Liquidez y cobertura de intereses no se pueden calcular: RUES no separa lo corriente ni los gastos de intereses.
  - Si cumple, puede tomar procesos de hasta 2 veces su patrimonio (el patrimonio debe ser al menos el 50 % del precio base). Sin cifras, o con cifras de antes de 2024, no puede postularse a nada, y se le dice por qué.
  - Segmentos por precio base: S1 hasta $50 millones, S2 hasta $200 millones, S3 hasta $1.000 millones, S4 hasta $5.000 millones, S5 más y `SP` sin precio base publicado (ahí no hay tope que medir: basta con ser apta). En la postulación son filtros que dicen cuántos procesos hay y cuántos están a su alcance; «Solo los que puedo tomar» viene marcado.
  - Transparente: la empresa ve sus cifras, cada indicador con su valor, su regla y si cumple, su tope y el SHA-256 de las cifras usadas. Cada proceso fuera de su alcance dice el motivo con números.
  - El libro mayor lo vuelve a revisar: `PROVEEDOR_EVALUADO` guarda `financiero` (indicadores, tope, segmento y hash, sin las cifras) y `postular` da `HARD_BLOCK` si la empresa no es apta o si el precio base pasa su tope, aunque se llame directo a la API. Las evaluaciones anteriores (sin `financiero`) se siguen leyendo igual.
  - `/api/macheo/yo` ya no devuelve los representantes legales que trae RUES por Croma: solo matrícula, renovación, RUP, CIIU, cámara y fuente.
  - En `/macheo` (Nación), el perfil de cada empresa muestra su capacidad financiera. 99 pruebas.
- 2026-12-13 — **Todos los procesos en la postulación, cuando la empresa queda validada** (pedido de Daniel).
  - Al terminar la verificación, debajo del estado, la empresa ve su validación: Cámara de Comercio (RUES: matrícula, renovación, RUP, CIIU), SECOP II (contratos y capacidad probada) y listas con su evento en el libro mayor.
  - Después vienen los grupos de proyectos (clustering) como filtros y la lista de **todos** los procesos abiertos (860 de 897), del que más le encaja al que menos. Tiene buscador, «solo los que puedo tomar», 40 por página, el porqué al tocar uno y el botón «Postularme». Si queda bloqueada o pendiente, dice por qué y no muestra la lista.
  - Nuevo `macheo.listado`, `GET /api/macheo/yo/proyectos` y `GET /api/macheo/yo/proyecto/{id}`. Archivos nuevos `static/proyectos_postulacion.js` y `.css`. 96 pruebas.
  - ⚠️ Toca `postulacion.html` (de cristobal): solo dos líneas en el `<head>`, que cargan el CSS y el JS (`defer`). No cambia `postulacion.js`: la sección se crea sola debajo de `#paso-estado` y se entera del final de la verificación porque aparece `#btn-reporte`.
- 2026-12-13 — Integración con la API de Croma (`api.croma.run`): consultas oficiales (Procuraduría, Registraduría, RUES, Contraloría, Policía, BDME, PEP, Rama Judicial, Supersociedades) por `cumplimientopro/src/croma_client.py`, variables `CROMA_*` en `cumplimientopro/.env.example`, ajustes en bots, buscador, libro, macheo y pantallas, y pruebas de auditoría de regresiones. Estos cambios aparecieron sin commit en la carpeta (03:44, autor sin identificar) y se guardaron a pedido de Daniel.
- 2026-12-13 — **Módulos por grupo con el diseño de la postulación** (pedido de Daniel: volver al diseño de antes, con módulos separados).
  - `/` pasa a ser la entrada: se elige el módulo. Nuevas páginas `/proveedores`, `/gobierno` y `/nacion`, cada una con su barra y sus pestañas. `/cupos`, `/libro` y `/macheo` toman la barra y el título del módulo.
  - Paleta de la postulación en `cupos.css`; `inicio.css` e `inicio.js` reescritos; `templates/modulo.html` nuevo. 65 pruebas.
  - ⚠️ ROMPE (para cristobal): el login ya no lleva a `/` sino a `/entrar`, que reparte por grupo. La empresa con la postulación en borrador vuelve a `/postulacion`, como antes. Solo cambia la línea de `_destino_por_rol` en `app.py`; sus pruebas pasan sin tocarlas (72).
- 2026-12-13 — **Panel de inicio con las tres vistas y el flujo** (reemplazado por los módulos, arriba).
  - `GET /` muestra el panel; `GET /api/inicio` da las cifras.
  - Barra común en todas las pantallas del flujo. `/macheo` toma el encabezado del rol Proveedores; para la Nación se titula «Proveedores postulados».
  - ⚠️ ROMPE (para cristobal, app de postulación):
    - `/` ya no redirige: muestra el panel, que enlaza a `/postulacion` y a `/login`.
    - El login lleva a `/` a todos menos al superadministrador, que sigue yendo a `/admin`.
    - Si falta `backend/` (imagen Docker), todo queda como antes.
    - Cambié 3 aserciones de `tests/test_postulacion.py` para que acepten el panel cuando está el motor de cupos.
- 2026-12-13 — **Macheo proveedor → proyecto.**
  - Compuertas de debida diligencia, reglas de capacidad y RUP, puntaje explicable (actividad CIIU aprendida de SECOP II × RUES, experiencia, objeto social y cercanía) y 14 grupos de proyectos.
  - Eventos `PROVEEDOR_EVALUADO` y `PROVEEDOR_POSTULADO` (`VENDOR_VET`). Permisos nuevos: `postular` (Proveedores) y `evaluar_proveedor` (Nación).
  - Pantalla `/macheo`. En `/libro`, la etapa Proveedores cuenta sus eventos y el detalle de un proceso muestra los postulados y los candidatos.
  - `crear_blueprint(..., proveedor_actual=, consulta_de=, postulaciones=, datos_abiertos=)`; `app.py` le pasa las postulaciones. 63 pruebas.
- 2026-12-13 — Integrado `origin/proveedores` `fb07c90`: la app pasa a ser la postulación de proveedores (personas jurídicas), sin planes, wallet ni modo libre.
  - Abrir un libro nuevo y asignar grupos queda solo para administradores (`CUMPI_SUPERADMINS`).
  - El enlace «Cupos» de `index.html` desapareció con esa página. `/cupos` y `/libro` se abren por su dirección y se enlazan entre sí.
  - Sin sesión, la API responde 401 y las páginas mandan a `/login`.
- 2026-12-13 — **Tres grupos: Gobierno, Nación y Proveedores.**
  - Cada usuario es de un grupo. Las rutas de escritura exigen el grupo que dice `PERMISOS`. Los eventos llevan `grupo_actor` y los proyectos su grupo según el orden de la entidad.
  - Hay filtros por grupo en proyectos y eventos, administración de miembros en `/libro` y el guion demo marca el grupo de cada paso.
  - `crear_blueprint(..., es_admin=)` es nuevo; `app.py` le pasa `CUMPI_SUPERADMINS`.
  - ⚠️ **Cambia el uso:** quien no tenga grupo pasa a solo consulta. Un administrador debe asignar los grupos en `/libro` → «Grupos y permisos».
  - 57 pruebas.
- 2026-12-13 — **SECOP II en vivo.**
  - Botón «Actualizar desde SECOP II» y endpoint `POST /api/proyectos/actualizar-secop`. La descarga pasó a `backend/services/secop_procesos.py`, que usan también el script y la app.
  - Evento nuevo `PROYECTOS_SINCRONIZADOS` (`NEED_UPDATE`). `ultima_operacion` cuenta todo lo escrito en la llamada, salvo el evento de apertura.
  - Tabla de necesidad frente a procesos por rubro. Variables `CUPOS_SECOP_DESCARGA` y `CUPOS_SECOP_DESDE`. 55 pruebas.
  - No rompe nada: los campos nuevos de la vista son aditivos.
- 2026-12-13 — **Libro mayor con proyectos reales de SECOP II.**
  - Nuevos `backend/services/proyectos.py` (reglas de clasificación por rubro) y `scripts/descargar_procesos_secop.py` (descarga de `p6dx-8zbt` y DIVIPOLA). El fixture `data/demo/secop_procesos_sismo.json` trae 897 procesos reales, sin datos personales.
  - Eventos nuevos `PROYECTO_REGISTRADO`, `PROYECTO_ACTUALIZADO` y `PROYECTO_RECLASIFICADO`, con `tipo_ledger = NEED_UPDATE`.
  - `reservar` acepta `proyecto_id`. Filtros de eventos por tipo, ledger y entidad. Pantalla `/libro`. Variable `CUPOS_PROYECTOS`. 52 pruebas.
  - ⚠️ No rompe la API existente: los campos nuevos de la vista (`proyectos`, `rubros[].proyectos`, `ultima_operacion`) son aditivos.
  - Un libro que ya existía recibe los proyectos en la primera sincronización (botón en `/libro`). Un libro nuevo los recibe al abrirse.
- 2026-12-12 — Integrado `origin/proveedores` `4d869d7` (tema visual nuevo de la app, NIT desde RUT/cámara). Sin cambios en el motor; el botón **Cupos** toma los colores del tema nuevo.
- 2026-12-12 — Integrado `origin/proveedores` `13fd69c` (IA Vertex, RUT sin IA). Sin cambios en el motor; `.env.example` conserva las variables de ambos lados.
- 2026-12-12 — Primera versión: motor difuso (R1–R9) con reparto con techo, pisos, fase y reserva; libro de eventos con hashes encadenados y concurrencia segura; escenario demo simulado; API y pantalla `/cupos` en la app de proveedores; 36 pruebas.

## Coordinación pendiente
- **Contratos (B4 y B5):** el libro ya usa `RECEIPT_GEE` (documentos, avances y cierres) y `DISBURSEMENT` (pagos) para la ejecución de contratos.
  - B4: la factura de `POST /api/invoices` puede llegar como `cargar_documento` con tipo `FACTURA`, y el pago como `registrar_pago` (no deja pagar lo no auditado). Si B4 prefiere sus propios eventos, se acuerda antes.
  - B5: Dynamic World podría ser un soporte más del avance (`REGISTRO_FOTOGRAFICO` u otro tipo). El outbox ya puede leer estos eventos con su hash.
- **App de postulación (cristobal), tablero:** ⚠️ agregué `_expedientes_cupos` en su `app.py` para que el tablero sepa qué PDF tiene cada postulación y cómo va su consulta. Avisarle. Decisión pendiente (Daniel / Cristóbal): hoy `/documentos/...` y `/reporte/...` solo los abre la empresa dueña o un superadministrador, así que en el tablero un usuario de Nación ve si el RUT, la Cámara y el SARLAFT están, pero no puede abrirlos. Si la Nación debe abrirlos, hay que cambiar esa regla en su app.
- **Frontend (juan):** su menú `_menu_postulante.html` no tiene «Mis contratos» (`/portal`); la barra sí. Le propongo agregarlo; no toco su archivo.
- **Vocabulario (propuesta para AGENTS §7):** estado de contrato = estados de asignación (`RESERVED`, `PARTIAL`, `CLOSED`, `CANCELLED`); estado de avance `EN_REVISION`, `APROBADO`, `RECHAZADO`; cierre `SOLICITADO`, `DEVUELTO`; semáforo PMO `AL_DIA`, `EN_RIESGO`, `ATRASADO`, `FINALIZADO`; tipos de documento `ACTA_INICIO`, `PLAN_TRABAJO`, `INFORME_AVANCE`, `REGISTRO_FOTOGRAFICO`, `FACTURA`, `POLIZA`, `ACTA_RECIBO`, `INFORME_FINAL`, `OTRO`.
- **PMO:** los umbrales del SPI (0,9 y 0,7) y los hitos por defecto (20/40/40 %, plazo 90 días) son una propuesta; validarlos con la Nación.
- **Capacidad financiera:** los umbrales (50 % del precio base, endeudamiento 70 %, sin pérdidas, cifras de los dos últimos años) son de esta plataforma, iguales para todo el sismo, y están en `macheo.PARAMETROS["financiero"]`. Cada entidad fija los suyos en su pliego: validarlos con la Nación. Si llega el certificado RUP (activo y pasivo corriente, gastos de intereses), sumar liquidez y cobertura de intereses.
- ⚠️ **Croma es un tercero:** con `CROMA_API_KEY` puesta, nombres y números de documento salen hacia `api.croma.run`. Revisar con el equipo si cumple la Ley 1581 (AGENTS.md §6) antes de usarlo en la demo.
- **Fraude + IA (B4):**
  - `POST /api/allocations` debe llamar a `Libro.reservar` antes de sus demás controles: el `HARD_BLOCK` de cupo va primero.
  - La factura final llama a `Libro.cerrar_reserva` para devolver el remanente.
- **Ledger (B5):** el outbox puede leer `cupos_eventos` (ya trae `tipo_ledger` y hash SHA-256). Los montos van en pesos; pasarlos a centavos le toca a `blockchain_anchor.py`. Los eventos de proyecto pesan (~900 al abrir un libro): conviene anclar por lotes, por ejemplo una raíz de Merkle por bloque de eventos.
- **App de postulación (`proveedores`, cristobal):** avisarle del cambio en `/` y en `_destino_por_rol` (ahora `/entrar`; ⚠️ arriba, pedido de Daniel); si prefiere otra entrada, se acuerda. Falta que su barra de `postulacion.html` lleve las pestañas del módulo Proveedores (Inicio `/proveedores` · Mi postulación · Proyectos que le encajan `/macheo`) y «Cambiar de módulo» (`/`), y que `admin.html` enlace a `/nacion`. Son archivos suyos: pedírselo. Las pestañas salen de `inicio_web.MODULOS`.
  - Lista de procesos en su página (⚠️ arriba): depende de que `#paso-estado` y `#btn-reporte` sigan existiendo, y de que «Ver reporte» se muestre solo cuando la verificación terminó. Si los cambia, avisar; o, mejor, que `pintarEstado` emita `document.dispatchEvent(new CustomEvent('postulacion:verificada'))`, que la lista ya escucha.
  - Ya resuelto de mi lado: una empresa con postulación cuenta como Proveedor, y el macheo usa su NIT, su objeto social, su ciudad y su consulta de listas.
  - Le sirve: si la postulación pidiera el CIIU (hoy sale de RUES por NIT), cubriría empresas que RUES no trae.
- **Proveedores (B3, juan):** el libro ya registra la debida diligencia como `VENDOR_VET` (`PROVEEDOR_EVALUADO`, con `evidence_hash`). Cuando `restrictive_lists.py` llegue a `main`, `macheo.debida_diligencia` debería leer su salida (`restrictive_lists_result`) en vez de repetir el criterio de vinculantes. Antes el plan era: Llevaría el hash de `restrictive_lists_result` (`evidence_hash`), el estado RUES y el riesgo `BAJO/MEDIO/ALTO`, sin nombres de personas. Sobre eso iría la elegibilidad proveedor → proyecto (CIIU y UNSPSC, capital para obra civil). Falta acordar la forma con juan; `feat/vendors` aún no tiene bitácora.
- **Vocabulario (propuesta para AGENTS §7):** agregar «Grupo de usuario: `GOBIERNO`, `NACION`, `PROVEEDOR`». Hoy viven solo en `cupos_libro.GRUPOS`.
- **Vocabulario (propuesta para AGENTS §7):** agregar un evento canónico `PROJECT_UPDATE` (o aceptar que los proyectos vayan como `NEED_UPDATE`, que es lo que se hace hoy). Si se agrega, solo cambia el mapa `TIPO_LEDGER`.
- **Infra (B1):**
  - El libro usa SQLite. Al existir Postgres, la misma tabla de eventos se puede mover allá.
  - El `Dockerfile` de `cumplimientopro/` no copia `backend/` ni `data/`. Sin cambiarlo, en Docker la app arranca sin `/cupos` y lo avisa en el log.
- **Esquemas:** proponer `schemas/caps_state.schema.json` (la vista de `GET /api/caps`) en un PR propio, avisando a B4 y B6.
- **Guía §7.1:** registrados los endpoints extra (`GET /api/caps`, eventos, parámetros, reservas, libros, retiros).
- **Propuesta para AGENTS §11** (decisión común, pendiente del equipo):
  - Los topes cambian solo por eventos y con aprobación del coordinador; las compras nunca recalculan.
  - Urgencia, severidad y vulnerabilidad son semillas estimadas mientras no haya fuente EDAN/RUD.
- **Datos base:** el actor `PRIVADOS_ONG_CONSOLIDADO` trae el tipo `PRIVADO_ONG`, que no es canónico. El cargador lo trata como `PRIVADO` y lo advierte. Lo ideal es corregirlo en el JSON (lo hace Daniel, dueño del archivo).

## Pendientes
- [ ] Router FastAPI (`backend/routers/caps.py`, `actors_needs.py`) delgado sobre el mismo `Libro`.
- [ ] Esquema `schemas/caps_state.schema.json` con su ejemplo.
- [ ] Fuente real para urgencia, severidad y vulnerabilidad (hoy son semillas del diagnóstico).
- [ ] Velocidad de ejecución por rubro como entrada del motor (hoy no está en los datos).
- [ ] Prueba de estrés con más hilos (`scripts/stress_test_concurrency.py`).
- [x] Proveedores en el libro (`VENDOR_VET`), elegibilidad proveedor → proyecto y grupos de proyectos (macheo).
- [ ] Aval del auditor para las postulaciones `SOFT_ALERT_AUDIT`: al adjudicar ya se exige aval escrito; falta el flujo de aprobación en la postulación misma.
- [x] Portal de contratos de la empresa y PMO por contrato (adjudicar, documentos, avance auditado, pagos, cierre).
- [ ] Pólizas y su vigencia, prórrogas y adiciones del contrato (hoy el plazo y el valor quedan fijos al adjudicar).
- [ ] Validar los pesos del puntaje con casos reales y con la Nación; hoy son una propuesta (40/25/20/15, umbral 50).
- [x] Capital/patrimonio para la capacidad: sale de RUES por Croma (no está en datos abiertos).
- [ ] Afinar las reglas de rubro: 345 procesos quedan sin rubro, sobre todo apoyo logístico, estudios de vulnerabilidad, catastro y equipos de cómputo.
- [ ] Descarga programada de SECOP II (hoy es con el botón de `/libro` o con el script).
