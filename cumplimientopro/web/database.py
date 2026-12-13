import sqlite3
import json
import re
from contextlib import closing
from datetime import datetime
from pathlib import Path
from werkzeug.security import generate_password_hash, check_password_hash

import os

# CUMPI_DB_PATH permite usar otra base (p. ej. en pruebas); por defecto, la de siempre.
DB_PATH = Path(os.environ.get("CUMPI_DB_PATH") or Path(__file__).parent / "cumpi-data" / "cumpi.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT DEFAULT 'pending',
    progreso TEXT DEFAULT '[]',
    resultados TEXT DEFAULT '[]',
    resumen TEXT DEFAULT '',
    datos TEXT DEFAULT '{}',
    created_at TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS empresas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    nit TEXT UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    nombre TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'user',
    activo INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS contrapartes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    nombre TEXT NOT NULL,
    tipo_contraparte TEXT DEFAULT 'cliente',
    tipo_persona TEXT DEFAULT 'natural',
    origen TEXT DEFAULT 'nacional',
    numero_documento TEXT,
    tipo_documento TEXT DEFAULT 'CC',
    fecha_expedicion TEXT,
    nit TEXT,
    datos_extra TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS consultas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    contraparte_id INTEGER REFERENCES contrapartes(id),
    titulo TEXT,
    listas_seleccionadas TEXT DEFAULT '[]',
    estado TEXT DEFAULT 'activa',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consulta_id INTEGER NOT NULL REFERENCES consultas(id),
    rol TEXT NOT NULL,
    contenido TEXT NOT NULL,
    metadata TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS documentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consulta_id INTEGER REFERENCES consultas(id),
    contraparte_id INTEGER REFERENCES contrapartes(id),
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    nombre_archivo TEXT NOT NULL,
    tipo TEXT DEFAULT 'otro',
    ruta TEXT NOT NULL,
    datos_extraidos TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS planes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL UNIQUE,
    precio INTEGER NOT NULL DEFAULT 0,
    consultas_incluidas INTEGER NOT NULL DEFAULT 0,
    costo_consulta_adicional INTEGER NOT NULL DEFAULT 0,
    vigencia_meses INTEGER NOT NULL DEFAULT 12,
    capturas INTEGER NOT NULL DEFAULT 1,
    consultas_masivas INTEGER NOT NULL DEFAULT 0,
    descarga_repositorio INTEGER NOT NULL DEFAULT 0,
    usuarios_ilimitados INTEGER NOT NULL DEFAULT 0,
    max_usuarios INTEGER NOT NULL DEFAULT 2,
    soporte TEXT NOT NULL DEFAULT 'estandar',
    activo INTEGER NOT NULL DEFAULT 1,
    orden INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS suscripciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    plan_id INTEGER NOT NULL REFERENCES planes(id),
    estado TEXT NOT NULL DEFAULT 'activa',
    consultas_usadas INTEGER NOT NULL DEFAULT 0,
    consultas_adicionales INTEGER NOT NULL DEFAULT 0,
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    wompi_referencia TEXT,
    notas TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pagos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    suscripcion_id INTEGER REFERENCES suscripciones(id),
    tipo TEXT NOT NULL DEFAULT 'suscripcion',
    monto INTEGER NOT NULL DEFAULT 0,
    estado TEXT NOT NULL DEFAULT 'pendiente',
    wompi_transaction_id TEXT,
    wompi_referencia TEXT UNIQUE,
    wompi_status TEXT,
    datos_wompi TEXT DEFAULT '{}',
    concepto TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
-- Postulación de un prospecto de proveedor (persona jurídica): una por empresa.
-- estado: borrador -> enviada. job_id es la consulta en listas que se lanza al enviar.
CREATE TABLE IF NOT EXISTS postulaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL UNIQUE REFERENCES empresas(id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    estado TEXT NOT NULL DEFAULT 'borrador',
    datos TEXT DEFAULT '{}',
    representantes TEXT DEFAULT '[]',
    job_id TEXT,
    enviada_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def get_db():
    conn = sqlite3.connect(
        DB_PATH,
        detect_types=sqlite3.PARSE_DECLTYPES,
        check_same_thread=False,
        timeout=30,           # esperar hasta 30s si hay lock
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def init_db():
    with closing(get_db()) as conn:
        # Activar WAL una sola vez al iniciar (mejor concurrencia multi-lector)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.commit()
        conn.executescript(SCHEMA)
        # Migraciones: columnas nuevas (ALTER falla si ya existen)
        for ddl in (
            "ALTER TABLE jobs ADD COLUMN datos TEXT DEFAULT '{}'",
            # Lo comprado se guarda al crear el pago (antes se parseaba de la referencia)
            "ALTER TABLE pagos ADD COLUMN plan_id INTEGER",
            "ALTER TABLE pagos ADD COLUMN cantidad INTEGER",
            "ALTER TABLE pagos ADD COLUMN wompi_link_id TEXT",
            # Se incrementa al cambiar contraseña, desactivar o cerrar sesión: invalida cookies viejas
            "ALTER TABLE usuarios ADD COLUMN session_version INTEGER DEFAULT 0",
            # Usuarios que entran desde el ERP (inicio de sesión único): "erp:<usuario>:<empresa>"
            "ALTER TABLE usuarios ADD COLUMN erp_ref TEXT",
            # Documentos de la postulación: {"rut": {...}, "camara_comercio": {...}}
            "ALTER TABLE postulaciones ADD COLUMN documentos TEXT DEFAULT '{}'",
            # Verificaciones previas que fallaron y se reabrieron para corregir (lista de job_id)
            "ALTER TABLE postulaciones ADD COLUMN jobs_anteriores TEXT DEFAULT '[]'",
        ):
            try:
                conn.execute(ddl)
                conn.commit()
            except Exception:
                pass
        # Una transacción de Wompi solo puede acreditar un pago
        try:
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_pagos_wompi_txn ON pagos(wompi_transaction_id)
                            WHERE wompi_transaction_id IS NOT NULL AND wompi_transaction_id != ''""")
        except sqlite3.IntegrityError as e:
            print(f"[WARN] pagos con wompi_transaction_id duplicado, índice único no creado: {e}", flush=True)
        # Cada link de pago de Wompi pertenece a un solo pago. Un índice nunca debe
        # impedir que la app arranque: si hay datos duplicados, se avisa en el log.
        try:
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_pagos_wompi_link_u ON pagos(wompi_link_id)
                            WHERE wompi_link_id IS NOT NULL AND wompi_link_id != ''""")
            conn.execute("DROP INDEX IF EXISTS idx_pagos_wompi_link")
        except sqlite3.IntegrityError as e:
            print(f"[WARN] pagos con wompi_link_id duplicado, índice único no creado: {e}", flush=True)
        conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_usuarios_erp_ref ON usuarios(erp_ref)
                        WHERE erp_ref IS NOT NULL""")
        # Llaves de inicio de sesión desde el ERP ya usadas (cada una sirve una sola vez)
        conn.execute("CREATE TABLE IF NOT EXISTS sso_nonces (nonce TEXT PRIMARY KEY, exp INTEGER NOT NULL)")
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_jobs_status_fin ON jobs(status, finished_at)",
            "CREATE INDEX IF NOT EXISTS idx_consultas_emp_upd ON consultas(empresa_id, updated_at)",
            "CREATE INDEX IF NOT EXISTS idx_mensajes_consulta ON mensajes(consulta_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_contrapartes_emp ON contrapartes(empresa_id, nombre)",
            "CREATE INDEX IF NOT EXISTS idx_documentos_emp_cp ON documentos(empresa_id, contraparte_id)",
            "CREATE INDEX IF NOT EXISTS idx_susc_emp_estado ON suscripciones(empresa_id, estado, created_at)",
        ):
            conn.execute(ddl)
        # Seed: planes por defecto si no hay ninguno
        cnt = conn.execute("SELECT COUNT(*) as c FROM planes").fetchone()["c"]
        if cnt == 0:
            planes_default = [
                ("Estándar", 12000, 0, 0, 12, 1, 0, 0, 0, 2, "estandar", 1),
                ("Cumplimiento", 100000, 10, 8000, 12, 1, 0, 0, 0, 2, "estandar", 2),
                ("Cumplimiento Pro", 350000, 100, 5000, 12, 1, 1, 1, 0, 2, "personalizado", 3),
                ("Protección Integral", 425000, 200, 2100, 12, 1, 1, 1, 1, 999, "personalizado", 4),
                ("Protección Integral Plus", 2050000, 1000, 2000, 18, 1, 1, 1, 1, 999, "personalizado", 5),
            ]
            for p in planes_default:
                conn.execute(
                    """INSERT INTO planes (nombre, precio, consultas_incluidas,
                       costo_consulta_adicional, vigencia_meses, capturas,
                       consultas_masivas, descarga_repositorio, usuarios_ilimitados,
                       max_usuarios, soporte, orden) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", p
                )
            conn.commit()
        # BUG-20: tildes en los nombres de los planes ya sembrados (solo si siguen con el original)
        for viejo, nuevo in (("Estandar", "Estándar"), ("Proteccion Integral", "Protección Integral"),
                             ("Proteccion Integral Plus", "Protección Integral Plus")):
            conn.execute("UPDATE planes SET nombre=? WHERE nombre=?", (nuevo, viejo))
        conn.commit()


def _r(row):
    return dict(row) if row else None


# ── Jobs ──────────────────────────────────────────────────────────
def save_job(job_id: str, job: dict):
    """Persiste el estado del job en SQLite (upsert)."""
    try:
        with closing(get_db()) as conn, conn:
            conn.execute(
                """INSERT INTO jobs (id, status, progreso, resultados, resumen, datos, created_at, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     status=excluded.status, progreso=excluded.progreso,
                     resultados=excluded.resultados, resumen=excluded.resumen,
                     datos=excluded.datos, finished_at=excluded.finished_at""",
                (job_id,
                 job.get("status", "pending"),
                 json.dumps(job.get("progreso", []), ensure_ascii=False),
                 json.dumps(job.get("resultados", []), ensure_ascii=False),
                 job.get("resumen", ""),
                 json.dumps(job.get("datos", {}), ensure_ascii=False),
                 job.get("created_at", ""),
                 job.get("finished_at"))
            )
    except Exception:
        pass  # Nunca crashear la app por fallo de persistencia


_RE_CAPTURA_SEGURA = re.compile(r"^[A-Za-z0-9._-]+\.(?:png|jpg|jpeg|webp|pdf)$", re.I)


def _extraer_nombres_capturas_job(resultados, datos) -> set:
    """Extrae el conjunto exacto de nombres de archivo de capturas referenciadas en un job."""
    urls = list(_extraer_screenshot_urls(resultados))
    if isinstance(datos, dict):
        urls.extend(_extraer_screenshot_urls(datos.get("empresa_resultados") or []))
        for rep in datos.get("representantes_resultados") or []:
            if isinstance(rep, dict):
                urls.extend(_extraer_screenshot_urls(rep.get("resultados") or []))
    nombres = set()
    for surl in urls:
        if isinstance(surl, str) and surl.startswith("/static/screenshots/"):
            fname = surl.rsplit("/", 1)[-1]
            if fname and "/" not in fname and "\\" not in fname and ".." not in fname:
                nombres.add(fname)
    return nombres


def captura_es_de_empresa(nombre_archivo, empresa_id):
    """True si la captura aparece EXACTAMENTE en algún job de la empresa (en resultados o,
    en jurídica, en los resultados de empresa/representantes guardados en datos).
    No usa coincidencia débil por subcadena (instr)."""
    if not nombre_archivo or not isinstance(nombre_archivo, str) or empresa_id is None:
        return False
    if "/" in nombre_archivo or "\\" in nombre_archivo or ".." in nombre_archivo:
        return False
    if not _RE_CAPTURA_SEGURA.fullmatch(nombre_archivo):
        return False
    with closing(get_db()) as conn:
        rows = conn.execute(
            "SELECT resultados, datos FROM jobs WHERE json_extract(datos, '$.empresa_id') = ?",
            (empresa_id,)
        ).fetchall()
    for row in rows:
        try:
            datos = json.loads(row["datos"] or "{}") or {}
            if datos.get("empresa_id") != empresa_id:
                continue
            resultados = json.loads(row["resultados"] or "[]") or []
            if nombre_archivo in _extraer_nombres_capturas_job(resultados, datos):
                return True
        except (ValueError, TypeError):
            continue
    return False


_MOTIVO_INTERRUMPIDA = ("La consulta se interrumpió antes de terminar esta fuente "
                        "(el servidor se reinició). Usa «Reintentar fuentes fallidas».")
_RE_PROG_JURIDICA = re.compile(r"^(emp|rep(\d+))_(.+)$")


def cerrar_fuentes_interrumpidas(job: dict) -> dict:
    """BUG-02/04. Las fuentes que seguían en cola o buscando cuando el proceso murió pasan a
    "no consultada" (motivo: interrumpida), dentro de resultados y de progreso, para que el
    chat, el reporte y los contadores coincidan. Las ya terminadas se conservan."""
    progreso = job.get("progreso") or []
    resultados = job.get("resultados") or []
    datos = job.get("datos") or {}
    es_juridica = datos.get("tipo_persona") == "juridica"
    hechas = {r.get("lista_id") for r in resultados if isinstance(r, dict)}
    hechas_jur = {
        (bool(r.get("es_empresa")), (r.get("representante") or r.get("sujeto") or "").strip().lower(), r.get("lista_id"))
        for r in resultados if isinstance(r, dict)
    }
    reps_lista = datos.get("representantes_legales") or []
    for p in progreso:
        if p.get("es_separador"):
            if p.get("status") in ("buscando", "en_cola"):
                p.update(status="error", log="Interrumpida")
            continue
        if p.get("estado"):
            continue
        p.update(status="error", estado="no_consultada", log="Interrumpida")
        lid = p.get("lista")
        if not es_juridica and lid and lid not in hechas:
            resultados.append({
                "lista_id": lid, "lista_nombre": p.get("nombre") or lid,
                "estado": "no_consultada", "estado_texto": "No se pudo consultar",
                "error": _MOTIVO_INTERRUMPIDA, "interrumpida": True,
                "encontrados": 0, "registros": [],
            })
            hechas.add(lid)
        elif es_juridica and isinstance(lid, str):
            m = _RE_PROG_JURIDICA.match(lid)
            if m:
                lista_real = m.group(3)
                es_emp = m.group(1) == "emp"
                if es_emp:
                    sujeto = (datos.get("nombre") or "").strip()
                else:
                    ridx = int(m.group(2))
                    rep_info = reps_lista[ridx] if ridx < len(reps_lista) and isinstance(reps_lista[ridx], dict) else {}
                    sujeto = (rep_info.get("nombre") or "").strip()
                clave = (es_emp, sujeto.lower(), lista_real)
                if clave not in hechas_jur:
                    nombre_limpio = re.sub(r"^\s*↳\s*", "", str(p.get("nombre") or lista_real)).strip()
                    entrada = {
                        "lista_id": lista_real,
                        "lista_nombre": nombre_limpio or lista_real,
                        "estado": "no_consultada",
                        "estado_texto": "No se pudo consultar",
                        "error": _MOTIVO_INTERRUMPIDA,
                        "interrumpida": True,
                        "encontrados": 0,
                        "registros": [],
                        "sujeto": sujeto,
                    }
                    if es_emp:
                        entrada["es_empresa"] = True
                    else:
                        entrada["representante"] = sujeto
                    resultados.append(entrada)
                    hechas_jur.add(clave)
    job["progreso"], job["resultados"] = progreso, resultados
    return job


def contadores_job(job: dict) -> tuple:
    """(completadas, total) a partir de progreso: sirven también para jobs cargados de la
    base, que no guardan esos contadores (BUG-02)."""
    filas = [p for p in (job.get("progreso") or []) if not p.get("es_separador")]
    return sum(1 for p in filas if p.get("estado")), len(filas)


def marcar_jobs_huerfanos_como_error():
    """
    Al arrancar el worker, marca como 'error' los jobs que quedaron en 'running'
    o 'pending', y cierra como "no consultada (interrumpida)" sus fuentes sin terminar.
    Tras un reinicio/crash esos jobs perdieron su thread y nunca terminarían, dejando al
    frontend polleando indefinidamente. Devuelve el número de jobs recuperados.
    """
    try:
        from datetime import datetime
        with closing(get_db()) as conn, conn:
            filas = conn.execute(
                "SELECT id, progreso, resultados, resumen, datos FROM jobs "
                "WHERE status IN ('running','pending')").fetchall()
            for f in filas:
                job = cerrar_fuentes_interrumpidas({
                    "progreso": json.loads(f["progreso"] or "[]"),
                    "resultados": json.loads(f["resultados"] or "[]"),
                    "datos": json.loads(f["datos"] or "{}"),
                })
                resumen = f["resumen"] or (
                    "⚠️ **Consulta interrumpida** — el servidor se reinició mientras se consultaba. "
                    "Las fuentes que alcanzaron a terminar se conservan; las demás aparecen como no "
                    "consultadas. Puedes reintentar solo las fuentes fallidas.")
                conn.execute(
                    "UPDATE jobs SET status='error', finished_at=?, progreso=?, resultados=?, resumen=? "
                    "WHERE id=?",
                    (datetime.now().isoformat(),
                     json.dumps(job["progreso"], ensure_ascii=False),
                     json.dumps(job["resultados"], ensure_ascii=False), resumen, f["id"]))
            return len(filas)
    except Exception as e:
        print(f"[init] error al cerrar jobs huérfanos: {e}", flush=True)
        return 0


def recuperar_postulaciones_enviando() -> int:
    """Al iniciar, recupera postulaciones atascadas en estado='enviando' tras un
    reinicio/crash: las que no tienen job_id vuelven a 'borrador' (recuperables);
    las que ya tenían job_id pasan a 'enviada'."""
    try:
        with closing(get_db()) as conn, conn:
            c1 = conn.execute(
                "UPDATE postulaciones SET estado = 'borrador', updated_at = CURRENT_TIMESTAMP "
                "WHERE estado = 'enviando' AND (job_id IS NULL OR job_id = '')"
            )
            c2 = conn.execute(
                "UPDATE postulaciones SET estado = 'enviada', "
                "enviada_at = COALESCE(enviada_at, CURRENT_TIMESTAMP), "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE estado = 'enviando' AND job_id IS NOT NULL AND job_id != ''"
            )
            return c1.rowcount + c2.rowcount
    except Exception as e:
        print(f"[init] error al recuperar postulaciones atascadas: {e}", flush=True)
        return 0


def load_job(job_id: str):
    """Carga un job desde SQLite."""
    try:
        with closing(get_db()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        return {
            "status":      row["status"],
            "progreso":    json.loads(row["progreso"] or "[]"),
            "resultados":  json.loads(row["resultados"] or "[]"),
            "resumen":     row["resumen"] or "",
            "datos":       json.loads(row["datos"] or "{}") if "datos" in row.keys() else {},
            "created_at":  row["created_at"],
            "finished_at": row["finished_at"],
        }
    except Exception:
        return None


def _extraer_screenshot_urls(resultados: list) -> list:
    """
    Extrae todas las screenshot_url de una lista de resultados de job.
    Las capturas pueden estar en resultado["screenshot_url"] O en resultado["registros"][N]["screenshot_url"].
    También busca en los resultados de representantes (persona jurídica).
    """
    urls = []
    if not isinstance(resultados, list):
        return urls
    for r in resultados:
        if not isinstance(r, dict):
            continue
        # Nivel top del resultado
        surl = r.get("screenshot_url", "") or ""
        if surl:
            urls.append(surl)
        # Dentro de registros (donde los bots guardan realmente la URL)
        for reg in r.get("registros", []):
            if isinstance(reg, dict):
                surl2 = reg.get("screenshot_url", "") or ""
                if surl2:
                    urls.append(surl2)
    return urls


def purgar_jobs_antiguos(empresa_id: int, max_reportes: int = 5):
    """
    Mantiene solo los `max_reportes` jobs más recientes (status=done) para una empresa.
    Borra los más antiguos de la BD y sus screenshots asociados del disco.
    Las screenshots se buscan en la estructura correcta (dentro de registros[N]).
    """
    try:
        with closing(get_db()) as conn:
            rows = conn.execute(
                "SELECT id, datos, resultados FROM jobs WHERE status='done' ORDER BY finished_at DESC",
            ).fetchall()

        # Filtrar los de esta empresa
        empresa_jobs = []
        for row in rows:
            try:
                datos = json.loads(row["datos"] or "{}")
            except Exception:
                datos = {}
            if datos.get("empresa_id") == empresa_id:
                empresa_jobs.append((row["id"], row["resultados"]))

        # Los que sobran (más viejos que max_reportes)
        a_borrar = empresa_jobs[max_reportes:]
        if not a_borrar:
            return

        from pathlib import Path as _Path
        base_screenshots = _Path(__file__).parent / "static" / "screenshots"

        with closing(get_db()) as conn, conn:
            for job_id, resultados_json in a_borrar:
                # Borrar screenshots del disco antes de borrar el job
                try:
                    resultados = json.loads(resultados_json or "[]")
                    for surl in _extraer_screenshot_urls(resultados):
                        try:
                            fname = surl.split("/")[-1]
                            fpath = base_screenshots / fname
                            if fpath.exists():
                                fpath.unlink()
                        except Exception:
                            pass
                except Exception:
                    pass
                conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
    except Exception:
        pass


def get_reportes_recientes(limit: int = 10, empresa_id: int = None) -> list:
    """Devuelve los últimos N jobs terminados (status=done) para el historial de reportes."""
    try:
        with closing(get_db()) as conn:
            # Filtrar por empresa en SQL: traer N globales y filtrar después dejaba
            # la lista vacía cuando otras empresas tenían jobs más recientes.
            rows = conn.execute(
                """SELECT id, status, datos, created_at, finished_at
                   FROM jobs WHERE status IN ('done', 'error')
                     AND (? IS NULL OR json_extract(datos, '$.empresa_id') = ?)
                   ORDER BY COALESCE(finished_at, created_at) DESC LIMIT ?""",
                (empresa_id, empresa_id, limit)
            ).fetchall()
        result = []
        for row in rows:
            datos = {}
            try:
                datos = json.loads(row["datos"] or "{}") if "datos" in row.keys() else {}
            except Exception:
                pass
            # Filtrar por empresa si se especifica
            if empresa_id is not None and datos.get("empresa_id") != empresa_id:
                continue
            result.append({
                "job_id": row["id"],
                "status": row["status"],
                "nombre": datos.get("nombre", "Sin nombre"),
                "tipo_documento": datos.get("tipo_documento", ""),
                "numero_documento": datos.get("numero_documento", ""),
                "origen": datos.get("origen", ""),
                "created_at": row["created_at"],
                "finished_at": row["finished_at"],
            })
            if len(result) >= limit:
                break
        return result
    except Exception:
        return []


# ── Empresas ──────────────────────────────────────────────────────
def crear_empresa(nombre, nit=None):
    with closing(get_db()) as conn, conn:
        try:
            c = conn.execute("INSERT INTO empresas (nombre, nit) VALUES (?, ?)", (nombre, nit))
            return c.lastrowid
        except sqlite3.IntegrityError:
            return None


def get_empresa(empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM empresas WHERE id = ?", (empresa_id,)).fetchone()
    return _r(r)


def get_empresa_by_nit(nit):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM empresas WHERE nit = ?", (nit,)).fetchone()
    return _r(r)


# ── Usuarios ──────────────────────────────────────────────────────
def registrar_proveedor(razon_social, nit, nombre, email, password):
    """Crea empresa, usuario (rol proveedor) y su postulación en borrador, todo o nada.
    Devuelve (usuario_id, None) o (None, motivo) con motivo 'nit' o 'email'."""
    with closing(get_db()) as conn:
        try:
            with conn:
                if conn.execute("SELECT 1 FROM empresas WHERE nit = ?", (nit,)).fetchone():
                    return None, "nit"
                if conn.execute("SELECT 1 FROM usuarios WHERE email = ?", (email,)).fetchone():
                    return None, "email"
                emp = conn.execute("INSERT INTO empresas (nombre, nit) VALUES (?, ?)",
                                   (razon_social, nit)).lastrowid
                uid = conn.execute(
                    "INSERT INTO usuarios (empresa_id, nombre, email, password_hash, role) "
                    "VALUES (?, ?, ?, ?, 'proveedor')",
                    (emp, nombre, email, generate_password_hash(password))).lastrowid
                conn.execute("INSERT INTO postulaciones (empresa_id, usuario_id, datos) VALUES (?, ?, ?)",
                             (emp, uid, json.dumps({"razon_social": razon_social, "nit": nit})))
                return uid, None
        except sqlite3.IntegrityError as e:
            # Carrera entre dos registros simultáneos con el mismo NIT o correo
            return None, ("nit" if "empresas.nit" in str(e) else "email")


def _postulacion(r):
    if not r:
        return None
    d = dict(r)
    # SQLite guarda CURRENT_TIMESTAMP en UTC: se entrega como ISO 8601 con zona
    for k in ("created_at", "updated_at", "enviada_at"):
        v = d.get(k)
        if v is not None and not isinstance(v, str):
            d[k] = v.strftime("%Y-%m-%dT%H:%M:%SZ")
        elif isinstance(v, str) and v:
            d[k] = v.replace(" ", "T")[:19] + "Z"
    d["datos"] = json.loads(d.get("datos") or "{}")
    d["documentos"] = json.loads(d.get("documentos") or "{}")
    d["representantes"] = json.loads(d.get("representantes") or "[]")
    d["jobs_anteriores"] = json.loads(d.get("jobs_anteriores") or "[]")
    return d


def get_postulacion(empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM postulaciones WHERE empresa_id = ?", (empresa_id,)).fetchone()
    return _postulacion(r)


def guardar_postulacion(empresa_id, datos, representantes):
    """Guarda el borrador. Una postulación enviada ya no cambia (devuelve False)."""
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            "UPDATE postulaciones SET datos = ?, representantes = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE empresa_id = ? AND estado = 'borrador'",
            (json.dumps(datos, ensure_ascii=False), json.dumps(representantes, ensure_ascii=False),
             empresa_id))
        return c.rowcount == 1


def guardar_documento_postulacion(empresa_id, tipo, info):
    """Registra (o reemplaza) el RUT o la Cámara de Comercio de una postulación en borrador."""
    with closing(get_db()) as conn, conn:
        r = conn.execute("SELECT documentos FROM postulaciones WHERE empresa_id = ? AND estado = 'borrador'",
                         (empresa_id,)).fetchone()
        if not r:
            return False
        docs = json.loads(r["documentos"] or "{}")
        docs[tipo] = info
        conn.execute("UPDATE postulaciones SET documentos = ?, updated_at = CURRENT_TIMESTAMP "
                     "WHERE empresa_id = ? AND estado = 'borrador'",
                     (json.dumps(docs, ensure_ascii=False), empresa_id))
        return True


def get_documento(documento_id, empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM documentos WHERE id = ? AND empresa_id = ?",
                         (documento_id, empresa_id)).fetchone()
    return _r(r)


def reservar_envio_postulacion(empresa_id):
    """Marca 'enviando' antes de lanzar la consulta; solo una petición lo logra."""
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            "UPDATE postulaciones SET estado = 'enviando', updated_at = CURRENT_TIMESTAMP "
            "WHERE empresa_id = ? AND estado = 'borrador'", (empresa_id,))
        return c.rowcount == 1


def completar_envio_postulacion(empresa_id, job_id):
    with closing(get_db()) as conn, conn:
        conn.execute(
            "UPDATE postulaciones SET estado = 'enviada', job_id = ?, enviada_at = CURRENT_TIMESTAMP, "
            "updated_at = CURRENT_TIMESTAMP WHERE empresa_id = ?", (job_id, empresa_id))


def actualizar_job_postulacion(old_job_id: str, new_job_id: str) -> bool:
    """Actualiza el job_id activo de una postulación al reintentar fuentes fallidas."""
    if not old_job_id or not new_job_id:
        return False
    with closing(get_db()) as conn, conn:
        cur = conn.execute(
            "UPDATE postulaciones SET job_id = ?, updated_at = CURRENT_TIMESTAMP WHERE job_id = ?",
            (new_job_id, old_job_id),
        )
        return cur.rowcount > 0


def revertir_envio_postulacion(empresa_id):
    with closing(get_db()) as conn, conn:
        conn.execute("UPDATE postulaciones SET estado = 'borrador' WHERE empresa_id = ? AND estado = 'enviando'",
                     (empresa_id,))


def reabrir_postulacion(empresa_id):
    """Enviada → borrador, para corregir y reenviar tras una verificación fallida. El job
    anterior queda en `jobs_anteriores` para que el equipo de cumplimiento lo siga viendo."""
    with get_db() as conn:
        fila = conn.execute("SELECT job_id, jobs_anteriores FROM postulaciones "
                            "WHERE empresa_id = ? AND estado = 'enviada'", (empresa_id,)).fetchone()
        if not fila:
            return False
        anteriores = json.loads(fila["jobs_anteriores"] or "[]") + ([fila["job_id"]] if fila["job_id"] else [])
        c = conn.execute(
            "UPDATE postulaciones SET estado = 'borrador', job_id = NULL, enviada_at = NULL, "
            "jobs_anteriores = ?, updated_at = CURRENT_TIMESTAMP WHERE empresa_id = ? AND estado = 'enviada'",
            (json.dumps(anteriores), empresa_id))
        return c.rowcount == 1


def listar_postulaciones():
    with closing(get_db()) as conn:
        rows = conn.execute(
            """SELECT p.*, e.nombre AS empresa_nombre, e.nit AS empresa_nit,
                      u.nombre AS contacto_nombre, u.email AS contacto_email
               FROM postulaciones p JOIN empresas e ON e.id = p.empresa_id
               JOIN usuarios u ON u.id = p.usuario_id
               ORDER BY COALESCE(p.enviada_at, p.created_at) DESC""").fetchall()
    return [_postulacion(r) for r in rows]


def crear_usuario(empresa_id, nombre, email, password, role='user'):
    with closing(get_db()) as conn, conn:
        try:
            c = conn.execute(
                "INSERT INTO usuarios (empresa_id, nombre, email, password_hash, role) VALUES (?, ?, ?, ?, ?)",
                (empresa_id, nombre, email, generate_password_hash(password), role)
            )
            return c.lastrowid
        except sqlite3.IntegrityError:
            return None


def verificar_login(email, password):
    with closing(get_db()) as conn:
        u = conn.execute(
            "SELECT * FROM usuarios WHERE email = ? AND activo = 1", (email,)
        ).fetchone()
    # Calcular el hash aunque el usuario no exista: si no, el tiempo de respuesta
    # revela qué correos están registrados.
    ok = check_password_hash(u['password_hash'] if u else _HASH_FALSO, password)
    if u and ok:
        return dict(u)
    return None


_HASH_FALSO = generate_password_hash("contraseña-inexistente-para-igualar-tiempos")


def usar_nonce_sso(nonce, exp):
    """Registra la llave de inicio de sesión; False si ya se había usado."""
    import time as _time
    with closing(get_db()) as conn, conn:
        conn.execute("DELETE FROM sso_nonces WHERE exp < ?", (int(_time.time()) - 300,))
        try:
            conn.execute("INSERT INTO sso_nonces (nonce, exp) VALUES (?, ?)", (nonce, int(exp)))
            return True
        except sqlite3.IntegrityError:
            return False


def usuario_sso_erp(erp_ref, empresa_id, nombre):
    """Usuario de Forseti para un usuario del ERP (lo crea la primera vez).
    Correo interno y contraseña aleatoria: solo puede entrar por el ERP."""
    import secrets
    with closing(get_db()) as conn:
        u = conn.execute("SELECT * FROM usuarios WHERE erp_ref=?", (erp_ref,)).fetchone()
    if u is None:
        correo = f"{erp_ref.replace(':', '-')}@erp.cumplimientopro.local"
        uid = crear_usuario(empresa_id, nombre, correo, secrets.token_urlsafe(32), role="user")
        if uid is None:
            return None
        with closing(get_db()) as conn, conn:
            conn.execute("UPDATE usuarios SET erp_ref=? WHERE id=?", (erp_ref, uid))
    elif u["nombre"] != nombre:
        with closing(get_db()) as conn, conn:
            conn.execute("UPDATE usuarios SET nombre=? WHERE id=?", (nombre, u["id"]))
    with closing(get_db()) as conn:
        u = conn.execute("SELECT * FROM usuarios WHERE erp_ref=?", (erp_ref,)).fetchone()
    return _r(u)


def invalidar_sesiones(user_id):
    with closing(get_db()) as conn, conn:
        conn.execute("UPDATE usuarios SET session_version = IFNULL(session_version, 0) + 1 WHERE id=?",
                     (user_id,))


def get_usuario(user_id):
    with closing(get_db()) as conn:
        u = conn.execute("SELECT * FROM usuarios WHERE id = ?", (user_id,)).fetchone()
    return _r(u)


# ── Contrapartes ──────────────────────────────────────────────────
def crear_contraparte(empresa_id, nombre, tipo_contraparte='cliente', tipo_persona='natural',
                      origen='nacional', numero_documento=None, tipo_documento='CC',
                      fecha_expedicion=None, nit=None, datos_extra=None):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            """INSERT INTO contrapartes
               (empresa_id, nombre, tipo_contraparte, tipo_persona, origen,
                numero_documento, tipo_documento, fecha_expedicion, nit, datos_extra)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (empresa_id, nombre, tipo_contraparte, tipo_persona, origen,
             numero_documento, tipo_documento, fecha_expedicion, nit,
             json.dumps(datos_extra or {}))
        )
        return c.lastrowid


def get_contrapartes(empresa_id, tipo=None):
    with closing(get_db()) as conn:
        if tipo:
            rows = conn.execute(
                "SELECT * FROM contrapartes WHERE empresa_id=? AND tipo_contraparte=? ORDER BY nombre",
                (empresa_id, tipo)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM contrapartes WHERE empresa_id=? ORDER BY nombre", (empresa_id,)
            ).fetchall()
    return [dict(r) for r in rows]


def get_contraparte(contraparte_id, empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute(
            "SELECT * FROM contrapartes WHERE id=? AND empresa_id=?", (contraparte_id, empresa_id)
        ).fetchone()
    return _r(r)


def update_contraparte(contraparte_id, empresa_id, **fields):
    allowed = {'nombre', 'tipo_contraparte', 'tipo_persona', 'origen', 'numero_documento',
               'tipo_documento', 'fecha_expedicion', 'nit', 'datos_extra'}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    sets = ", ".join(f"{k}=?" for k in updates)
    with closing(get_db()) as conn, conn:
        conn.execute(
            f"UPDATE contrapartes SET {sets} WHERE id=? AND empresa_id=?",
            list(updates.values()) + [contraparte_id, empresa_id]
        )


def delete_contraparte(contraparte_id, empresa_id):
    """Elimina una contraparte y todos sus registros dependientes.
    Usa defer_foreign_keys para que el orden de borrado no importe — todas
    las verificaciones de FK se evalúan al COMMIT, no por sentencia."""
    with closing(get_db()) as conn, conn:
        # Diferir verificación de FKs hasta el commit
        conn.execute("PRAGMA defer_foreign_keys = ON")

        # 1) Borrar mensajes de las consultas asociadas
        consulta_ids = [r["id"] for r in conn.execute(
            "SELECT id FROM consultas WHERE contraparte_id=? AND empresa_id=?",
            (contraparte_id, empresa_id)
        ).fetchall()]
        for cid in consulta_ids:
            conn.execute("DELETE FROM mensajes WHERE consulta_id=?", (cid,))

        # 2) Borrar consultas
        conn.execute(
            "DELETE FROM consultas WHERE contraparte_id=? AND empresa_id=?",
            (contraparte_id, empresa_id)
        )

        # 3) Borrar documentos
        conn.execute(
            "DELETE FROM documentos WHERE contraparte_id=? AND empresa_id=?",
            (contraparte_id, empresa_id)
        )

        # 4) Finalmente borrar la contraparte
        conn.execute(
            "DELETE FROM contrapartes WHERE id=? AND empresa_id=?", (contraparte_id, empresa_id)
        )


# ── Consultas ──────────────────────────────────────────────────────
def crear_consulta(usuario_id, empresa_id, contraparte_id=None, titulo=None, listas=None):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            """INSERT INTO consultas (usuario_id, empresa_id, contraparte_id, titulo, listas_seleccionadas)
               VALUES (?, ?, ?, ?, ?)""",
            (usuario_id, empresa_id, contraparte_id, titulo, json.dumps(listas or []))
        )
        return c.lastrowid


def get_consultas(empresa_id, limite=60):
    with closing(get_db()) as conn:
        rows = conn.execute(
            """SELECT c.*, cp.nombre AS contraparte_nombre, cp.tipo_contraparte, cp.origen,
                      (SELECT COUNT(*) FROM mensajes m
                        WHERE m.consulta_id = c.id AND m.rol = 'user'
                          AND json_extract(m.metadata, '$.listas') IS NOT NULL) AS analisis
               FROM consultas c
               LEFT JOIN contrapartes cp ON c.contraparte_id = cp.id AND cp.empresa_id = c.empresa_id
               WHERE c.empresa_id=?
               ORDER BY c.updated_at DESC LIMIT ?""",
            (empresa_id, limite)
        ).fetchall()
    return [dict(r) for r in rows]


def get_consulta(consulta_id, empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute(
            "SELECT * FROM consultas WHERE id=? AND empresa_id=?", (consulta_id, empresa_id)
        ).fetchone()
    return _r(r)


def _touch_consulta(consulta_id):
    with closing(get_db()) as conn, conn:
        conn.execute(
            "UPDATE consultas SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (consulta_id,)
        )


def delete_consulta(consulta_id, empresa_id):
    with closing(get_db()) as conn, conn:
        conn.execute("DELETE FROM mensajes WHERE consulta_id=?", (consulta_id,))
        conn.execute(
            "DELETE FROM consultas WHERE id=? AND empresa_id=?", (consulta_id, empresa_id)
        )


# ── Mensajes ──────────────────────────────────────────────────────
def agregar_mensaje(consulta_id, rol, contenido, metadata=None):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            "INSERT INTO mensajes (consulta_id, rol, contenido, metadata) VALUES (?, ?, ?, ?)",
            (consulta_id, rol, contenido, json.dumps(metadata or {}))
        )
        msg_id = c.lastrowid
    _touch_consulta(consulta_id)
    return msg_id


def get_mensajes(consulta_id):
    with closing(get_db()) as conn:
        rows = conn.execute(
            "SELECT * FROM mensajes WHERE consulta_id=? ORDER BY created_at", (consulta_id,)
        ).fetchall()
    return [dict(r) for r in rows]


# ── Documentos ────────────────────────────────────────────────────
def guardar_documento(empresa_id, nombre_archivo, tipo, ruta,
                      consulta_id=None, contraparte_id=None, datos_extraidos=None):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            """INSERT INTO documentos
               (empresa_id, nombre_archivo, tipo, ruta, consulta_id, contraparte_id, datos_extraidos)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (empresa_id, nombre_archivo, tipo, ruta,
             consulta_id, contraparte_id, json.dumps(datos_extraidos or {}))
        )
        return c.lastrowid


# ── Planes ────────────────────────────────────────────────────────
def get_planes(solo_activos=True):
    with closing(get_db()) as conn:
        if solo_activos:
            rows = conn.execute("SELECT * FROM planes WHERE activo=1 ORDER BY orden").fetchall()
        else:
            rows = conn.execute("SELECT * FROM planes ORDER BY orden").fetchall()
    return [dict(r) for r in rows]


def get_plan(plan_id):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM planes WHERE id=?", (plan_id,)).fetchone()
    return _r(r)


def crear_plan(nombre, precio, consultas_incluidas, costo_adicional, vigencia_meses,
               capturas=1, masivas=0, descarga=0, usuarios_ilimitados=0, max_usuarios=2,
               soporte="estandar", orden=99):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            """INSERT INTO planes (nombre, precio, consultas_incluidas,
               costo_consulta_adicional, vigencia_meses, capturas,
               consultas_masivas, descarga_repositorio, usuarios_ilimitados,
               max_usuarios, soporte, orden) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (nombre, precio, consultas_incluidas, costo_adicional, vigencia_meses,
             capturas, masivas, descarga, usuarios_ilimitados, max_usuarios, soporte, orden)
        )
        return c.lastrowid


def update_plan(plan_id, **fields):
    allowed = {'nombre', 'precio', 'consultas_incluidas', 'costo_consulta_adicional',
               'vigencia_meses', 'capturas', 'consultas_masivas', 'descarga_repositorio',
               'usuarios_ilimitados', 'max_usuarios', 'soporte', 'activo', 'orden'}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    sets = ", ".join(f"{k}=?" for k in updates)
    with closing(get_db()) as conn, conn:
        conn.execute(f"UPDATE planes SET {sets} WHERE id=?",
                     list(updates.values()) + [plan_id])


# ── Suscripciones ─────────────────────────────────────────────────
def get_suscripcion_activa(empresa_id):
    with closing(get_db()) as conn:
        r = conn.execute(
            """SELECT s.*, p.nombre AS plan_nombre, p.consultas_incluidas, p.precio,
                      p.costo_consulta_adicional
               FROM suscripciones s JOIN planes p ON s.plan_id = p.id
               WHERE s.empresa_id=? AND s.estado='activa'
                 AND (s.fecha_fin IS NULL OR s.fecha_fin >= date('now', 'localtime'))
               ORDER BY s.created_at DESC LIMIT 1""",
            (empresa_id,)
        ).fetchone()
    return _r(r)


def get_suscripciones(empresa_id=None):
    with closing(get_db()) as conn:
        if empresa_id:
            rows = conn.execute(
                """SELECT s.*, p.nombre AS plan_nombre, p.precio AS plan_precio,
                          e.nombre AS empresa_nombre, e.nit AS empresa_nit
                   FROM suscripciones s
                   JOIN planes p ON s.plan_id = p.id
                   JOIN empresas e ON s.empresa_id = e.id
                   WHERE s.empresa_id=? ORDER BY s.created_at DESC""",
                (empresa_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT s.*, p.nombre AS plan_nombre, p.precio AS plan_precio,
                          e.nombre AS empresa_nombre, e.nit AS empresa_nit
                   FROM suscripciones s
                   JOIN planes p ON s.plan_id = p.id
                   JOIN empresas e ON s.empresa_id = e.id
                   ORDER BY s.created_at DESC"""
            ).fetchall()
    return [dict(r) for r in rows]


