"""
CumplimientoPRO — Plataforma web de cumplimiento
Flask app principal
"""
import os
import re
import sqlite3
import uuid
from pathlib import Path
from functools import wraps
from datetime import datetime, timedelta, timezone

from flask import (Flask, session, redirect, url_for, request,
                   jsonify, render_template, make_response)
from markupsafe import Markup

import database as db
import buscadores as bus
import extractor as ext

app = Flask(__name__)

# ── ProxyFix: detrás de nginx, leer la IP real del cliente desde X-Forwarded-For ──
# Sin esto, request.remote_addr es la IP interna del proxy (172.18.0.1) y el
# rate-limit se aplica GLOBALMENTE a todos los usuarios (causa 429 en cascada).
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)

# Secret key obligatoria (sin fallback inseguro)
_cumpi_secret = os.environ.get("CUMPI_SECRET", "")
if not _cumpi_secret or len(_cumpi_secret) < 16:
    raise RuntimeError(
        "CUMPI_SECRET debe estar definido en el entorno y tener al menos 16 caracteres. "
        "Genera uno con: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
    )
app.secret_key = _cumpi_secret

# Cookies de sesión seguras
from datetime import timedelta
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV", "production") == "production",
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=20 * 1024 * 1024,  # 20 MB por upload
)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0  # No cache for static files


# ── Filtro Jinja para formato de moneda seguro ────────────────────
# Maneja None, strings, y valores no numéricos sin reventar el render.
# (El filtro default(0) de Jinja NO reemplaza None, solo undefined, por eso
#  "{:,.0f}".format(None) lanzaba TypeError y rompía todo el reporte.)
@app.template_filter("money")
def _money(value):
    if value is None or value == "":
        return "0"
    try:
        return "{:,.0f}".format(float(value))
    except (ValueError, TypeError):
        return "0"


@app.template_filter("f")
def _safe_float(value, default=0.0):
    """Float seguro para comparaciones y formato (None/str inválido → default)."""
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default

# ── CSRF protection (Flask-WTF) ────────────────────────────────────
# Estrategia: CSRFProtect importado pero NO valida automáticamente.
# La protección real contra CSRF en este SPA está dada por:
#   1) SESSION_COOKIE_SAMESITE=Lax (cookie no se envía en POST cross-origin)
#   2) Validación Origin/Referer en /api/* (ver _verify_origin_for_state_changing)
#   3) Para formularios HTML tradicionales se puede usar @csrf.protect explícito
try:
    from flask_wtf.csrf import CSRFProtect
    app.config["WTF_CSRF_CHECK_DEFAULT"] = False  # no auto-aplicar a todos
    csrf = CSRFProtect(app)
except ImportError:
    print("[WARN] flask-wtf no instalado, CSRF deshabilitado", flush=True)
    csrf = None


# ── Origin/Referer check (defensa contra CSRF en APIs JSON) ───────
TRUSTED_ORIGINS = set(filter(None, os.environ.get(
    "TRUSTED_ORIGINS",
    "https://cumplimientopro.controlrisk.net"
).split(",")))


@app.before_request
def _verify_origin_for_state_changing():
    """Para requests POST/PUT/DELETE en /api/*, valida que el Origin/Referer
    pertenezca a nuestros dominios. Protege contra CSRF cuando el cliente
    es un browser de otro origen (la cookie viaja, pero el Origin no coincide)."""
    if request.method not in ("POST", "PUT", "DELETE", "PATCH"):
        return
    if not request.path.startswith("/api/"):
        return
    # Webhooks externos están en /wompi/*, no en /api/*, así que están a salvo aquí.
    origin = request.headers.get("Origin") or ""
    referer = request.headers.get("Referer") or ""

    def _is_trusted(url):
        # Comparar el origen exacto: startswith dejaba pasar "https://dominio.evil.com"
        from urllib.parse import urlsplit
        try:
            u = urlsplit(url)
        except ValueError:
            return False
        return f"{u.scheme}://{u.netloc}" in TRUSTED_ORIGINS

    # Si ambos headers existen y NO pertenecen a un origen confiable, rechazar.
    if origin and not _is_trusted(origin):
        return jsonify({"error": "Origen no autorizado"}), 403
    if not origin and referer and not _is_trusted(referer):
        return jsonify({"error": "Referer no autorizado"}), 403
    # Si no hay ni Origin ni Referer, permitimos (curl/CLI legítimo) — la
    # autenticación de sesión sigue protegiendo el endpoint.

# ── Rate limiting ──────────────────────────────────────────────────
try:
    from flask_limiter import Limiter
    from flask_limiter.util import get_remote_address
    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        default_limits=["600 per hour"],
        storage_uri="memory://",
    )
except ImportError:
    print("[WARN] flask-limiter no instalado, rate-limit deshabilitado", flush=True)
    limiter = None


def _error_json_o_texto(msg, code):
    # El frontend hace fetch + res.json(): una página HTML de error lo rompía
    if request.path.startswith("/api/") or request.is_json or request.path in ("/login", "/register"):
        return jsonify({"error": msg}), code
    return msg, code


@app.errorhandler(429)
def _demasiadas_solicitudes(e):
    return _error_json_o_texto("Demasiadas solicitudes. Espera un momento e intenta de nuevo.", 429)


@app.errorhandler(413)
def _archivo_grande(e):
    return _error_json_o_texto("Archivo demasiado grande (máximo 20 MB).", 413)


def rate_limit(rule):
    """Decorador defensivo: aplica rate-limit si está disponible, si no es no-op."""
    def decorator(f):
        if limiter:
            return limiter.limit(rule)(f)
        return f
    return decorator


def rate_limit_exempt(f):
    """Exime una ruta del rate-limit (p.ej. polling de estado de jobs)."""
    if limiter:
        return limiter.exempt(f)
    return f


# ── Cabeceras de seguridad (defense-in-depth además de nginx) ─────
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    # 'unsafe-inline' sigue siendo necesario por los <script> y estilos en línea de las plantillas
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://checkout.wompi.co https://*.wompi.co; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https:; font-src 'self' data:; "
        "connect-src 'self' https://*.wompi.co; "
        "frame-src https://checkout.wompi.co https://*.wompi.co; "
        "form-action 'self' https://checkout.wompi.co; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}
# Orígenes que pueden mostrar la app dentro de un iframe (módulo del ERP), separados por espacio.
FRAME_ANCESTORS = " ".join(o for o in os.environ.get("FRAME_ANCESTORS", "").split() if o.startswith("https://"))
if FRAME_ANCESTORS:
    SECURITY_HEADERS["Content-Security-Policy"] = SECURITY_HEADERS["Content-Security-Policy"].replace(
        "frame-ancestors 'none'", f"frame-ancestors 'self' {FRAME_ANCESTORS}")
    SECURITY_HEADERS.pop("X-Frame-Options")  # no admite lista de orígenes; la CSP lo reemplaza


@app.after_request
def _no_cache_static(response):
    """Fuerza no-cache en JS/CSS y agrega security headers."""
    if request.path.startswith("/static/") and request.path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    for h, v in SECURITY_HEADERS.items():
        response.headers.setdefault(h, v)
    if request.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.before_request
def _proteger_capturas():
    """Las capturas son certificados de antecedentes (datos sensibles, Ley 1581):
    solo para usuarios con sesión válida de la empresa que hizo la consulta."""
    if not request.path.startswith("/static/screenshots/"):
        return None
    usuario, empresa = get_current_user()
    if (not usuario or not usuario.get("activo")
            or session.get("sv", 0) != (usuario.get("session_version") or 0)):
        return "No autorizado", 401
    if usuario.get("email", "").lower() in SUPERADMIN_EMAILS:
        return None
    nombre = request.path.rsplit("/", 1)[-1]
    if not db.captura_es_de_empresa(nombre, empresa["id"]):
        return "No encontrado", 404
    return None


UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".pdf"}


# ── Inicialización ────────────────────────────────────────────────
db.init_db()

# Recuperar jobs huérfanos: si el worker reinició mientras una consulta corría,
# ese job quedó en 'running' sin thread y el frontend lo pollearía para siempre.
# Marcarlos como 'error' al arrancar para que el polling detecte el fin.
try:
    _huerfanos = db.marcar_jobs_huerfanos_como_error()
    if _huerfanos:
        print(f"[init] {_huerfanos} job(s) huérfano(s) marcados como error al arrancar", flush=True)
except Exception as _e:
    print(f"[init] No se pudo recuperar jobs huérfanos: {_e}", flush=True)


def _icij_background_loader():
    """
    Al arrancar, en segundo plano: prepara los índices de las listas descargadas
    (OFAC, ONU, BID, UE, DIAN) y carga ICIJ (~2-3 min, ~3 GB). Antes ICIJ se cargaba
    en la primera consulta y superaba el tiempo límite de esa consulta.
    Después revisa cada hora si algún archivo cambió y recarga solo lo cambiado.
    """
    import time as _time
    import sys as _sys
    _sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

    _time.sleep(5)
    bus.precargar_listas()
    try:
        import buscar_icij as _icij
        _icij.cargar_datos()
        print("[icij-bg] ✅ ICIJ precargado.", flush=True)
    except Exception as e:
        print(f"[icij-bg] ❌ Error precargando ICIJ: {e}", flush=True)

    while True:
        _time.sleep(3600)
        bus.precargar_listas()  # reconstruye solo si cambió la fecha de un archivo
        try:
            import buscar_icij as _icij
            if _icij.necesita_recarga():
                print("[icij-bg] 🔄 Archivos ICIJ actualizados: recargando...", flush=True)
                _icij.cargar_datos(forzar=True)
                print("[icij-bg] ✅ Recarga completa.", flush=True)
        except Exception as e:
            print(f"[icij-bg] ❌ Error en recarga: {e}", flush=True)


import threading as _threading
_threading.Thread(target=_icij_background_loader, daemon=True, name="icij-bg").start()


