# Componente: Motor de cupos

> Bitácora viva del componente (AGENTS.md §9). La actualiza **solo su dueño**, en el
> **mismo commit** que cambia el código. Los demás la leen antes de tocar algo que
> interactúe con este componente.

| Campo | Valor |
|---|---|
| Dueño | daniel |
| Rama(s) | `daniel/motor-cupos` (sale de `proveedores`) |
| Bloque (AGENTS.md §2) | B2 |
| Estado | 🟡 en progreso: motor, libro mayor (cupos + proyectos de SECOP II), API y pantallas `/cupos` y `/libro` listos dentro de la app de proveedores; faltan proveedores en el libro (B3), el router FastAPI y el paso a Postgres |
| Última actualización | 2026-12-13 · `feat: tres grupos (Gobierno, Nación, Proveedores) con permisos y separación en el libro` |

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
  - **Proveedores** (`PROVEEDOR`): por ahora solo consultan. La postulación a proyectos es el siguiente paso.
  - Sin grupo, el usuario solo consulta. Un administrador (`CUMPI_SUPERADMINS`) puede todo y es el único que pone o quita miembros de la Nación.
  - Cada evento que escribe un usuario con grupo lleva `payload.grupo_actor`. Los proyectos toman su grupo del orden de la entidad en SECOP II: 795 de Gobierno (territoriales y corporaciones autónomas) y 102 de la Nación.
  - `/libro` filtra proyectos y eventos por grupo. `/cupos` y `/libro` muestran el grupo del usuario y desactivan lo que no le toca; el servidor lo hace cumplir igual.
  - La tabla `cupos_grupos` guarda quién está en cada grupo, quién lo asignó y cuándo. Solo se agregan filas.

## Interfaces que expone (lo que otros usan)
| Tipo | Nombre | Formato / contrato | Estable |
|---|---|---|---|
| función pura | `backend.services.budget_engine.evaluar_prioridad(brecha, urgencia, severidad, vulnerabilidad)` | `{puntaje, banda, cubierta, entradas, pertenencias, reglas[]}` | sí |
| función pura | `budget_engine.proponer_cupos(rubros: list[RubroEntrada], total_general, Parametros)` | por rubro: `tope, general, agregado, piso, pct_total, pct_plata_libre, prioridad, estado`; Σ general + reserva = total_general | sí |
| clase | `backend.services.cupos_libro.Libro(ruta_db, ruta_base, ruta_demo=None, exigir_doble_validacion=False, ruta_proyectos=None)` | métodos abajo; errores `ErrorCupo` | no (falta esquema) |
| método | `Libro.reservar({rubro_id \| proyecto_id, monto, descripcion, proveedor_nit?, municipio_divipola?}, usuario)` | **compuerta de cupo para B4**. Si no cabe: `HARD_BLOCK` (409) con `details.disponible/pedido/faltante`; con proyecto, también `details.precio_base/ya_reservado/exceso` | no |
| constantes y métodos | `cupos_libro.GRUPOS`, `PERMISOS` (operación → grupos), `permisos_de(grupo, admin)`, `grupo_de_orden(orden)`; `Libro.grupo_de(email)`, `Libro.miembros()`, `Libro.asignar_grupo(email, grupo \| None, asignado_por)` | grupos `GOBIERNO`, `NACION`, `PROVEEDOR` | no |
| tabla | `cupos_grupos` (SQLite, misma base) | `email, grupo, asignado_por, creado`; la vigente es la última fila por correo | no |
| métodos | `Libro.proyectos(filtros)`, `Libro.proyecto(id)`, `Libro.sincronizar_proyectos(usuario)`, `Libro.reclasificar_proyecto(id, {rubro_id, motivo}, usuario)` | proyecto = campos de `CAMPOS_PROYECTO` + `rubro_id`, `clasificacion`, `reservado` | no |
| funciones puras | `backend.services.proyectos.clasificar(descripcion, unspsc)`, `relacion_sismo`, `es_contrato_personal`, `limpiar_descripcion` | `{rubro_id, confianza (ALTA/MEDIA), puntajes, evidencia, version_reglas}` | no |
| funciones | `backend.services.secop_procesos.descargar(ruta_diagnostico, desde, carpeta_crudos=None)` y `escribir(datos, ruta)` | archivo de proyectos `{simulado, fuente, filtro, conteo, proyectos[]}`; errores `ErrorDescarga` | no |
| método | `Libro.cerrar_reserva(asignacion_id, {monto_final}, usuario)` | el remanente vuelve al cupo del rubro (`AUTO_SWEEP`); `monto_final = 0` cancela | no |
| método | `Libro.vista()` / `Libro.eventos(limite, libro, tipo, tipo_ledger, entidad, excluir)` / `Libro.verificar_cadena()` | vista con totales, rubros (vigente, propuesta y proyectos), actores, asignaciones, necesidades, recálculo sugerido y `ultima_operacion` | no |
| tabla | `cupos_eventos` (SQLite, `CUPOS_DB_PATH`) | `libro, seq, creado, tipo, tipo_ledger, usuario, payload, prev_hash, hash` | no |
| eventos | `tipo_ledger` ∈ `CAP_CHANGE`, `NEED_UPDATE`, `ALLOCATION` | vocabulario canónico §7. Los eventos de proyecto (`PROYECTO_REGISTRADO/ACTUALIZADO/RECLASIFICADO`) van como `NEED_UPDATE` | sí |
| HTTP (Flask, app de proveedores) | `GET /cupos`, `GET /libro`, `GET /api/grupos/yo`, `GET /api/grupos`, `POST /api/grupos`, `GET /api/proyectos` (filtro `grupo`), `GET /api/proyectos/{id}`, `POST /api/proyectos/actualizar-secop` (502 `UPSTREAM` si datos.gov.co no responde), `POST /api/proyectos/sincronizar`, `POST /api/proyectos/{id}/clasificar`, `GET /api/caps`, `GET /api/caps/eventos` (filtros `tipo`, `tipo_ledger`, `entidad`, `excluir`), `POST /api/caps/recalculate`, `POST /api/caps/parametros`, `POST /api/caps/reservas`, `POST /api/caps/reservas/{id}/cerrar`, `POST /api/caps/libros`, `POST /api/actors/contributions`, `POST /api/actors/withdrawals`, `POST /api/needs`, `PATCH /api/needs/{id}/verify` | errores `{"error": {"code", "message", "details"}}`; dinero en pesos COP enteros (se aceptan como texto) | no |