def crear_suscripcion(empresa_id, plan_id, fecha_inicio, fecha_fin,
                      wompi_referencia=None, notas=""):
    # Desactivar suscripciones anteriores
    with closing(get_db()) as conn, conn:
        conn.execute(
            "UPDATE suscripciones SET estado='reemplazada' WHERE empresa_id=? AND estado='activa'",
            (empresa_id,)
        )
        c = conn.execute(
            """INSERT INTO suscripciones (empresa_id, plan_id, estado, fecha_inicio, fecha_fin,
               wompi_referencia, notas) VALUES (?,?,?,?,?,?,?)""",
            (empresa_id, plan_id, "activa", fecha_inicio, fecha_fin, wompi_referencia, notas)
        )
        return c.lastrowid


def update_suscripcion(sub_id, **fields):
    allowed = {'estado', 'consultas_usadas', 'consultas_adicionales', 'wompi_referencia', 'notas'}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    sets = ", ".join(f"{k}=?" for k in updates)
    with closing(get_db()) as conn, conn:
        conn.execute(f"UPDATE suscripciones SET {sets} WHERE id=?",
                     list(updates.values()) + [sub_id])


def incrementar_consultas(empresa_id, cantidad=1):
    """Incrementa el contador de consultas usadas de forma atómica.
    Retorna True solo si el UPDATE descontó cupo (evita race conditions
    cuando dos requests concurrentes intentan consumir el mismo cupo).
    Nota: consultas_incluidas vive en `planes`, por eso necesita el subquery."""
    sub = get_suscripcion_activa(empresa_id)
    if not sub:
        return False
    with closing(get_db()) as conn, conn:
        cursor = conn.execute(
            """UPDATE suscripciones
               SET consultas_usadas = consultas_usadas + ?
               WHERE id = ?
                 AND consultas_usadas + ?
                     <= (SELECT consultas_incluidas FROM planes WHERE planes.id = suscripciones.plan_id)
                        + IFNULL(consultas_adicionales, 0)""",
            (cantidad, sub["id"], cantidad)
        )
        return cursor.rowcount > 0