# ── Auth helpers ──────────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        # La cookie de sesión no basta: el usuario debe seguir activo y la sesión
        # no haber sido invalidada (cambio de contraseña, desactivación, logout).
        uid = session.get("user_id")
        u = db.get_usuario(uid) if uid else None
        if (not u or not u.get("activo")
                or session.get("sv", 0) != (u.get("session_version") or 0)):
            session.clear()
            if request.path.startswith("/api/"):
                return jsonify({"error": "No autenticado"}), 401
            return redirect(url_for("landing"))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    uid = session.get("user_id")
    if not uid:
        return None, None
    usuario = db.get_usuario(uid)
    if not usuario:
        return None, None
    empresa = db.get_empresa(usuario["empresa_id"])
    return usuario, empresa


# Correos con acceso de superadministrador (panel /admin), separados por coma.
SUPERADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("CUMPI_SUPERADMINS", "").split(",") if e.strip()}

# Modo libre (CUMPI_MODO_LIBRE=1): cualquier cuenta consulta y sube documentos sin plan
# y sin descontar cupo. Pensado para pruebas/demos; no da acceso al panel de administración.
MODO_LIBRE = os.environ.get("CUMPI_MODO_LIBRE", "").strip().lower() in ("1", "true", "si", "sí", "yes")

MAX_REPRESENTANTES = 10