## Interfaces que consume (de otros componentes o externas)
| De | Qué | Versión que asumo |
|---|---|---|
| Datos base (Daniel) | `data/diagnostico_actual_sismo_2026.json`: presupuesto, actores, rubros y variables difusas (en millones COP) | commit `e40e748` |
| datos.gov.co | SECOP II Procesos `p6dx-8zbt` y DIVIPOLA `pqwj-3fi4`, solo al correr el script (la app trabaja sin internet sobre el archivo) | descarga 2026-12-12 |
| App web CumplimientoPRO (`proveedores`) | `login_required`, `get_current_user()` (devuelve `(usuario: dict, empresa)`), `_es_superadmin(usuario)` con `CUMPI_SUPERADMINS` (administradores de los grupos y de los libros), verificación de origen en `/api/*` | `origin/proveedores` `d679612` |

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

El motor solo usa la librería estándar de Python (sin dependencias nuevas).

## Cómo probarlo
```bash
~/.venvs/cumpli/bin/python -m pytest backend/tests -q   # 57 pruebas: motor, libro, proyectos, grupos, concurrencia y API
~/.venvs/cumpli/bin/python scripts/descargar_procesos_secop.py   # (con internet) vuelve a bajar los procesos de SECOP II
```
En la app (con sesión iniciada): `http://<host>:5055/cupos`, o el botón **Cupos** de la barra inferior del menú lateral. El libro mayor está en `/libro`, con enlace desde `/cupos`. En cada rubro de `/cupos`, el enlace «N procesos SECOP II» abre el libro filtrado por ese rubro. Para la demo: «Abrir un libro nuevo → escenario demo». El libro anterior queda guardado.

## Cambios por versión (más reciente arriba)
- 2026-12-13 — Integrado `origin/proveedores` `d679612`: la app pasa a ser la postulación de proveedores (personas jurídicas), sin planes, wallet ni modo libre.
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
- **Fraude + IA (B4):**
  - `POST /api/allocations` debe llamar a `Libro.reservar` antes de sus demás controles: el `HARD_BLOCK` de cupo va primero.
  - La factura final llama a `Libro.cerrar_reserva` para devolver el remanente.
- **Ledger (B5):** el outbox puede leer `cupos_eventos` (ya trae `tipo_ledger` y hash SHA-256). Los montos van en pesos; pasarlos a centavos le toca a `blockchain_anchor.py`. Los eventos de proyecto pesan (~900 al abrir un libro): conviene anclar por lotes, por ejemplo una raíz de Merkle por bloque de eventos.
- **App de postulación (`proveedores`, cristobal):** falta un enlace a `/libro` y `/cupos` desde `/admin`. Ese archivo es suyo: pedírselo.
  - Las empresas que se postulan son los candidatos naturales al grupo `PROVEEDOR`. En el macheo conviene asignarlo al enviar la postulación y usar su NIT y su consulta de listas.
- **Proveedores (B3, juan):** el siguiente paso del libro mayor es registrar la validación de cada proveedor como `VENDOR_VET`. Llevaría el hash de `restrictive_lists_result` (`evidence_hash`), el estado RUES y el riesgo `BAJO/MEDIO/ALTO`, sin nombres de personas. Sobre eso iría la elegibilidad proveedor → proyecto (CIIU y UNSPSC, capital para obra civil). Falta acordar la forma con juan; `feat/vendors` aún no tiene bitácora.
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
- [ ] Proveedores en el libro (`VENDOR_VET`) y elegibilidad proveedor → proyecto; después, la agrupación (clustering) de proyectos y proveedores.
- [ ] Afinar las reglas de rubro: 345 procesos quedan sin rubro, sobre todo apoyo logístico, estudios de vulnerabilidad, catastro y equipos de cómputo.
- [ ] Descarga programada de SECOP II (hoy es con el botón de `/libro` o con el script).