def get_consultas_disponibles(empresa_id):
    sub = get_suscripcion_activa(empresa_id)
    if not sub:
        return {"tiene_plan": False, "usadas": 0, "total": 0, "disponibles": 0}
    total = sub["consultas_incluidas"] + sub.get("consultas_adicionales", 0)
    usadas = sub["consultas_usadas"]
    return {
        "tiene_plan": True,
        "plan_nombre": sub.get("plan_nombre", ""),
        "plan_id": sub.get("plan_id"),
        "usadas": usadas,
        "total": total,
        "disponibles": max(0, total - usadas),
        "consultas_adicionales": sub.get("consultas_adicionales", 0),
        "costo_consulta_adicional": sub.get("costo_consulta_adicional", 0),
        "suscripcion_id": sub["id"],
        "fecha_fin": sub["fecha_fin"],
    }


def agregar_consultas_adicionales(suscripcion_id, cantidad):
    """Agrega consultas adicionales (recarga) a una suscripción activa."""
    with closing(get_db()) as conn, conn:
        conn.execute(
            "UPDATE suscripciones SET consultas_adicionales = consultas_adicionales + ? WHERE id=? AND estado='activa'",
            (cantidad, suscripcion_id)
        )


# ── Pagos ─────────────────────────────────────────────────────────
def crear_pago(empresa_id, monto, tipo="suscripcion", concepto="",
               wompi_referencia=None, suscripcion_id=None, plan_id=None, cantidad=None):
    with closing(get_db()) as conn, conn:
        c = conn.execute(
            """INSERT INTO pagos (empresa_id, suscripcion_id, tipo, monto, estado,
               wompi_referencia, concepto, plan_id, cantidad) VALUES (?,?,?,?,?,?,?,?,?)""",
            (empresa_id, suscripcion_id, tipo, monto, "pendiente", wompi_referencia, concepto,
             plan_id, cantidad)
        )
        return c.lastrowid