def _to_int(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _job_es_de_empresa(job):
    """El job (y su reporte) solo lo ve la empresa que lo lanzó, o un superadmin."""
    usuario, empresa = get_current_user()
    if not usuario or not empresa:
        return False
    if usuario.get("email", "").lower() in SUPERADMIN_EMAILS:
        return True
    return (job.get("datos") or {}).get("empresa_id") == empresa["id"]


_DOCS_ALFANUMERICOS = {"PA", "CE", "PPT", "PEP"}
_CAMPOS_CONTRAPARTE = ("nombre", "numero_documento", "tipo_documento", "fecha_expedicion", "nit",
                       "origen", "tipo_persona", "estado", "tipo_empresa", "fecha_constitucion",
                       "objeto_social", "ciudad")
_CAMPOS_REPRESENTANTE = ("nombre", "cedula", "cargo", "fecha_expedicion", "tipo_documento")


def _normalizar_documento(doc, tipo):
    """'CC No 12.345.678' -> '12345678'. Solo letras/dígitos: el número termina
    en nombres de archivo y en URLs de las fuentes."""
    doc = str(doc or "").strip().upper()
    if not doc:
        return ""
    # Quitar rótulos que trae el OCR: "CC No 12.345.678", "PA Nº AB123", "NIT 900123456-7"
    doc = re.sub(r"^\s*(C\.?C\.?|C\.?E\.?|T\.?I\.?|P\.?A\.?|PPT|PEP|NIT)\b[\s.:]*", "", doc)
    doc = re.sub(r"^\s*(NO\.?|N[º°O]\.?|NUM(ERO)?\.?)\s*", "", doc)
    if tipo == "NIT" and "-" in doc:
        doc = doc.split("-")[0]  # sin dígito de verificación
    doc = re.sub(r"[^0-9A-Z]", "", doc) if tipo in _DOCS_ALFANUMERICOS else re.sub(r"\D", "", doc)
    if not re.fullmatch(r"[0-9A-Z]{3,20}", doc):
        raise ValueError("Número de documento inválido")
    return doc


def _normalizar_fecha(fecha):
    """Acepta DD/MM/AAAA o AAAA-MM-DD; devuelve DD/MM/AAAA (lo que piden las fuentes)."""
    fecha = str(fecha or "").strip()
    if not fecha:
        return ""
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", fecha)
    if m:
        fecha = f"{m[3]}/{m[2]}/{m[1]}"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", fecha)
    try:
        if not m:
            raise ValueError
        datetime(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        raise ValueError("Fecha inválida, usa el formato DD/MM/AAAA")
    return f"{int(m[1]):02d}/{int(m[2]):02d}/{m[3]}"


def _limpiar_datos_contraparte(d, representante=False):
    """Solo los campos que usan las búsquedas. Lo demás (p.ej. resultados
    'oficiales' inventados por el cliente) no entra al job ni al reporte."""
    campos = _CAMPOS_REPRESENTANTE if representante else _CAMPOS_CONTRAPARTE
    out = {k: str(d[k]).strip()[:300] for k in campos if d.get(k) not in (None, "")}
    tipo = out.get("tipo_documento", "CC").upper()
    if out.get("tipo_documento"):
        out["tipo_documento"] = tipo
    clave_doc = "cedula" if representante else "numero_documento"
    try:
        if clave_doc in out:
            out[clave_doc] = _normalizar_documento(out[clave_doc], tipo)
        if "fecha_expedicion" in out:
            out["fecha_expedicion"] = _normalizar_fecha(out["fecha_expedicion"])
    except ValueError:
        if not representante:
            raise
        # Datos de representantes vienen del OCR: si están mal, se omiten
        # (las fuentes que los necesitan saldrán como no consultadas).
        out.pop(clave_doc, None)
        out.pop("fecha_expedicion", None)
    return out


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        usuario, empresa = get_current_user()
        if not usuario or usuario.get("email", "").lower() not in SUPERADMIN_EMAILS:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Acceso denegado"}), 403
            return redirect(url_for("index"))
        return f(*args, **kwargs)
    return decorated


# Wompi config — leído de variables de entorno
WOMPI_PUB_KEY   = os.environ.get("WOMPI_PUB_KEY", "")
WOMPI_PRV_KEY   = os.environ.get("WOMPI_PRV_KEY", "")
WOMPI_EVENTS    = os.environ.get("WOMPI_EVENTS", "")
WOMPI_INTEGRITY = os.environ.get("WOMPI_INTEGRITY", "")
WOMPI_API_BASE  = os.environ.get("WOMPI_API_BASE", "https://production.wompi.co/v1")
# Inicio de sesión desde el ERP: secreto compartido y empresa del ERP -> empresa de
# CumplimientoPRO ("1:3,2:3"). El vínculo lo define el administrador, nunca el NIT.
ERP_SSO_SECRET = os.environ.get("ERP_SSO_SECRET", "")
ERP_SSO_MAPA = {}
for _par in os.environ.get("ERP_SSO_MAPA", "").split(","):
    if ":" in _par:
        _a, _b = _par.split(":", 1)
        if _a.strip().isdigit() and _b.strip().isdigit():
            ERP_SSO_MAPA[int(_a)] = int(_b)

# Base para el redirect de Wompi. Fija: el Host / X-Forwarded-Host lo controla el cliente.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://cumplimientopro.controlrisk.net").rstrip("/")
_WOMPI_TXN_ID_RE = re.compile(r"^\d+-\d+-\d+$")


def _txn_corresponde(pago, txn):
    """La transacción de Wompi es de ESTE pago: mismo link o misma referencia,
    mismo monto y en pesos. Sin esto se podría acreditar con un pago ajeno o más barato."""
    if not pago or not isinstance(txn, dict):
        return False
    mismo_link = bool(pago.get("wompi_link_id")) and txn.get("payment_link_id") == pago["wompi_link_id"]
    misma_ref = txn.get("reference") == pago["wompi_referencia"]
    try:
        mismo_monto = int(txn.get("amount_in_cents")) == int(round(pago["monto"] * 100))
    except (TypeError, ValueError):
        mismo_monto = False
    return (mismo_link or misma_ref) and mismo_monto and txn.get("currency") == "COP"
if not all([WOMPI_PUB_KEY, WOMPI_PRV_KEY, WOMPI_EVENTS, WOMPI_INTEGRITY]):
    print("[WARN] Faltan variables WOMPI_* en el entorno. Los pagos no funcionarán.", flush=True)


# ── Healthcheck (solo desde IPs internas vía nginx, o admin autenticado) ────
@app.route("/health")
def health():
    """Diagnóstico en vivo: RAM, procesos Chromium, estado del semáforo.

    Restringido: solo localhost/red interna o admin autenticado. Esta info
    es útil para atacantes (timing/DoS targeting) y no debería ser pública.
    """
    # Solo el healthcheck de Docker (dentro del contenedor) ve el detalle.
    # remote_addr ya viene corregido por ProxyFix; X-Real-IP lo controla el cliente.
    import ipaddress
    try:
        is_internal = ipaddress.ip_address(request.remote_addr or "").is_loopback
    except ValueError:
        is_internal = False
    if not is_internal:
        # Si no es interna, requiere sesión de admin/superadmin
        if not session.get("user_id"):
            return jsonify({"status": "ok"}), 200  # respuesta mínima para health probes externos
        try:
            usuario, _ = get_current_user()
            email = (usuario or {}).get("email", "").lower()
            if email not in SUPERADMIN_EMAILS:
                return jsonify({"status": "ok"}), 200
        except Exception:
            return jsonify({"status": "ok"}), 200

    import subprocess
    info = {"chromium_procs": 0, "semaforo_libre": None, "jobs_activos": None}
    try:
        import psutil
        vm = psutil.virtual_memory()
        info["ram_used_mb"] = int((vm.total - vm.available) / (1024 * 1024))
        info["ram_free_mb"] = int(vm.available / (1024 * 1024))
        info["ram_percent"] = vm.percent
    except Exception:
        # Fallback: leer /proc/meminfo (Linux)
        try:
            mem = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, _, v = line.partition(":")
                    mem[k.strip()] = int(v.strip().split()[0])  # kB
            total = mem.get("MemTotal", 0)
            avail = mem.get("MemAvailable", mem.get("MemFree", 0))
            info["ram_used_mb"] = (total - avail) // 1024
            info["ram_free_mb"] = avail // 1024
            info["ram_percent"] = round((total - avail) * 100 / total, 1) if total else 0
        except Exception as e:
            info["ram_error"] = str(e)
    try:
        out = subprocess.run(["pgrep", "-c", "-f", "chromium|chrome"],
                             capture_output=True, timeout=2)
        info["chromium_procs"] = int(out.stdout.strip() or 0)
    except Exception:
        pass
    try:
        sem = bus._playwright_semaphore
        # Semaphore no expone _value públicamente; usamos el interno
        info["semaforo_libre"] = sem._value
        info["semaforo_max"] = bus._MAX_PLAYWRIGHT_CONCURRENT
    except Exception:
        pass
    try:
        info["jobs_activos"] = sum(1 for j in list(bus._jobs.values()) if j.get("status") == "running")
    except Exception:
        pass
    try:
        import sys as _sys
        icij = _sys.modules.get("buscar_icij")
        info["icij_cargado"] = bool(icij and getattr(icij, "_datos_cargados", False))
        with open("/sys/fs/cgroup/memory.current") as f:
            info["ram_contenedor_mb"] = int(f.read().strip()) // (1024 * 1024)
    except Exception:
        pass
    # La base de datos debe responder: si no, el healthcheck de Docker marca "unhealthy"
    try:
        conn = db.get_db()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        info["db"] = "ok"
    except Exception as e:
        info["db"] = f"error: {e}"
        info["status"] = "error"
        return jsonify(info), 503
    info["status"] = "ok"
    return jsonify(info)


# ── Páginas ───────────────────────────────────────────────────────
@app.route("/landing")
def landing():
    if "user_id" in session:
        return redirect(url_for("index"))
    return render_template("landing.html")


@app.route("/")
@login_required
def index():
    resp = make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


@app.route("/login", methods=["GET", "POST"])
@rate_limit("10 per minute")
def login():
    if request.method == "GET":
        return render_template("login.html")

    data = request.get_json() or request.form
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    usuario = db.verificar_login(email, password)
    if not usuario:
        if request.is_json:
            return jsonify({"error": "Credenciales incorrectas"}), 401
        return render_template("login.html", error="Credenciales incorrectas")

    session.clear()  # no reutilizar una sesión previa (fijación de sesión)
    session["user_id"] = usuario["id"]
    session["empresa_id"] = usuario["empresa_id"]
    session["sv"] = usuario.get("session_version") or 0

    if request.is_json:
        return jsonify({"ok": True})
    return redirect(url_for("index"))


@app.route("/register", methods=["GET", "POST"])
@rate_limit("5 per minute")
def register():
    if request.method == "GET":
        return render_template("register.html")

    data = request.get_json() or request.form
    nombre_empresa = str(data.get("nombre_empresa", "")).strip()
    nit = str(data.get("nit", "")).strip() or None
    nombre_usuario = str(data.get("nombre_usuario", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if not all([nombre_empresa, nombre_usuario, email, password]):
        msg = "Todos los campos son obligatorios"
        if request.is_json:
            return jsonify({"error": msg}), 400
        return render_template("register.html", error=msg)

    # Bloquear registro con emails reservados para superadmin
    if email in SUPERADMIN_EMAILS:
        msg = "Este correo no puede registrarse desde el formulario público"
        if request.is_json:
            return jsonify({"error": msg}), 403
        return render_template("register.html", error=msg)

    # Validación de password (mínimo 10 chars, al menos 1 letra y 1 número)
    import re
    if len(password) < 10 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        msg = "La contraseña debe tener al menos 10 caracteres, una letra y un número"
        if request.is_json:
            return jsonify({"error": msg}), 400
        return render_template("register.html", error=msg)

    # Validación básica de email
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        msg = "Correo electrónico inválido"
        if request.is_json:
            return jsonify({"error": msg}), 400
        return render_template("register.html", error=msg)

    # Nombres: se muestran en el panel de admin y en reportes
    if (len(nombre_empresa) > 150 or len(nombre_usuario) > 100
            or re.search(r"[<>`\\]", nombre_empresa + nombre_usuario)
            or (nit and not re.match(r"^[0-9.\- ]{5,20}$", nit))):
        msg = "Nombre, empresa o NIT con caracteres no permitidos"
        if request.is_json:
            return jsonify({"error": msg}), 400
        return render_template("register.html", error=msg)

    # Una empresa ya registrada NO se reutiliza: el NIT es público y cualquiera
    # podría entrar como admin a los datos de otra empresa.
    if nit and db.get_empresa_by_nit(nit):
        msg = ("Esta empresa ya está registrada. Pide al administrador de tu empresa "
               "que te dé acceso o escribe a soporte.")
        if request.is_json:
            return jsonify({"error": msg}), 409
        return render_template("register.html", error=msg)

    empresa_id = db.crear_empresa(nombre_empresa, nit)
    if not empresa_id:
        msg = "Esta empresa ya está registrada."
        if request.is_json:
            return jsonify({"error": msg}), 409
        return render_template("register.html", error=msg)

    user_id = db.crear_usuario(empresa_id, nombre_usuario, email, password, role="admin")
    if not user_id:
        msg = "El correo ya está registrado"
        if request.is_json:
            return jsonify({"error": msg}), 400
        return render_template("register.html", error=msg)

    if request.is_json:
        return jsonify({"ok": True})
    return redirect(url_for("login"))


@app.route("/logout", methods=["GET", "POST"])
def logout():
    # Solo limpia la sesión en POST (mitiga CSRF logout). En GET muestra una
    # página intermedia para que el cliente confirme y haga POST.
    if request.method == "POST":
        if session.get("user_id"):
            db.invalidar_sesiones(session["user_id"])
        session.clear()
        return redirect(url_for("login"))
    return (
        '<form method="POST" action="/logout" style="font-family:sans-serif;text-align:center;margin-top:60px">'
        '<p>¿Cerrar sesión?</p>'
        '<button type="submit" style="padding:10px 20px;background:#203b5c;color:#fff;border:none;border-radius:6px;cursor:pointer">Sí, cerrar sesión</button>'
        '<p style="margin-top:20px"><a href="/">Cancelar</a></p>'
        '</form>'
    )


# ── API: info de sesión ────────────────────────────────────────────
def _verificar_token_erp(token):
    """Llave firmada por el ERP: base64url(json) + "." + base64url(HMAC-SHA256).
    Devuelve el contenido o lanza ValueError con el motivo."""
    import base64, hashlib, hmac, json, time
    if not ERP_SSO_SECRET:
        raise ValueError("inicio de sesión desde el ERP no configurado")
    try:
        cuerpo, firma = str(token).split(".", 1)
        esperada = base64.urlsafe_b64encode(
            hmac.new(ERP_SSO_SECRET.encode(), cuerpo.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        if not hmac.compare_digest(esperada, firma):
            raise ValueError("firma inválida")
        datos = json.loads(base64.urlsafe_b64decode(cuerpo + "=" * (-len(cuerpo) % 4)))
    except (ValueError, TypeError) as e:
        raise ValueError(f"llave inválida ({e})")
    ahora = int(time.time())
    exp = int(datos.get("exp", 0))
    if datos.get("iss") != "erp" or exp < ahora or exp - ahora > 120:
        raise ValueError("llave vencida")
    if not str(datos.get("j", "")).strip() or not db.usar_nonce_sso(str(datos["j"]), exp):
        raise ValueError("llave ya usada")
    return datos


@app.route("/sso/erp")
@rate_limit("60 per minute")
def sso_erp():
    """Entrada del módulo Cumplimiento del ERP: inicia sesión con el usuario del ERP
    en la empresa de CumplimientoPRO vinculada a su empresa del ERP."""
    try:
        datos = _verificar_token_erp(request.args.get("t", ""))
    except ValueError as e:
        print(f"[sso-erp] rechazado: {e}", flush=True)
        return render_template("login.html",
                               error="No se pudo entrar desde el ERP. Vuelve a abrir el módulo Cumplimiento."), 403
    try:
        erp_usuario, erp_empresa = int(datos["u"]), int(datos["e"])
    except (KeyError, TypeError, ValueError):
        return "Llave incompleta", 400
    empresa_id = ERP_SSO_MAPA.get(erp_empresa)
    if not empresa_id or not db.get_empresa(empresa_id):
        return render_template("login.html",
                               error="Tu empresa del ERP no está vinculada a CumplimientoPRO. Escribe a soporte."), 403
    nombre = re.sub(r"[<>`\\]", "", str(datos.get("n") or "Usuario ERP"))[:100] or "Usuario ERP"
    usuario = db.usuario_sso_erp(f"erp:{erp_usuario}:{empresa_id}", empresa_id, nombre)
    if not usuario or not usuario.get("activo"):
        return render_template("login.html", error="Tu usuario está desactivado en CumplimientoPRO."), 403
    session.clear()
    session["user_id"] = usuario["id"]
    session["empresa_id"] = usuario["empresa_id"]
    session["sv"] = usuario.get("session_version") or 0
    session["via_erp"] = True
    return redirect(url_for("index"))


@app.route("/api/me")
@login_required
def api_me():
    usuario, empresa = get_current_user()
    if not usuario:
        return jsonify({"error": "Sesión inválida"}), 401
    cupo = db.get_consultas_disponibles(empresa["id"])
    es_superadmin = usuario.get("email", "").lower() in SUPERADMIN_EMAILS
    return jsonify({
        "usuario": {k: v for k, v in usuario.items() if k != "password_hash"},
        "empresa": empresa,
        "suscripcion": cupo,
        "es_superadmin": es_superadmin,
        "modo_libre": MODO_LIBRE,
    })


# ── Página wallet ─────────────────────────────────────────────────
@app.route("/wallet")
@login_required
def wallet():
    return render_template("wallet.html")


# ── API: wallet data ───────────────────────────────────────────────
@app.route("/api/wallet")
@login_required
def api_wallet():
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    cupo       = db.get_consultas_disponibles(emp_id)
    subs       = db.get_suscripciones(emp_id)
    pagos      = db.get_pagos(emp_id, limit=50)
    consultas  = db.get_consultas(emp_id, limite=100)

    return jsonify({
        "empresa":   empresa,
        "cupo":      cupo,
        "suscripciones": subs,
        "pagos":     pagos,
        "consultas": consultas,
        "modo_libre": MODO_LIBRE,   # BUG-13
    })


# ── API: listas disponibles ────────────────────────────────────────
@app.route("/api/listas")
@login_required
def api_listas():
    return jsonify({
        "listas": {k: v for k, v in bus.LISTAS.items() if k not in bus.LISTAS_OCULTAS},
        "preseleccion": {
            "nacional": bus.LISTAS_NACIONAL,
            "internacional": bus.LISTAS_INTERNACIONAL
        }
    })


# ── API: contrapartes ──────────────────────────────────────────────
@app.route("/api/contrapartes", methods=["GET", "POST"])
@login_required
def api_contrapartes():
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    if request.method == "GET":
        tipo = request.args.get("tipo")
        return jsonify(db.get_contrapartes(emp_id, tipo))

    # POST — crear
    data = request.get_json() or {}
    nombre = str(data.get("nombre", "")).strip()
    if not nombre:
        return jsonify({"error": "El nombre es obligatorio"}), 400

    cid = db.crear_contraparte(
        empresa_id=emp_id,
        nombre=nombre,
        tipo_contraparte=data.get("tipo_contraparte", "cliente"),
        tipo_persona=data.get("tipo_persona", "natural"),
        origen=data.get("origen", "nacional"),
        numero_documento=data.get("numero_documento") or None,
        tipo_documento=data.get("tipo_documento", "CC"),
        fecha_expedicion=data.get("fecha_expedicion") or None,
        nit=data.get("nit") or None,
        datos_extra=data.get("datos_extra"),
    )
    return jsonify({"id": cid, "ok": True}), 201


@app.route("/api/contrapartes/<int:cid>", methods=["GET", "PUT", "DELETE"])
@login_required
def api_contraparte(cid):
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    cp = db.get_contraparte(cid, emp_id)
    if not cp:
        return jsonify({"error": "No encontrado"}), 404

    if request.method == "GET":
        return jsonify(cp)

    if request.method == "DELETE":
        db.delete_contraparte(cid, emp_id)
        return jsonify({"ok": True})

    # PUT
    data = request.get_json() or {}
    db.update_contraparte(cid, emp_id, **data)
    return jsonify({"ok": True})


# ── API: consultas ─────────────────────────────────────────────────
@app.route("/api/consultas", methods=["GET", "POST"])
@login_required
def api_consultas():
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    if request.method == "GET":
        return jsonify(db.get_consultas(emp_id))

    data = request.get_json() or {}
    cp_id = data.get("contraparte_id")
    if cp_id is not None and not db.get_contraparte(_to_int(cp_id), emp_id):
        return jsonify({"error": "Contraparte no encontrada"}), 404
    cid = db.crear_consulta(
        usuario_id=usuario["id"],
        empresa_id=emp_id,
        contraparte_id=_to_int(cp_id),
        titulo=data.get("titulo"),
        listas=data.get("listas", [])
    )
    return jsonify({"id": cid, "ok": True}), 201


@app.route("/api/consultas/<int:qid>", methods=["GET", "DELETE"])
@login_required
def api_consulta(qid):
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    consulta = db.get_consulta(qid, emp_id)
    if not consulta:
        return jsonify({"error": "No encontrado"}), 404

    if request.method == "DELETE":
        db.delete_consulta(qid, emp_id)
        return jsonify({"ok": True})

    mensajes = db.get_mensajes(qid)
    contraparte = None
    if consulta.get("contraparte_id"):
        contraparte = db.get_contraparte(consulta["contraparte_id"], emp_id)

    return jsonify({
        "consulta": consulta,
        "mensajes": mensajes,
        "contraparte": contraparte
    })


@app.route("/api/consultas/<int:qid>/mensajes", methods=["POST"])
@login_required
def api_agregar_mensaje(qid):
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]
    if not db.get_consulta(qid, emp_id):
        return jsonify({"error": "No encontrado"}), 404

    data = request.get_json() or {}
    msg_id = db.agregar_mensaje(
        consulta_id=qid,
        rol=data.get("rol", "user"),
        contenido=data.get("contenido", ""),
        metadata=data.get("metadata")
    )
    return jsonify({"id": msg_id, "ok": True}), 201


# ── API: analizar (async job) ──────────────────────────────────────
@app.route("/api/analizar", methods=["POST"])
@rate_limit("30 per hour")
@login_required
def api_analizar():
    usuario, empresa = get_current_user()
    data = request.get_json() or {}

    # Solo listas que existen, sin repetir (repetir una lista multiplicaba captchas y costo)
    listas = data.get("listas", [])
    listas = list(dict.fromkeys(l for l in listas if isinstance(l, str) and l in bus.LISTAS)) \
        if isinstance(listas, list) else []
    try:
        datos_contraparte = _limpiar_datos_contraparte(data.get("datos") or {})
        representantes = [_limpiar_datos_contraparte(r, representante=True)
                          for r in (data.get("representantes_legales") or []) if isinstance(r, dict)]
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    representantes = [r for r in representantes if r.get("nombre")]
    consulta_id = _to_int(data.get("consulta_id"))

    if not listas:
        return jsonify({"error": "Selecciona al menos una lista"}), 400
    if not datos_contraparte.get("nombre"):
        return jsonify({"error": "El nombre de la contraparte es obligatorio"}), 400
    if len(representantes) > MAX_REPRESENTANTES:
        return jsonify({"error": f"Máximo {MAX_REPRESENTANTES} representantes por consulta"}), 400
    if consulta_id and not db.get_consulta(consulta_id, empresa["id"]):
        return jsonify({"error": "Consulta no encontrada"}), 404

    num_consultas = max(1, len(representantes))
    cupo = db.get_consultas_disponibles(empresa["id"])
    es_superadmin = usuario.get("email", "").lower() in SUPERADMIN_EMAILS

    # Descontar ANTES de lanzar y en un solo UPDATE condicional: dos peticiones
    # simultáneas no pueden gastar el mismo cupo.
    if MODO_LIBRE:
        pass  # sin planes: no se exige plan ni se descuenta cupo
    elif not es_superadmin:
        if not cupo["tiene_plan"]:
            return jsonify({
                "error": "Necesitas adquirir un plan para realizar consultas."
            }), 403
        if not db.incrementar_consultas(empresa["id"], num_consultas):
            cupo = db.get_consultas_disponibles(empresa["id"])
            return jsonify({
                "error": f"No tienes suficientes consultas. Necesitas {num_consultas}, tienes {cupo['disponibles']}. Adquiere mas consultas o mejora tu plan."
            }), 403
    elif cupo["tiene_plan"]:
        db.incrementar_consultas(empresa["id"], num_consultas)

    # Guardar mensaje del usuario en la consulta
    if consulta_id:
        db.agregar_mensaje(
            consulta_id=consulta_id,
            rol="user",
            contenido=f"Análisis solicitado para: **{datos_contraparte['nombre']}** en {len(listas)} lista(s)",
            metadata={"listas": listas, "datos": datos_contraparte}
        )

    # Si hay estados financieros, guardarlos en los datos (los aporta el usuario)
    estados_financieros = data.get("estados_financieros")
    if isinstance(estados_financieros, (dict, list)):
        datos_contraparte["estados_financieros"] = estados_financieros

    # Asociar empresa al job para filtrar reportes por empresa
    datos_contraparte["empresa_id"] = empresa["id"]

    # Si es persona juridica con representantes legales, usar flujo juridica
    if representantes and len(representantes) > 0:
        job_id = bus.lanzar_busquedas_juridica(listas, datos_contraparte, representantes, consulta_id)
    else:
        job_id = bus.lanzar_busquedas(listas, datos_contraparte, consulta_id)

    return jsonify({"job_id": job_id, "ok": True})


@app.route("/api/job/<job_id>")
@rate_limit_exempt
@login_required
def api_job_status(job_id):
    job = bus.get_job(job_id)
    if not job or not _job_es_de_empresa(job):
        return jsonify({"error": "Job no encontrado"}), 404

    # Si está listo y hay consulta_id, guardar los mensajes en la BD
    if job["status"] == "done" and not job.get("_guardado"):
        _guardar_resultados_job(job)
        job["_guardado"] = True
        # Los reportes y capturas NO se purgan: son la evidencia de la debida
        # diligencia (antes se borraba todo salvo los 5 más recientes por empresa).

    # Incluir job_id y progreso general en la respuesta
    resp = dict(job)
    resp["job_id"] = job_id
    # Jobs cargados de la base no traen los contadores: se derivan del progreso (BUG-02)
    hechas_prog, total_prog = db.contadores_job(job)
    total = job.get("total_listas") or total_prog
    completadas = job.get("completadas") or hechas_prog
    resp["total_listas"] = total
    resp["completadas"] = completadas
    resp["porcentaje"] = round((completadas / total * 100) if total > 0 else 0)
    return jsonify(resp)


@app.route("/api/job/<job_id>/reintentar", methods=["POST"])
@rate_limit("30 per hour")
@login_required
def api_job_reintentar(job_id):
    """Reintenta solo las fuentes no consultadas de un job (BUG-04). No descuenta cupo:
    la consulta ya se cobró al lanzarla."""
    job = bus.get_job(job_id)
    if not job or not _job_es_de_empresa(job):
        return jsonify({"error": "Job no encontrado"}), 404
    try:
        nuevo = bus.lanzar_reintento(job_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"job_id": nuevo, "ok": True})


def _guardar_resultados_job(job: dict):
    """Persiste los resultados del job como mensajes en la consulta."""
    # Nota: no tenemos el consulta_id en el job directamente,
    # pero el frontend lo tiene y puede hacer POST por su cuenta.
    pass


# ── API: subir documento ───────────────────────────────────────────
@app.route("/api/upload", methods=["POST"])
@rate_limit("20 per hour")
@login_required
def api_upload():
    usuario, empresa = get_current_user()
    emp_id = empresa["id"]

    # Cada subida gasta una llamada de visión al LLM: solo con plan activo
    if (not MODO_LIBRE and usuario.get("email", "").lower() not in SUPERADMIN_EMAILS
            and not db.get_consultas_disponibles(emp_id)["tiene_plan"]):
        return jsonify({"error": "Necesitas un plan activo para subir documentos."}), 403

    if "file" not in request.files:
        return jsonify({"error": "No se envió ningún archivo"}), 400

    from werkzeug.utils import secure_filename
    f = request.files["file"]
    if not f.filename:
        return jsonify({"error": "Nombre de archivo vacío"}), 400

    # Sanitizar nombre original (previene path traversal y XSS al renderizarlo)
    safe_filename = secure_filename(f.filename) or "archivo"
    if len(safe_filename) > 120:
        safe_filename = safe_filename[-120:]

    ext_lower = Path(safe_filename).suffix.lower()
    if ext_lower not in ALLOWED_EXTENSIONS:
        return jsonify({"error": f"Tipo de archivo no permitido: {ext_lower}"}), 400

    # Leer y validar tamaño (Flask ya aborta si supera MAX_CONTENT_LENGTH=20MB)
    file_bytes = f.read()
    if len(file_bytes) > 20 * 1024 * 1024:
        return jsonify({"error": "Archivo demasiado grande (máx 20 MB)"}), 413
    if len(file_bytes) < 100:
        return jsonify({"error": "Archivo vacío o corrupto"}), 400

    # Validar magic bytes — el contenido REAL debe coincidir con la extensión
    head = file_bytes[:16]
    is_pdf = head.startswith(b"%PDF-")
    is_jpg = head.startswith(b"\xff\xd8\xff")
    is_png = head.startswith(b"\x89PNG\r\n\x1a\n")
    is_webp = head[:4] == b"RIFF" and head[8:12] == b"WEBP"

    valid_combinations = {
        ".pdf":  is_pdf,
        ".jpg":  is_jpg, ".jpeg": is_jpg,
        ".png":  is_png,
        ".webp": is_webp,
    }
    if not valid_combinations.get(ext_lower, False):
        return jsonify({"error": f"El contenido del archivo no coincide con la extensión {ext_lower}"}), 400

    # Guardar con nombre aleatorio (nunca confiar en el nombre del usuario)
    safe_name = f"{uuid.uuid4()}{ext_lower}"
    ruta = UPLOAD_DIR / safe_name
    ruta.write_bytes(file_bytes)

    # Detectar tipo y extraer
    tipo_forzado = request.form.get("tipo_forzado", "")
    if tipo_forzado == "estados_financieros":
        tipo = "estados_financieros"
    else:
        tipo = ext.detectar_tipo_documento(safe_filename, file_bytes)

    if tipo == "cedula":
        datos = ext.extraer_cedula(file_bytes)
    elif tipo == "estados_financieros":
        datos = ext.extraer_estados_financieros(file_bytes)
    elif tipo == "camara_comercio":
        datos = ext.extraer_camara_comercio(file_bytes)
        if datos.get("tipo_documento_fuente") == "RUT":
            tipo = "rut"
    else:
        datos = {"nota": "Tipo de documento no reconocido automaticamente"}

    # Solo se asocian a consultas/contrapartes de la propia empresa
    consulta_id = _to_int(request.form.get("consulta_id"))
    contraparte_id = _to_int(request.form.get("contraparte_id"))
    if consulta_id and not db.get_consulta(consulta_id, emp_id):
        consulta_id = None
    if contraparte_id and not db.get_contraparte(contraparte_id, emp_id):
        contraparte_id = None

    db.guardar_documento(
        empresa_id=emp_id,
        nombre_archivo=safe_filename,
        tipo=tipo,
        ruta=str(ruta),
        consulta_id=consulta_id,
        contraparte_id=contraparte_id,
        datos_extraidos=datos
    )

    return jsonify({"ok": True, "tipo": tipo, "datos": datos, "archivo": safe_name})


# ── API: historial de reportes ────────────────────────────────────
@app.route("/api/reportes")
@login_required
def api_reportes():
    usuario, empresa = get_current_user()
    reportes = db.get_reportes_recientes(30, empresa_id=empresa["id"])
    return jsonify(reportes)


# ── Reporte detallado ─────────────────────────────────────────────
def _sin_markdown(texto: str) -> str:
    """Texto plano a partir del markdown simple de los resúmenes (negritas, títulos,
    viñetas), para las secciones que no lo renderizan."""
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", texto or "")
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", t)
    t = re.sub(r"(?m)^\s*[-*]\s+", "• ", t)
    return t.replace("**", "").strip()


_PAGINA_NO_ENCONTRADO = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Reporte no encontrado · CumplimientoPRO</title>
<style>
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#f3f4f6;color:#203b5c}
  main{background:#fff;border-radius:12px;padding:32px 40px;max-width:420px;text-align:center;
       box-shadow:0 4px 20px rgba(0,0,0,.08)}
  h1{font-size:20px;margin:0 0 8px} p{color:#4b5563;font-size:14px;line-height:1.5}
  a{display:inline-block;margin-top:12px;padding:8px 16px;border-radius:8px;background:#203b5c;
    color:#fff;text-decoration:none;font-weight:600}
</style></head>
<body><main>
  <h1>Reporte no encontrado</h1>
  <p>El reporte no existe o no pertenece a tu empresa. Revisa «Reportes generados» en la aplicación.</p>
  <a href="/">Volver a CumplimientoPRO</a>
</main></body></html>"""


@app.route("/reporte/<job_id>")
@login_required
def reporte(job_id):
    job = bus.get_job(job_id)
    if not job or not _job_es_de_empresa(job):
        # BUG-19: página con título, estilos y enlace para volver
        return _PAGINA_NO_ENCONTRADO, 404, {"Content-Type": "text/html; charset=utf-8"}
    try:
        return _generar_reporte(job_id)
    except Exception:
        import traceback
        ref = uuid.uuid4().hex[:8]
        print(f"[reporte] error {ref} en job {job_id}:\n{traceback.format_exc()}", flush=True)
        return f"No se pudo generar el reporte (ref. {ref}). Intenta de nuevo o escribe a soporte.", 500


_TZ_CO = timezone(timedelta(hours=-5))  # Colombia no tiene horario de verano

# Nivel de una coincidencia confirmada según la fuente (las de solo nombre son informativas)
_NIVEL_COINCIDENCIA = {
    "ofac": "alto", "onu": "alto", "fsf": "alto", "europol": "alto", "interpol": "alto",
    "inhabilidades": "alto", "dian": "alto",
    "policia": "medio", "procuraduria": "medio", "contraloria": "medio", "registraduria": "medio",
    "bdme": "medio", "bm": "medio", "bid": "medio", "pep": "medio",
}
_NIVEL_LABEL = {"alto": "Alto", "medio": "Medio", "bajo": "Bajo", "informativa": "Informativa",
                "no_consultada": "No consultada"}


def _fecha_co(iso):
    """ISO guardado en UTC (contenedor sin TZ) -> 'AAAA-MM-DD HH:MM' hora Colombia."""
    try:
        d = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(_TZ_CO).strftime("%Y-%m-%d %H:%M")


# Campos de un registro en el reporte: primero por qué coincide, con etiquetas legibles.
_ETIQUETAS_CAMPO = {
    "coincide_por": "Por qué coincide", "nombre": "Nombre en la fuente",
    "alias_coincidente": "Alias que coincide", "notificacion": "Notificación",
    "coincidencia": "Nivel de coincidencia", "score": "Similitud (0–1)", "tipo": "Tipo",
    "programa": "Programa", "nacionalidad": "Nacionalidad", "fecha_nacimiento": "Fecha de nacimiento",
    "observaciones": "Observaciones", "fuente": "Fuente", "id_ofac": "ID OFAC",
    "id_interpol": "ID Interpol", "url": "Ficha",
}
# Internos: ya quedan explicados en "Por qué coincide"
_CAMPOS_OCULTOS = {"match_on", "valor_coincidente", "tipo_notificacion", "raw"}


def _campos_registro(reg: dict) -> dict:
    campos = {k: str(v) for k, v in reg.items()
              if k != "screenshot_url" and k not in _CAMPOS_OCULTOS
              and v not in (None, "") and isinstance(v, (str, int, float)) and len(str(v)) < 2000}
    orden = [k for k in _ETIQUETAS_CAMPO if k in campos] + [k for k in campos if k not in _ETIQUETAS_CAMPO]
    return {k: campos[k] for k in orden}


app.jinja_env.globals["ETIQUETAS_CAMPO"] = _ETIQUETAS_CAMPO


def _entrada_reporte(r):
    """Fila de reporte de una fuente, con el estado unificado de buscadores."""
    lid = r.get("lista_id", "")
    meta = bus.LISTAS.get(lid, {})
    registros_detalle, screenshot_url = [], ""
    raw = r.get("registros", [])
    raw = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    for reg in raw[:10]:
        if not isinstance(reg, dict):
            continue
        if reg.get("screenshot_url"):
            screenshot_url = reg["screenshot_url"]
        if reg.get("analisis"):
            registros_detalle.append({"analisis": reg["analisis"], "campos": {}})
        else:
            campos = _campos_registro(reg)
            if campos:
                registros_detalle.append({"analisis": "", "campos": campos})
    estado = r.get("estado", "limpio")
    detalle = str(r.get("detalle") or "")
    if not detalle and registros_detalle:
        first = registros_detalle[0]
        detalle = first["analisis"] or " | ".join(str(v)[:60] for v in list(first["campos"].values())[:3])
    if estado == "omitida":
        detalle = r.get("motivo") or detalle
    return {
        "lista_id": lid,
        "lista_nombre": r.get("lista_nombre", meta.get("nombre", lid)),
        "estado": estado,
        "estado_texto": r.get("estado_texto", ""),
        "encontrados": r.get("encontrados", 0),
        "error": estado == "no_consultada",
        "error_msg": str(r.get("error") or "")[:300],
        "omitida": estado == "omitida",
        "portal": meta.get("portal", ""),
        "registros_detalle": registros_detalle,
        "screenshot_url": screenshot_url,
        "detalle": detalle[:500],
        "sujeto": r.get("sujeto") or r.get("representante") or "",
        "busca_por_nombre": set(meta.get("req", [])) == {"nombre"},
    }


def _hallazgo_de(e):
    """Hallazgo (nivel + texto) de una fuente, o None si está limpia."""
    sujeto = f" [{e['sujeto']}]" if e.get("sujeto") else ""
    if e["estado"] == "no_consultada":
        return {"nivel": "no_consultada", "nivel_label": "No consultada",
                "descripcion": f"{e['lista_nombre']}{sujeto}: no se pudo consultar. {e['error_msg']}"}
    if e["estado"] == "omitida":
        return {"nivel": "informativa", "nivel_label": "Informativa",
                "descripcion": f"{e['lista_nombre']}{sujeto}: omitida — {e['detalle'] or 'no aplica'}."}
    if e["estado"] == "coincidencia_nombre":
        return {"nivel": "informativa", "nivel_label": "Informativa",
                "descripcion": f"{e['lista_nombre']}{sujeto}: {e['encontrados']} coincidencia(s) solo por "
                               f"nombre (posible homónimo — verificar)."}
    if e["estado"] == "coincidencia":
        nivel = _NIVEL_COINCIDENCIA.get(e["lista_id"], "medio")
        return {"nivel": nivel, "nivel_label": _NIVEL_LABEL[nivel],
                "descripcion": f"{e['lista_nombre']}{sujeto}: {e['encontrados']} coincidencia(s)."}
    return None


def _nivel_global(hallazgos, incompleto):
    reales = [h["nivel"] for h in hallazgos if h["nivel"] in ("alto", "medio", "bajo")]
    if reales.count("alto") >= 2:
        return "muy_alto", "MUY ALTO"
    for n, lbl in (("alto", "ALTO"), ("medio", "MEDIO"), ("bajo", "BAJO")):
        if n in reales:
            return n, lbl
    if incompleto:
        return "incompleto", "INCOMPLETO / NO CONCLUYENTE"
    return "bajo", "BAJO"


def _generar_reporte(job_id):
    job = bus.get_job(job_id)
    if not job:
        return "Job no encontrado", 404

    resultados = job.get("resultados", [])
    resultados = [resultados] if isinstance(resultados, dict) else (resultados if isinstance(resultados, list) else [])
    datos = job.get("datos", {})
    if not isinstance(datos, dict):
        datos = {}
    es_juridica = datos.get("tipo_persona") == "juridica"

    # Jobs viejos no traen "estado": se calcula con la misma regla de buscadores
    resultados = [r if r.get("estado") else bus._finalizar_resultado(r.get("lista_id", ""), r)
                  for r in resultados if isinstance(r, dict)]

    # Fuentes pedidas que nunca terminaron (consulta interrumpida) = no consultadas
    if not es_juridica:
        hechas = {r.get("lista_id") for r in resultados}
        for p in job.get("progreso", []):
            lid = p.get("lista")
            if lid in bus.LISTAS and lid not in hechas:
                resultados.append(bus._finalizar_resultado(lid, {
                    "error": "La consulta se interrumpió antes de terminar esta fuente",
                    "encontrados": 0, "registros": []}))

    nombre = datos.get("nombre", "N/D")
    tipo_doc = datos.get("tipo_documento", "CC")
    num_doc = datos.get("numero_documento", "")
    fecha_exp = datos.get("fecha_expedicion", "")
    nit = datos.get("nit", "")
    origen = datos.get("origen", "nacional")
    tipo_persona = "Persona Jurídica" if es_juridica else "Persona Natural"

    entradas = [_entrada_reporte(r) for r in resultados]
    hallazgos = [h for h in (_hallazgo_de(e) for e in entradas) if h]
    fuentes_error = [e for e in entradas if e["estado"] == "no_consultada"]
    omitidas = [e for e in entradas if e["estado"] == "omitida"]
    # Banner: cualquier fuente fallida u omitida. Nivel "INCOMPLETO": solo si algo FALLÓ
    # (una omitida por falta de datos no cambia el nivel de lo que sí se consultó).
    reporte_incompleto = bool(fuentes_error or omitidas) or job.get("status") != "done"
    nivel_riesgo, nivel_riesgo_label = _nivel_global(
        hallazgos, bool(fuentes_error) or job.get("status") != "done")

    # ── Resumen ejecutivo ────────────────────────────────────────
    resumen = job.get("resumen", "") or ""
    if not isinstance(resumen, str):
        resumen = str(resumen)
    resumen_ejecutivo = ""
    if resumen:
        lineas = resumen.split("\n")
        for i, l in enumerate(lineas):
            if "resumen ejecutivo" in l.lower():
                resumen_ejecutivo = "\n".join(
                    x for x in lineas[i+1:i+4] if not re.match(r"\s*\**\s*\d+\.", x)).strip()
                break
        if not resumen_ejecutivo:
            resumen_ejecutivo = resumen[:300]
        resumen_ejecutivo = _sin_markdown(resumen_ejecutivo)   # BUG-11: sin ** ni # literales

    # ── Agrupar por categoría ────────────────────────────────────
    grupos = {"internacional": [], "offshore": [], "colombia": [], "pep": [], "eeuu": []}
    for e in entradas:
        cat = "pep" if e["lista_id"] == "pep" else bus.LISTAS.get(e["lista_id"], {}).get("cat", "internacional")
        grupos.get(cat, grupos["internacional"]).append(e)

    # ── Bloques por sujeto (jurídica): empresa y representantes ──
    def _bloque(nombre_s, resultados_s, **extra):
        filas = [_entrada_reporte(r if r.get("estado") else bus._finalizar_resultado(r.get("lista_id", ""), r))
                 for r in resultados_s if isinstance(r, dict)]
        hall = [h for h in (_hallazgo_de(f) for f in filas) if h]
        nivel, _ = _nivel_global(hall, any(f["estado"] == "no_consultada" for f in filas))
        return {"nombre": nombre_s, "resultados": filas, "hallazgos": hall, "nivel_riesgo": nivel, **extra}

    empresa_reporte = None
    representantes_reporte = []
    if es_juridica:
        if datos.get("empresa_resultados"):
            empresa_reporte = _bloque(nombre, datos["empresa_resultados"], nit=nit)
        for rep_data in datos.get("representantes_resultados", []):
            representantes_reporte.append(_bloque(
                rep_data.get("nombre", ""), rep_data.get("resultados", []),
                cedula=rep_data.get("cedula", ""), cargo=rep_data.get("cargo", "")))

    # ── Analisis financiero ──────────────────────────────────────────
    analisis_financiero = None
    eeff = datos.get("estados_financieros")
    if eeff and eeff.get("periodos"):
        try:
            # Buscar datos de camara de comercio si existen
            datos_camara = None
            if es_juridica:
                datos_camara = {
                    "razon_social": nombre,
                    "nit": nit,
                    "estado": datos.get("estado", ""),
                    "tipo_empresa": datos.get("tipo_empresa", ""),
                    "fecha_constitucion": datos.get("fecha_constitucion", ""),
                    "objeto_social": datos.get("objeto_social", ""),
                    "ciudad": datos.get("ciudad", ""),
                }
            # Se calcula una vez y se guarda: antes se pagaba una llamada al LLM en cada
            # visita y el dictamen podía cambiar para el mismo reporte.
            guardado = datos.get("analisis_financiero")
            if isinstance(guardado, dict) and "error" not in guardado:
                analisis_financiero = dict(guardado)
            else:
                analisis_financiero = ext.analizar_riesgo_crediticio(eeff, datos_camara, resultados)
                if isinstance(analisis_financiero, dict) and "error" not in analisis_financiero:
                    datos["analisis_financiero"] = dict(analisis_financiero)
                    job["datos"] = datos
                    db.save_job(job_id, job)
            analisis_financiero["periodos"] = eeff.get("periodos", [])
            analisis_financiero["empresa"] = eeff.get("empresa", nombre)
            analisis_financiero["dictamen_auditor"] = eeff.get("dictamen_auditor", "no_disponible")
            analisis_financiero["notas_relevantes"] = eeff.get("notas_relevantes", "")
        except Exception as e:
            print(f"[reporte] análisis financiero falló: {e}", flush=True)
            analisis_financiero = {"error": "No se pudo generar el análisis financiero."}

    return render_template("reporte.html",
        nombre=nombre,
        tipo_documento=tipo_doc,
        numero_documento=num_doc,
        fecha_expedicion=fecha_exp,
        nit=nit,
        origen=origen.title(),
        tipo_persona=tipo_persona,
        fecha_reporte=_fecha_co(job.get("finished_at") or job.get("created_at")),
        fecha_consulta=_fecha_co(job.get("finished_at") or job.get("created_at")),
        fecha_impresion=datetime.now(_TZ_CO).strftime("%Y-%m-%d %H:%M"),
        reporte_id=str(job_id)[:8].upper(),
        reporte_incompleto=reporte_incompleto,
        fuentes_no_consultadas=sorted({e["lista_nombre"] for e in fuentes_error + omitidas}),
        hallazgos=hallazgos,
        nivel_riesgo=nivel_riesgo,
        nivel_riesgo_label=nivel_riesgo_label,
        resumen_ejecutivo=resumen_ejecutivo,
        resumen=Markup(str(Markup.escape(resumen)).replace('\n', '<br>')) if resumen else "",
        resultados_internacional=grupos["internacional"],
        resultados_offshore=grupos["offshore"],
        resultados_colombia=grupos["colombia"],
        resultados_pep=grupos["pep"],
        resultados_eeuu=grupos["eeuu"],
        fuentes_error=fuentes_error,
        es_juridica=es_juridica,
        empresa_reporte=empresa_reporte,
        representantes_reporte=representantes_reporte,
        analisis_financiero=analisis_financiero,
    )


# ── API: Planes y suscripciones ───────────────────────────────────
@app.route("/api/planes")
def api_planes():
    planes = db.get_planes(solo_activos=True)
    return jsonify(planes)


@app.route("/api/suscripcion")
@login_required
def api_suscripcion():
    _, empresa = get_current_user()
    cupo = dict(db.get_consultas_disponibles(empresa["id"]))
    cupo["modo_libre"] = MODO_LIBRE   # BUG-13: mismo estado que la barra lateral
    return jsonify(cupo)


@app.route("/api/checkout", methods=["POST"])
@login_required
def api_checkout():
    """Crea un link de pago en Wompi y devuelve la URL para redirigir."""
    import hashlib, requests as req
    usuario, empresa = get_current_user()
    data = request.get_json() or {}
    plan_id = data.get("plan_id")
    plan = db.get_plan(plan_id)
    if not plan:
        return jsonify({"error": "Plan no encontrado"}), 404

    monto_centavos = int(plan["precio"] * 100)  # Wompi trabaja en centavos
    referencia = f"CUMPI-{empresa['id']}-{plan['id']}-{uuid.uuid4().hex[:8]}"
    redirect_url = f"{PUBLIC_BASE_URL}/pago/resultado?ref={referencia}"

    # Firma de integridad: SHA256(referencia + monto_centavos + moneda + integrity_key)
    cadena = f"{referencia}{monto_centavos}COP{WOMPI_INTEGRITY}"
    firma = hashlib.sha256(cadena.encode()).hexdigest()

    # Crear pago pendiente en nuestra BD
    db.crear_pago(
        empresa_id=empresa["id"],
        monto=plan["precio"],
        tipo="suscripcion",
        concepto=f"Plan {plan['nombre']}",
        wompi_referencia=referencia,
        plan_id=plan["id"],
    )

    # Obtener acceptance token de Wompi
    try:
        merchant_res = req.get(
            f"{WOMPI_API_BASE}/merchants/{WOMPI_PUB_KEY}",
            timeout=10
        )
        merchant_data = merchant_res.json()
        acceptance_token = merchant_data.get("data", {}).get("presigned_acceptance", {}).get("acceptance_token", "")
    except Exception:
        acceptance_token = ""

    # Intentar crear link de pago via API
    try:
        link_payload = {
            "name": f"Plan {plan['nombre']} - CumplimientoPRO",
            "description": f"Suscripcion al plan {plan['nombre']} ({plan['vigencia_meses']} meses)",
            "single_use": True,
            "collect_shipping": False,
            "currency": "COP",
            "amount_in_cents": monto_centavos,
            "redirect_url": redirect_url,
            "reference": referencia,
            "image_url": None,
            "sku": f"plan-{plan['id']}",
        }
        link_res = req.post(
            f"{WOMPI_API_BASE}/payment_links",
            json=link_payload,
            headers={"Authorization": f"Bearer {WOMPI_PRV_KEY}"},
            timeout=15,
        )
        link_data = link_res.json()

        if link_res.status_code in (200, 201) and "data" in link_data:
            payment_link_id = link_data["data"].get("id", "")
            db.set_pago_link(referencia, payment_link_id)
            payment_url = f"https://checkout.wompi.co/l/{payment_link_id}"
            return jsonify({
                "mode": "redirect",
                "payment_url": payment_url,
                "reference": referencia,
            })
    except Exception as e:
        print(f"[Wompi] Error creando link de pago: {e}")

    # Fallback: devolver datos para widget/redirect manual
    return jsonify({
        "mode": "widget",
        "public_key": WOMPI_PUB_KEY,
        "currency": "COP",
        "amount_in_cents": monto_centavos,
        "reference": referencia,
        "signature_integrity": firma,
        "redirect_url": redirect_url,
        "acceptance_token": acceptance_token,
        "plan": {
            "id": plan["id"],
            "nombre": plan["nombre"],
            "precio": plan["precio"],
            "vigencia_meses": plan["vigencia_meses"],
        },
        "customer_email": usuario.get("email", ""),
    })


@app.route("/api/recarga", methods=["POST"])
@login_required
def api_recarga():
    """Crea un pago de recarga de consultas adicionales (prepago)."""
    import hashlib, requests as req
    usuario, empresa = get_current_user()
    data = request.get_json() or {}
    cantidad = data.get("cantidad", 10)

    if not isinstance(cantidad, int) or cantidad < 2 or cantidad > 5000:
        return jsonify({"error": "Cantidad inválida (mínimo 2, máximo 5000)"}), 400

    # Verificar que tenga suscripción activa
    sub = db.get_suscripcion_activa(empresa["id"])
    if not sub:
        return jsonify({"error": "No tienes una suscripción activa. Primero adquiere un plan."}), 400

    costo_unitario = sub.get("costo_consulta_adicional", 0)
    if costo_unitario <= 0:
        return jsonify({"error": "Tu plan no permite recargas de consultas adicionales."}), 400

    monto = costo_unitario * cantidad
    monto_centavos = int(monto * 100)
    referencia = f"RECARGA-{empresa['id']}-{sub['id']}-{cantidad}-{uuid.uuid4().hex[:8]}"
    redirect_url = f"{PUBLIC_BASE_URL}/pago/resultado?ref={referencia}"

    # Firma de integridad
    cadena = f"{referencia}{monto_centavos}COP{WOMPI_INTEGRITY}"
    firma = hashlib.sha256(cadena.encode()).hexdigest()

    # Crear pago pendiente
    db.crear_pago(
        empresa_id=empresa["id"],
        monto=monto,
        tipo="recarga",
        concepto=f"Recarga {cantidad} consultas @ ${costo_unitario:,.0f} c/u",
        wompi_referencia=referencia,
        suscripcion_id=sub["id"],
        cantidad=cantidad,
    )

    # Crear link de pago en Wompi
    try:
        link_payload = {
            "name": f"Recarga {cantidad} consultas - CumplimientoPRO",
            "description": f"Recarga de {cantidad} consultas adicionales para el plan {sub.get('plan_nombre', '')}",
            "single_use": True,
            "collect_shipping": False,
            "currency": "COP",
            "amount_in_cents": monto_centavos,
            "redirect_url": redirect_url,
            "reference": referencia,
        }
        link_res = req.post(
            f"{WOMPI_API_BASE}/payment_links",
            json=link_payload,
            headers={"Authorization": f"Bearer {WOMPI_PRV_KEY}"},
            timeout=15,
        )
        link_data = link_res.json()

        if link_res.status_code in (200, 201) and "data" in link_data:
            payment_link_id = link_data["data"].get("id", "")
            db.set_pago_link(referencia, payment_link_id)
            payment_url = f"https://checkout.wompi.co/l/{payment_link_id}"
            return jsonify({
                "mode": "redirect",
                "payment_url": payment_url,
                "reference": referencia,
                "cantidad": cantidad,
                "monto": monto,
                "costo_unitario": costo_unitario,
            })
    except Exception as e:
        print(f"[Wompi] Error creando link de recarga: {e}")

    # Fallback
    return jsonify({
        "mode": "widget",
        "public_key": WOMPI_PUB_KEY,
        "currency": "COP",
        "amount_in_cents": monto_centavos,
        "reference": referencia,
        "signature_integrity": firma,
        "redirect_url": redirect_url,
        "cantidad": cantidad,
        "monto": monto,
        "costo_unitario": costo_unitario,
    })


@app.route("/pago/resultado")
@login_required
def pago_resultado():
    return render_template("pago_resultado.html")


@app.route("/api/pago/verificar", methods=["POST"])
@login_required
def api_verificar_pago():
    """Consulta a Wompi la transacción con la que volvió el usuario y, si es de
    este pago y está aprobada, acredita (una sola vez)."""
    import requests as req
    _, empresa = get_current_user()
    data = request.get_json() or {}
    referencia = str(data.get("referencia", ""))
    wompi_txn_id = str(data.get("id_transaccion", "") or "")

    pago = db.get_pago_by_referencia(referencia) if referencia else None
    if not pago or pago["empresa_id"] != empresa["id"]:
        return jsonify({"error": "Pago no encontrado"}), 404
    if pago["estado"] == "aprobado":
        return jsonify({"estado": "aprobado", "wompi_status": "APPROVED", "msg": "Pago aprobado"})
    if wompi_txn_id and not _WOMPI_TXN_ID_RE.match(wompi_txn_id):
        return jsonify({"error": "Transacción inválida"}), 400

    headers = {"Authorization": f"Bearer {WOMPI_PRV_KEY}"}
    try:
        if wompi_txn_id:
            r = req.get(f"{WOMPI_API_BASE}/transactions/{wompi_txn_id}", headers=headers, timeout=15)
            txn = r.json().get("data")
        else:
            # Pago por widget: la transacción lleva nuestra referencia
            r = req.get(f"{WOMPI_API_BASE}/transactions", params={"reference": referencia},
                        headers=headers, timeout=15)
            txns = r.json().get("data") or []
            txn = txns[0] if txns else None
    except Exception as e:
        print(f"[Wompi] Error consultando transacción: {e}", flush=True)
        return jsonify({"estado": "error", "msg": "No se pudo consultar Wompi, intenta de nuevo"}), 502

    if not txn:
        return jsonify({"estado": "pendiente", "msg": "Transaccion no encontrada aun"})
    if not _txn_corresponde(pago, txn):
        print(f"[Wompi] Transacción {txn.get('id')} NO corresponde al pago {pago['id']}", flush=True)
        return jsonify({"error": "La transacción no corresponde a este pago"}), 400

    wompi_status = txn.get("status", "PENDING")
    try:
        estado, acreditado = db.registrar_transaccion_wompi(pago["id"], txn.get("id", ""), wompi_status, txn)
    except sqlite3.IntegrityError:
        return jsonify({"error": "La transacción ya fue usada en otro pago"}), 400
    if acreditado:
        print(f"[Wompi] Pago {pago['id']} aprobado y acreditado (verificar)", flush=True)
    elif estado == "aprobado" and wompi_status == "APPROVED":
        print(f"[Wompi] Pago {pago['id']} aprobado SIN acreditar (¿recarga sin suscripción activa?)", flush=True)

    return jsonify({
        "estado": estado,
        "wompi_status": wompi_status,
        "msg": "Pago aprobado" if estado == "aprobado" else f"Estado: {wompi_status}",
    })


@app.route("/wompi/webhook", methods=["POST"])
def wompi_webhook():
    """Evento transaction.updated de Wompi.

    Firma: SHA256(valores de signature.properties tomados de `data` + timestamp
    + secreto de eventos). Las properties son rutas desde `data`
    (p.ej. "transaction.id" -> data["transaction"]["id"])."""
    import hashlib, hmac
    body = request.get_json(silent=True) or {}
    root = body.get("data") or {}
    txn = root.get("transaction") or {}
    if not txn:
        return jsonify({"ok": True}), 200

    signature = body.get("signature") or {}
    properties = signature.get("properties") or []
    checksum = str(signature.get("checksum") or "")
    timestamp = body.get("timestamp")

    # Exigir que la firma cubra id, estado y monto (properties=[] no firmaría nada)
    REQUIRED_PROPS = {"transaction.id", "transaction.status", "transaction.amount_in_cents"}
    if not isinstance(properties, list) or not REQUIRED_PROPS.issubset(set(properties)):
        return jsonify({"error": "Webhook con properties incompletas"}), 400
    if timestamp in (None, "") or not checksum or not WOMPI_EVENTS:
        return jsonify({"error": "Webhook mal formado"}), 400

    concat = ""
    for prop in properties:
        val = root
        for key in str(prop).split("."):
            val = val.get(key) if isinstance(val, dict) else None
        concat += "" if val is None else str(val)
    concat += str(timestamp) + WOMPI_EVENTS
    computed = hashlib.sha256(concat.encode()).hexdigest()
    if not hmac.compare_digest(computed, checksum.lower()):
        return jsonify({"error": "Firma invalida"}), 401

    pago = db.get_pago_para_transaccion(txn.get("reference"), txn.get("payment_link_id"))
    if not pago:
        print(f"[Webhook] Transacción {txn.get('id')} sin pago asociado", flush=True)
        return jsonify({"ok": True}), 200  # 200: no es nuestro, que Wompi no reintente
    if not _txn_corresponde(pago, txn):
        print(f"[Webhook] Transacción {txn.get('id')} NO corresponde al pago {pago['id']} (monto/moneda)", flush=True)
        return jsonify({"ok": True}), 200

    try:
        estado, acreditado = db.registrar_transaccion_wompi(
            pago["id"], txn.get("id", ""), txn.get("status", ""), txn)
    except sqlite3.IntegrityError:
        print(f"[Webhook] Transacción {txn.get('id')} ya usada en otro pago", flush=True)
        return jsonify({"ok": True}), 200
    if acreditado:
        print(f"[Webhook] Pago {pago['id']} aprobado y acreditado", flush=True)
    return jsonify({"ok": True}), 200


@app.route("/api/admin/activar_suscripcion", methods=["POST"])
@login_required
def api_admin_activar_suscripcion():
    """Superadmin: activa manualmente una suscripcion para una empresa."""
    usuario, empresa = get_current_user()
    if usuario.get("email", "").lower() not in SUPERADMIN_EMAILS:
        return jsonify({"error": "Sin permisos"}), 403

    data = request.get_json() or {}
    empresa_id = data.get("empresa_id")
    plan_id = data.get("plan_id")
    if not empresa_id or not plan_id:
        return jsonify({"error": "empresa_id y plan_id requeridos"}), 400

    plan = db.get_plan(plan_id)
    if not plan:
        return jsonify({"error": "Plan no encontrado"}), 404

    if db.get_suscripcion_activa(empresa_id):
        return jsonify({"error": "La empresa ya tiene una suscripcion activa"}), 409

    from dateutil.relativedelta import relativedelta
    hoy = datetime.now()
    fin = hoy + relativedelta(months=plan["vigencia_meses"])
    sub_id = db.crear_suscripcion(
        empresa_id=empresa_id,
        plan_id=plan["id"],
        fecha_inicio=hoy.strftime("%Y-%m-%d"),
        fecha_fin=fin.strftime("%Y-%m-%d"),
        wompi_referencia=None,
        notas=f"Activacion manual por superadmin ({usuario['email']})"
    )
    print(f"[Admin] Suscripcion #{sub_id} activada manualmente para empresa #{empresa_id} - Plan {plan['nombre']}")
    return jsonify({"ok": True, "suscripcion_id": sub_id, "plan": plan["nombre"]})


# ── Pagina de planes (publica) ────────────────────────────────────
@app.route("/planes")
@login_required
def pagina_planes():
    return render_template("planes.html")


# ── Panel de Administracion ───────────────────────────────────────
@app.route("/admin")
@login_required
@admin_required
def admin_panel():
    return render_template("admin.html")


@app.route("/api/admin/dashboard")
@login_required
@admin_required
def api_admin_dashboard():
    empresas = db.get_all_empresas_con_suscripcion()
    usuarios = db.get_all_usuarios()
    planes = db.get_planes(solo_activos=False)
    pagos = db.get_pagos(limit=30)
    suscripciones = db.get_suscripciones()
    return jsonify({
        "empresas": empresas,
        "usuarios": usuarios,
        "planes": planes,
        "pagos": pagos,
        "suscripciones": suscripciones,
    })


@app.route("/api/admin/planes/<int:plan_id>", methods=["PUT"])
@login_required
@admin_required
def api_admin_update_plan(plan_id):
    data = request.get_json() or {}
    db.update_plan(plan_id, **data)
    return jsonify({"ok": True})


@app.route("/api/admin/planes", methods=["POST"])
@login_required
@admin_required
def api_admin_crear_plan():
    data = request.get_json() or {}
    pid = db.crear_plan(
        nombre=data.get("nombre", "Nuevo Plan"),
        precio=data.get("precio", 0),
        consultas_incluidas=data.get("consultas_incluidas", 0),
        costo_adicional=data.get("costo_consulta_adicional", 0),
        vigencia_meses=data.get("vigencia_meses", 12),
        capturas=data.get("capturas", 1),
        masivas=data.get("consultas_masivas", 0),
        descarga=data.get("descarga_repositorio", 0),
        usuarios_ilimitados=data.get("usuarios_ilimitados", 0),
        max_usuarios=data.get("max_usuarios", 2),
        soporte=data.get("soporte", "estandar"),
    )
    return jsonify({"ok": True, "id": pid})


@app.route("/api/admin/suscripcion", methods=["POST"])
@login_required
@admin_required
def api_admin_crear_suscripcion():
    """Admin crea/asigna suscripcion manual."""
    data = request.get_json() or {}
    empresa_id = data.get("empresa_id")
    plan_id = data.get("plan_id")
    plan = db.get_plan(plan_id)
    if not plan or not empresa_id:
        return jsonify({"error": "Plan o empresa invalida"}), 400

    from dateutil.relativedelta import relativedelta
    hoy = datetime.now()
    fin = hoy + relativedelta(months=plan["vigencia_meses"])

    sid = db.crear_suscripcion(
        empresa_id=empresa_id,
        plan_id=plan_id,
        fecha_inicio=hoy.strftime("%Y-%m-%d"),
        fecha_fin=fin.strftime("%Y-%m-%d"),
        notas=data.get("notas", "Asignado por admin")
    )
    return jsonify({"ok": True, "id": sid})


@app.route("/api/admin/suscripcion/<int:sub_id>", methods=["PUT"])
@login_required
@admin_required
def api_admin_update_suscripcion(sub_id):
    data = request.get_json() or {}
    db.update_suscripcion(sub_id, **data)
    return jsonify({"ok": True})


@app.route("/api/admin/usuarios/<int:user_id>/password", methods=["PUT"])
@login_required
@admin_required
def api_admin_reset_password(user_id):
    """Admin restablece la contrasena de un usuario."""
    from werkzeug.security import generate_password_hash
    data = request.get_json() or {}
    nueva = data.get("password", "").strip()
    import re
    if len(nueva) < 10 or not re.search(r"[A-Za-z]", nueva) or not re.search(r"\d", nueva):
        return jsonify({"error": "La contraseña debe tener al menos 10 caracteres, una letra y un número"}), 400
    try:
        with db.get_db() as conn:
            conn.execute(
                "UPDATE usuarios SET password_hash=?, session_version=IFNULL(session_version,0)+1 WHERE id=?",
                (generate_password_hash(nueva), user_id)
            )
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/admin/usuarios/<int:user_id>/estado", methods=["PUT"])
@login_required
@admin_required
def api_admin_toggle_usuario(user_id):
    """Admin activa/desactiva un usuario."""
    data = request.get_json() or {}
    activo = data.get("activo", 1)
    try:
        with db.get_db() as conn:
            conn.execute("UPDATE usuarios SET activo=?, session_version=IFNULL(session_version,0)+1 WHERE id=?",
                         (1 if activo else 0, user_id))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/admin/usuarios/<int:user_id>", methods=["DELETE"])
@login_required
@admin_required
def api_admin_eliminar_usuario(user_id):
    """Super-admin elimina permanentemente un usuario."""
    try:
        with db.get_db() as conn:
            # Verificar que el usuario existe y no es superadmin
            row = conn.execute("SELECT role, email FROM usuarios WHERE id=?", (user_id,)).fetchone()
            if not row:
                return jsonify({"error": "Usuario no encontrado"}), 404
            if row["role"] == "superadmin":
                return jsonify({"error": "No se puede eliminar un superadmin"}), 403
            conn.execute("DELETE FROM usuarios WHERE id=?", (user_id,))
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/admin/consultas-extra", methods=["POST"])
@login_required
@admin_required
def api_admin_consultas_extra():
    """Admin agrega/quita consultas adicionales."""
    data = request.get_json() or {}
    empresa_id = data.get("empresa_id")
    cantidad = data.get("cantidad", 0)  # puede ser negativo
    sub = db.get_suscripcion_activa(empresa_id)
    if not sub:
        return jsonify({"error": "La empresa no tiene suscripcion activa"}), 400
    nuevo = max(0, sub.get("consultas_adicionales", 0) + cantidad)
    db.update_suscripcion(sub["id"], consultas_adicionales=nuevo)
    return jsonify({"ok": True, "consultas_adicionales": nuevo})


# ── Motor de cupos por rubro (bloque B2 de RECON-GUARD) ─────────────
# Pantalla /cupos y API /api/caps, /api/actors y /api/needs. La lógica vive en
# backend/services (budget_engine y cupos_libro), en la raíz del repositorio.
# Si backend/ no está (p. ej. la imagen Docker, cuyo contexto es cumplimientopro/),
# la app arranca igual, sin /cupos.
try:
    import cupos_web  # noqa: E402
except ImportError as _e_cupos:
    cupos_web = None
    print(f"[WARN] Motor de cupos no disponible (falta backend/): {_e_cupos}")


def _usuario_cupos():
    usuario, _ = get_current_user()
    return (usuario or {}).get("email") or "desconocido"


def _puede_reiniciar_cupos():
    usuario, _ = get_current_user()
    return MODO_LIBRE or (usuario or {}).get("email", "").lower() in SUPERADMIN_EMAILS


def _es_admin_cupos():
    # Administrador real (CUMPI_SUPERADMINS): asigna grupos. El modo libre no lo da.
    usuario, _ = get_current_user()
    return (usuario or {}).get("email", "").lower() in SUPERADMIN_EMAILS


if cupos_web is not None:
    app.register_blueprint(
        cupos_web.crear_blueprint(login_required, _usuario_cupos, _puede_reiniciar_cupos, es_admin=_es_admin_cupos)
    )


# ── Inicio ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5050)
    args, _ = parser.parse_known_args()
    print(f"\n  CumplimientoPRO iniciando en http://localhost:{args.port}\n")
    app.run(debug=False, host="0.0.0.0", port=args.port, threaded=True)