def set_pago_link(wompi_referencia, wompi_link_id):
    with closing(get_db()) as conn, conn:
        conn.execute("UPDATE pagos SET wompi_link_id=? WHERE wompi_referencia=?",
                     (wompi_link_id, wompi_referencia))


_ESTADOS_WOMPI = {"APPROVED": "aprobado", "DECLINED": "rechazado",
                  "VOIDED": "anulado", "ERROR": "error", "PENDING": "pendiente"}


def registrar_transaccion_wompi(pago_id, wompi_transaction_id, wompi_status, datos_wompi=None):
    """Guarda el estado de una transacción de Wompi ya validada contra el pago.

    Si viene APPROVED y el pago aún no estaba aprobado, lo aprueba y acredita lo
    comprado en la MISMA transacción SQLite, así un pago acredita una sola vez
    aunque lleguen a la vez el webhook y la verificación del navegador.
    Devuelve (estado, acreditado).
    """
    from dateutil.relativedelta import relativedelta

    estado = _ESTADOS_WOMPI.get(wompi_status, "pendiente")
    with closing(get_db()) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            pago = conn.execute("SELECT * FROM pagos WHERE id=?", (pago_id,)).fetchone()
            if pago is None:
                conn.rollback()
                return None, False
            if pago["estado"] == "aprobado":
                conn.rollback()
                return "aprobado", False  # ya procesado antes: no acreditar de nuevo
            conn.execute(
                """UPDATE pagos SET wompi_transaction_id=?, wompi_status=?, estado=?,
                   datos_wompi=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (wompi_transaction_id, wompi_status, estado, json.dumps(datos_wompi or {}), pago_id)
            )
            acreditado = False
            if estado == "aprobado":
                activa = conn.execute(
                    """SELECT s.*, p.consultas_incluidas FROM suscripciones s
                       JOIN planes p ON s.plan_id = p.id
                       WHERE s.empresa_id=? AND s.estado='activa'
                         AND (s.fecha_fin IS NULL OR s.fecha_fin >= date('now', 'localtime'))
                       ORDER BY s.created_at DESC LIMIT 1""",
                    (pago["empresa_id"],)
                ).fetchone()
                if pago["tipo"] == "recarga":
                    # A la suscripción activa de la empresa (la del pago pudo ser reemplazada)
                    if activa and pago["cantidad"]:
                        conn.execute(
                            "UPDATE suscripciones SET consultas_adicionales = consultas_adicionales + ? WHERE id=?",
                            (pago["cantidad"], activa["id"])
                        )
                        acreditado = True
                else:
                    plan = conn.execute("SELECT * FROM planes WHERE id=?", (pago["plan_id"],)).fetchone()
                    if plan:
                        # Lo que quedaba sin usar del plan anterior se pasa al nuevo
                        saldo = 0
                        if activa:
                            saldo = max(0, activa["consultas_incluidas"]
                                        + (activa["consultas_adicionales"] or 0)
                                        - (activa["consultas_usadas"] or 0))
                            conn.execute("UPDATE suscripciones SET estado='reemplazada' WHERE id=?",
                                         (activa["id"],))
                        hoy = datetime.now()
                        fin = hoy + relativedelta(months=plan["vigencia_meses"])
                        c = conn.execute(
                            """INSERT INTO suscripciones (empresa_id, plan_id, estado, fecha_inicio,
                               fecha_fin, consultas_adicionales, wompi_referencia, notas)
                               VALUES (?,?,?,?,?,?,?,?)""",
                            (pago["empresa_id"], plan["id"], "activa", hoy.strftime("%Y-%m-%d"),
                             fin.strftime("%Y-%m-%d"), saldo, pago["wompi_referencia"],
                             f"Pago Wompi #{wompi_transaction_id}"
                             + (f" (+{saldo} consultas del plan anterior)" if saldo else ""))
                        )
                        conn.execute("UPDATE pagos SET suscripcion_id=? WHERE id=?", (c.lastrowid, pago_id))
                        acreditado = True
            conn.commit()
            return estado, acreditado
        except Exception:
            conn.rollback()
            raise


def get_pago_by_referencia(referencia):
    with closing(get_db()) as conn:
        r = conn.execute("SELECT * FROM pagos WHERE wompi_referencia=?", (referencia,)).fetchone()
    return _r(r)


def get_pago_para_transaccion(referencia, payment_link_id):
    """Pago al que corresponde una transacción: por nuestra referencia (widget)
    o por el link de pago que creamos (los links generan su propia referencia)."""
    with closing(get_db()) as conn:
        r = conn.execute(
            """SELECT * FROM pagos WHERE wompi_referencia=?
               OR (wompi_link_id IS NOT NULL AND wompi_link_id != '' AND wompi_link_id=?)""",
            (referencia or "", payment_link_id or "")
        ).fetchone()
    return _r(r)


def get_pagos(empresa_id=None, limit=50):
    with closing(get_db()) as conn:
        if empresa_id:
            rows = conn.execute(
                """SELECT p.*, e.nombre AS empresa_nombre
                   FROM pagos p JOIN empresas e ON p.empresa_id = e.id
                   WHERE p.empresa_id=? ORDER BY p.created_at DESC LIMIT ?""",
                (empresa_id, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT p.*, e.nombre AS empresa_nombre
                   FROM pagos p JOIN empresas e ON p.empresa_id = e.id
                   ORDER BY p.created_at DESC LIMIT ?""",
                (limit,)
            ).fetchall()
    return [dict(r) for r in rows]


# ── Admin helpers ─────────────────────────────────────────────────
def get_all_empresas_con_suscripcion():
    with closing(get_db()) as conn:
        rows = conn.execute(
            """SELECT e.*, s.id AS sub_id, s.estado AS sub_estado,
                      p.nombre AS plan_nombre, s.consultas_usadas,
                      p.consultas_incluidas, s.consultas_adicionales,
                      s.fecha_inicio, s.fecha_fin
               FROM empresas e
               LEFT JOIN suscripciones s ON e.id = s.empresa_id AND s.estado = 'activa'
               LEFT JOIN planes p ON s.plan_id = p.id
               ORDER BY e.nombre"""
        ).fetchall()
    return [dict(r) for r in rows]


def get_usuarios_empresa(empresa_id):
    with closing(get_db()) as conn:
        rows = conn.execute(
            "SELECT id, nombre, email, role, activo, created_at FROM usuarios WHERE empresa_id=? ORDER BY nombre",
            (empresa_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_all_usuarios():
    with closing(get_db()) as conn:
        rows = conn.execute(
            """SELECT u.id, u.nombre, u.email, u.role, u.activo, u.created_at,
                      e.nombre AS empresa_nombre, e.nit AS empresa_nit, e.id AS empresa_id
               FROM usuarios u JOIN empresas e ON u.empresa_id = e.id
               ORDER BY e.nombre, u.nombre"""
        ).fetchall()
    return [dict(r) for r in rows]
