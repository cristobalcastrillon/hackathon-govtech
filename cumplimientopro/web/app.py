"""
Forseti — Plataforma web de cumplimiento
Flask app principal
"""
import os
import re
import sqlite3
import sys
import unicodedata
import uuid
from pathlib import Path
from functools import wraps
from datetime import datetime, timedelta, timezone

# Carga opcional de cumplimientopro/.env en ejecución normal (sin pisar variables ya
# definidas en el entorno ni contaminar ejecuciones de pytest).
if "pytest" not in sys.modules and not os.environ.get("PYTEST_CURRENT_TEST"):
    _env_path = Path(__file__).resolve().parent.parent / ".env"
    if _env_path.is_file():
        try:
            from dotenv import load_dotenv
            load_dotenv(_env_path, override=False)
        except ImportError:
            pass

from flask import (Flask, session, redirect, url_for, request,
                   jsonify, render_template, make_response, send_file, abort)
from markupsafe import Markup

import database as db
import buscadores as bus
import extractor as ext
from nit import calcular_dv, separar_nit

_CROMA_UNSET = object()
croma_client = _CROMA_UNSET


def _get_croma():
    """Importa cumplimientopro/src/croma_client.py de forma perezosa si existe."""
    global croma_client
    if croma_client is _CROMA_UNSET:
        src_dir = str(Path(__file__).resolve().parent.parent / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        try:
            import croma_client as _cc
            croma_client = _cc
        except ImportError:
            croma_client = None
    return croma_client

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
    """Fuerza no-cache en capturas sensibles (Ley 1581) y JS/CSS, y agrega security headers."""
    if request.path.startswith("/static/screenshots/"):
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Pragma"] = "no-cache"
    elif request.path.startswith("/static/") and request.path.endswith((".js", ".css")):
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
    _atascadas = db.recuperar_postulaciones_enviando()
    if _atascadas:
        print(f"[init] {_atascadas} postulación(es) atascada(s) en 'enviando' recuperada(s)", flush=True)
except Exception as _e:
    print(f"[init] No se pudo recuperar jobs/postulaciones huérfanas: {_e}", flush=True)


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
            return redirect(url_for("login"))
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
            return redirect(url_for("inicio"))
        return f(*args, **kwargs)
    return decorated



# Base para el redirect de Wompi. Fija: el Host / X-Forwarded-Host lo controla el cliente.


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
        from contextlib import closing
        with closing(db.get_db()) as conn:
            conn.execute("SELECT 1").fetchone()
        info["db"] = "ok"
    except Exception as e:
        info["db"] = f"error: {e}"
        info["status"] = "error"
        return jsonify(info), 503
    info["status"] = "ok"
    return jsonify(info)


# ── Páginas y enrutamiento por rol ───────────────────────────────
# Hoy hay un solo rol modelado: el prospecto de proveedor (persona jurídica). Los
# superadministradores (CUMPI_SUPERADMINS) ven la lista de postulaciones.
def _es_superadmin(usuario):
    return bool(usuario) and usuario.get("email", "").lower() in SUPERADMIN_EMAILS


def _destino_por_rol(usuario):
    if _es_superadmin(usuario):
        return url_for("admin_postulaciones")
    # Con el motor de cupos, cada grupo entra a su módulo (Gobierno, Nación o Proveedores).
    return url_for("cupos.entrar") if cupos_web is not None else url_for("postulacion")


@app.route("/")
def inicio():
    """Entrada (bloque B2): elegir el módulo (Proveedores, Gobierno territorial o Nación) y ver
    cómo va el flujo. Es pública (cifras agregadas) y lleva a postularse o a ingresar. Sin el motor de cupos
    (falta backend/), cada rol va a su pantalla y quien no tiene sesión a postularse."""
    if cupos_web is not None:
        resp = make_response(render_template("inicio.html"))
        resp.headers["Cache-Control"] = "no-store"
        return resp
    usuario, _ = get_current_user()
    if not usuario or not usuario.get("activo") or session.get("sv", 0) != (usuario.get("session_version") or 0):
        return redirect(url_for("postulacion"))
    return redirect(_destino_por_rol(usuario))


@app.route("/landing")
@app.route("/register")
@app.route("/wallet")
@app.route("/planes")
def rutas_antiguas():
    return redirect(url_for("inicio"))


@app.route("/login", methods=["GET", "POST"])
@rate_limit("10 per minute")
def login():
    if request.method == "GET":
        return render_template("login.html")

    data = request.get_json(silent=True) or request.form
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
        return jsonify({"ok": True, "destino": _destino_por_rol(usuario)})
    return redirect(_destino_por_rol(usuario))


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




@app.route("/api/me")
@login_required
def api_me():
    usuario, empresa = get_current_user()
    if not usuario:
        return jsonify({"error": "Sesión inválida"}), 401
    return jsonify({
        "usuario": {k: v for k, v in usuario.items() if k != "password_hash"},
        "empresa": empresa,
        "es_superadmin": _es_superadmin(usuario),
        "destino": _destino_por_rol(usuario),
    })








# ── API: contrapartes ──────────────────────────────────────────────


# ── API: consultas ─────────────────────────────────────────────────


# ── API: analizar (async job) ──────────────────────────────────────
@app.route("/api/analizar", methods=["POST"])
@rate_limit("30 per hour")
@login_required
def api_analizar():
    usuario, empresa = get_current_user()
    data = request.get_json(silent=True) or {}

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

    # Ya no hay planes ni cupos. Los proveedores no lanzan consultas a mano (serían
    # búsquedas de cualquier persona): su consulta sale sola al enviar la postulación.
    # /api/analizar queda para superadministradores, p. ej. la cuenta del adaptador
    # backend/services/restrictive_lists.py, que debe estar en CUMPI_SUPERADMINS.
    if not _es_superadmin(usuario):
        return jsonify({"error": "Solo los administradores pueden lanzar consultas directas."}), 403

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
    db.actualizar_job_postulacion(job_id, nuevo)
    return jsonify({"job_id": nuevo, "ok": True, "consulta": _estado_consulta(nuevo)})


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

    # Los proveedores suben sus documentos por /api/postulacion/documento
    if not _es_superadmin(usuario):
        return jsonify({"error": "Sube los documentos desde tu postulación."}), 403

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
<title>Reporte no encontrado · Forseti</title>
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
  <a href="/">Volver a Forseti</a>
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
    "inhabilidades": "alto", "dian": "alto", "supersociedades_croma": "alto",
    "policia": "medio", "procuraduria": "medio", "contraloria": "medio", "registraduria": "medio",
    "bdme": "medio", "bm": "medio", "bid": "medio", "pep": "medio",
    "pep_funcion_publica": "medio", "rues_croma": "medio",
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
    "razon_social": "Razón social", "sigla": "Sigla", "nit": "NIT",
    "camara_comercio": "Cámara de Comercio", "matricula": "Matrícula",
    "estado_matricula": "Estado matrícula", "fecha_matricula": "Fecha matrícula",
    "ultimo_ano_renovado": "Último año renovado", "organizacion_juridica": "Organización jurídica",
    "ciiu_principal": "CIIU principal", "ciiu": "CIIU", "extincion_dominio": "Extinción de dominio",
    "activos": "Activos", "pasivos": "Pasivos", "patrimonio": "Patrimonio",
    "ingresos": "Ingresos", "utilidad": "Utilidad",
    "cargo": "Cargo", "entidad": "Entidad", "pep_activo": "PEP activo",
    "familiar_pep": "Familiar PEP", "exposed_now": "PEP activo",
    "related_to_exposed_now": "Familiar / relacionado PEP", "estado_cedula": "Estado cédula",
    "proceso": "Proceso", "radicado": "Radicado", "estado_proceso": "Estado del proceso",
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
    origen_fuente = (
        r.get("origen_fuente")
        or r.get("fuente_api")
        or r.get("origen_datos")
        or r.get("origen")
        or meta.get("origen")
        or ""
    )
    portal = r.get("portal") or meta.get("portal", "")
    if str(origen_fuente).strip().lower() == "croma":
        origen_fuente = "Croma API"
    elif not origen_fuente and (
        str(r.get("via") or "").lower() == "croma"
        or "croma" in str(portal).lower()
        or lid in ("pep_funcion_publica", "rues_croma", "supersociedades_croma")
    ):
        origen_fuente = "Croma API"
    return {
        "lista_id": lid,
        "lista_nombre": r.get("lista_nombre", meta.get("nombre", lid)),
        "estado": estado,
        "estado_texto": r.get("estado_texto", ""),
        "encontrados": r.get("encontrados", 0),
        "alerta_critica": bool(r.get("alerta_critica")),
        "error": estado == "no_consultada",
        "error_msg": str(r.get("error") or "")[:300],
        "omitida": estado == "omitida",
        "portal": portal,
        "origen_fuente": origen_fuente,
        "registros_detalle": registros_detalle,
        "screenshot_url": screenshot_url,
        "detalle": detalle[:500],
        "sujeto": r.get("sujeto") or r.get("representante") or "",
        "busca_por_nombre": set(meta.get("req", [])) == {"nombre"} and not r.get("por_documento"),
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
        nivel = "alto" if e.get("alerta_critica") else _NIVEL_COINCIDENCIA.get(e["lista_id"], "medio")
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
                    "encontrados": 0, "registros": [], "interrumpida": True}))
    else:
        hechas_jur = {
            (bool(r.get("es_empresa")), (r.get("representante") or r.get("sujeto") or "").strip().lower(), r.get("lista_id"))
            for r in resultados
        }
        reps_lista = datos.get("representantes_legales") or []
        for p in job.get("progreso", []):
            if p.get("es_separador"):
                continue
            prog_id = str(p.get("lista") or "")
            m = re.match(r"^(emp|rep(\d+))_(.+)$", prog_id)
            if not m or m.group(3) not in bus.LISTAS:
                continue
            lid = m.group(3)
            es_emp = m.group(1) == "emp"
            if es_emp:
                sujeto = (datos.get("nombre") or "").strip()
            else:
                ridx = int(m.group(2))
                rep_info = reps_lista[ridx] if ridx < len(reps_lista) and isinstance(reps_lista[ridx], dict) else {}
                sujeto = (rep_info.get("nombre") or "").strip()
            clave = (es_emp, sujeto.lower(), lid)
            if clave not in hechas_jur:
                extra = {"es_empresa": True} if es_emp else {"representante": sujeto}
                resultados.append(bus._finalizar_resultado(lid, {
                    "error": "La consulta se interrumpió antes de terminar esta fuente",
                    "encontrados": 0, "registros": [], "interrumpida": True,
                    "sujeto": sujeto, **extra}))
                hechas_jur.add(clave)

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
        cat = "pep" if e["lista_id"] in ("pep", "pep_funcion_publica") else bus.LISTAS.get(e["lista_id"], {}).get("cat", "internacional")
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
        emp_res = list(datos.get("empresa_resultados") or [])
        emp_lids = {r.get("lista_id") for r in emp_res if isinstance(r, dict)}
        for r in resultados:
            if r.get("es_empresa") and r.get("lista_id") not in emp_lids:
                emp_res.append(r)
                emp_lids.add(r.get("lista_id"))
        if emp_res:
            empresa_reporte = _bloque(nombre, emp_res, nit=nit)

        reps_datos = datos.get("representantes_resultados") or []
        if reps_datos:
            for rep_data in reps_datos:
                rnom = (rep_data.get("nombre") or "").strip()
                r_res = list(rep_data.get("resultados") or [])
                r_lids = {r.get("lista_id") for r in r_res if isinstance(r, dict)}
                for r in resultados:
                    if not r.get("es_empresa") and (r.get("representante") or r.get("sujeto") or "").strip().lower() == rnom.lower():
                        if r.get("lista_id") not in r_lids:
                            r_res.append(r)
                            r_lids.add(r.get("lista_id"))
                representantes_reporte.append(_bloque(
                    rnom, r_res,
                    cedula=rep_data.get("cedula", ""), cargo=rep_data.get("cargo", "")))
        else:
            por_rep = {}
            for r in resultados:
                if not r.get("es_empresa") and (r.get("representante") or r.get("sujeto")):
                    rnom = (r.get("representante") or r.get("sujeto") or "").strip()
                    por_rep.setdefault(rnom, []).append(r)
            for rnom, r_res in por_rep.items():
                representantes_reporte.append(_bloque(rnom, r_res, cedula="", cargo=""))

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

    tiene_fallidas = bool(fuentes_error) or (
        bool(empresa_reporte and any(f["estado"] == "no_consultada" for f in empresa_reporte["resultados"]))
        or any(f["estado"] == "no_consultada" for rep in representantes_reporte for f in rep["resultados"])
    )

    return render_template("reporte.html",
        job_id=job_id,
        tiene_fallidas=tiene_fallidas,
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








# ── Postulación de proveedores (onboarding) ──────────────────────
# Recorrido: 1) crear cuenta (empresa + usuario) → 2) datos de la empresa y de sus
# representantes legales, en borrador → 3) enviar: se lanza sola la consulta en listas
# restrictivas y el proveedor sigue su estado y su reporte en la misma pantalla.
LISTAS_POSTULACION = [l for l in bus.LISTAS_NACIONAL if l in bus.LISTAS]
_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_RE_TEXTO_PROHIBIDO = re.compile(r"[<>`\\]")
_CAMPOS_EMPRESA = ("razon_social", "ciudad", "direccion", "tipo_empresa", "objeto_social", "fecha_constitucion")
_CAMPOS_REP = ("nombre", "cedula", "cargo", "fecha_expedicion", "tipo_documento")
_TIPOS_DOC_REP = {"CC", "CE", "PA", "PPT", "PEP", "TI"}


def _texto(v, n=200):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _limpiar_postulacion(data):
    """Borrador: se guarda lo que haya, sin exigir campos. Devuelve (datos, reps, errores)."""
    errores = {}
    d = data.get("datos") if isinstance(data.get("datos"), dict) else {}
    datos = {k: _texto(d.get(k), 300 if k == "objeto_social" else 200) for k in _CAMPOS_EMPRESA if d.get(k)}
    for k, v in datos.items():
        if _RE_TEXTO_PROHIBIDO.search(v):
            errores[f"datos.{k}"] = "No puede contener < > ` \\"
    reps = []
    lista = data.get("representantes") if isinstance(data.get("representantes"), list) else []
    for i, r in enumerate(lista[:MAX_REPRESENTANTES]):
        if not isinstance(r, dict):
            continue
        rep = {k: _texto(r.get(k)) for k in _CAMPOS_REP if r.get(k)}
        tipo_doc = (rep.get("tipo_documento") or "CC").upper()
        if tipo_doc not in _TIPOS_DOC_REP:
            errores[f"rep.{i}.tipo_documento"] = "Tipo de documento inválido (usa CC, CE, PA o PPT)."
            tipo_doc = "CC"
        elif rep.get("tipo_documento"):
            rep["tipo_documento"] = tipo_doc
        if rep.get("nombre") and _RE_TEXTO_PROHIBIDO.search(rep["nombre"]):
            errores[f"rep.{i}.nombre"] = "No puede contener < > ` \\"
        if rep.get("cedula"):
            try:
                rep["cedula"] = _normalizar_documento(rep["cedula"], tipo_doc)
            except ValueError:
                errores[f"rep.{i}.cedula"] = (
                    "Documento inválido: letras y dígitos (3 a 20)."
                    if tipo_doc in _DOCS_ALFANUMERICOS
                    else "Cédula inválida: solo dígitos (3 a 20)."
                )
        if rep.get("fecha_expedicion"):
            try:
                rep["fecha_expedicion"] = _normalizar_fecha(rep["fecha_expedicion"])
            except ValueError:
                errores[f"rep.{i}.fecha_expedicion"] = "Fecha inválida: usa DD/MM/AAAA."
        if rep:
            reps.append(rep)
    if len(lista) > MAX_REPRESENTANTES:
        errores["representantes"] = f"Máximo {MAX_REPRESENTANTES} representantes legales."
    return datos, reps, errores


DOCUMENTOS_POSTULACION = {"rut": "RUT", "camara_comercio": "Certificado de Cámara de Comercio"}


def _info_documentos(empresa_id, documentos):
    """Lo que se muestra de cada documento (sin rutas del servidor)."""
    return {t: {"archivo": d.get("archivo"), "subido": d.get("subido"), "reconocido": d.get("reconocido"),
                "nit": d.get("nit"),
                **({"error": d.get("error")} if d.get("error") else {}),
                "url": url_for("descargar_documento", empresa_id=empresa_id, tipo=t)}
            for t, d in (documentos or {}).items() if t in DOCUMENTOS_POSTULACION}


def _errores_documentos(documentos, nit_cuenta):
    errores = {}
    for t, nombre in DOCUMENTOS_POSTULACION.items():
        d = (documentos or {}).get(t)
        if not d:
            errores[f"documentos.{t}"] = f"Sube el PDF del {nombre}."
        elif d.get("error"):
            errores[f"documentos.{t}"] = (
                f"No se pudo validar el {nombre} ({d['error']}). "
                "Sube un PDF legible y válido de tu empresa."
            )
        elif not d.get("reconocido"):
            errores[f"documentos.{t}"] = (
                f"El archivo subido no se reconoció como {nombre}. "
                "Verifica que sea el documento correcto y legible."
            )
        elif not d.get("nit"):
            errores[f"documentos.{t}"] = (
                f"No se pudo verificar el NIT en el {nombre}. "
                "Sube un PDF legible donde aparezca el NIT de tu empresa."
            )
        elif nit_cuenta and separar_nit(d["nit"], nit_cuenta)[0] != nit_cuenta:
            # Se vuelve a separar el DV: documentos guardados antes de este cambio lo traen pegado
            errores[f"documentos.{t}"] = (f"El NIT del {nombre} ({d['nit']}) no coincide con el de la cuenta "
                                          f"({nit_cuenta}). Sube el documento de tu empresa.")
    return errores


def _faltantes_para_enviar(datos, reps):
    errores = {}
    if not datos.get("razon_social"):
        errores["datos.razon_social"] = "La razón social es obligatoria."
    if not datos.get("ciudad"):
        errores["datos.ciudad"] = "La ciudad es obligatoria."
    if not reps:
        errores["representantes"] = "Agrega al menos un representante legal."
    for i, r in enumerate(reps):
        for k, msg in (("nombre", "El nombre es obligatorio."), ("cedula", "La cédula es obligatoria."),
                       ("fecha_expedicion", "La fecha de expedición es obligatoria.")):
            if not r.get(k):
                errores[f"rep.{i}.{k}"] = msg
    return errores


# Respuestas de los portales que indican un dato mal escrito (número o fecha de expedición),
# no una falla del portal: el proveedor puede corregirlo y volver a enviar.
_RE_ERROR_DE_DATOS = re.compile(
    r"rechaz[óo] el documento|no se encuentra registrad|no existe|no coincide|fecha de expedici[óo]n"
    r"|documento (?:es )?(?:inv[áa]lido|no v[áa]lido|incorrecto)|n[úu]mero de (?:documento|c[ée]dula) inv[áa]lido",
    re.I)


def _causa_falla(motivo: str) -> str:
    """'interrumpida' (reinicio del servidor), 'datos' (el portal rechazó el dato) o 'fuente'
    (el portal no respondió, captcha, tiempo agotado)."""
    if re.search(r"interrump|se reinici", motivo or "", re.I):
        return "interrumpida"
    return "datos" if _RE_ERROR_DE_DATOS.search(motivo or "") else "fuente"


def _fallas_consulta(job: dict) -> tuple:
    """(fuentes que no se pudieron consultar, causa principal) para explicárselo al proveedor."""
    fallidas = []
    for r in job.get("resultados") or []:
        if isinstance(r, dict) and r.get("estado") == "no_consultada":
            motivo = re.sub(r"^No se pudo consultar[^:]*:\s*", "", str(r.get("error") or "")).strip()
            fallidas.append({"fuente": r.get("lista_nombre") or r.get("lista_id") or "",
                             "sujeto": r.get("sujeto") or "", "motivo": motivo[:240],
                             "causa": _causa_falla(motivo)})
    if job.get("status") == "error" and re.search(r"interrump|reinici", job.get("resumen") or "", re.I):
        causa = "interrumpida"
    elif any(f["causa"] == "datos" for f in fallidas):
        causa = "datos"
    elif job.get("status") == "error" or fallidas:
        causa = "fuente"
    else:
        causa = None
    return fallidas, causa


def _estado_consulta(job_id):
    """Resumen del avance de la consulta en listas para la pantalla del proveedor."""
    job = bus.get_job(job_id) if job_id else None
    if not job:
        return None
    hechas, total = db.contadores_job(job)
    total = job.get("total_listas") or total
    hechas = job.get("completadas") or hechas
    terminada = job.get("status") in ("done", "error")
    fallidas, causa = _fallas_consulta(job) if terminada else ([], None)
    return {
        "job_id": job_id,
        "status": job.get("status"),
        "completadas": hechas,
        "total": total,
        "porcentaje": round(hechas / total * 100) if total else 0,
        "reporte_url": url_for("reporte", job_id=job_id) if job.get("status") == "done" else None,
        "fallidas": fallidas,
        "causa": causa,
        # Con una falla, el proveedor puede reabrir la postulación, corregir y volver a enviar
        "puede_corregir": bool(causa),
    }


@app.route("/postulacion")
def postulacion():
    usuario, _ = get_current_user()
    if usuario and _es_superadmin(usuario):
        return redirect(url_for("admin_postulaciones"))
    resp = make_response(render_template("postulacion.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/registro", methods=["POST"])
@rate_limit("5 per minute")
def api_registro():
    """Paso 1 de la postulación: crea la empresa, la cuenta del proveedor y su borrador."""
    data = request.get_json(silent=True) or {}
    razon_social = _texto(data.get("razon_social"), 150)
    nombre = _texto(data.get("nombre"), 100)
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    errores = {}
    if not razon_social:
        errores["razon_social"] = "La razón social es obligatoria."
    elif _RE_TEXTO_PROHIBIDO.search(razon_social):
        errores["razon_social"] = "No puede contener < > ` \\"
    try:
        # Se acepta con o sin DV ("901928149-0", "901928149 0", "9019281490"): se guarda sin él
        nit, dv = separar_nit(data.get("nit"))
        if not re.fullmatch(r"\d{6,15}", nit):
            raise ValueError("NIT inválido: escribe solo los dígitos del NIT.")
        if dv and dv != calcular_dv(nit):
            raise ValueError(f"El dígito de verificación {dv} no corresponde al NIT {nit} "
                             f"(debería ser {calcular_dv(nit)}). Revisa el número.")
    except ValueError as e:
        errores["nit"] = str(e) if "NIT" in str(e) else "NIT inválido: escribe solo los dígitos del NIT."
        nit = ""
    if not nombre:
        errores["nombre"] = "Tu nombre es obligatorio."
    elif _RE_TEXTO_PROHIBIDO.search(nombre):
        errores["nombre"] = "No puede contener < > ` \\"
    if not _RE_EMAIL.match(email):
        errores["email"] = "Correo electrónico inválido."
    elif email in SUPERADMIN_EMAILS:
        errores["email"] = "Este correo no puede registrarse como proveedor."
    if len(password) < 10 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        errores["password"] = "Mínimo 10 caracteres, con al menos una letra y un número."
    if errores:
        return jsonify({"error": "Revisa los campos marcados.", "campos": errores}), 400

    uid, motivo = db.registrar_proveedor(razon_social, nit, nombre, email, password)
    if not uid:
        if motivo == "nit":
            return jsonify({"error": "Ya existe una postulación para este NIT. Inicia sesión con la cuenta que la creó.",
                            "campos": {"nit": "Este NIT ya está registrado."}}), 409
        return jsonify({"error": "Ese correo ya tiene una cuenta. Inicia sesión.",
                        "campos": {"email": "Este correo ya está registrado."}}), 409
    usuario = db.get_usuario(uid)
    session.clear()
    session["user_id"] = uid
    session["empresa_id"] = usuario["empresa_id"]
    session["sv"] = usuario.get("session_version") or 0
    return jsonify({"ok": True})


@app.route("/api/postulacion", methods=["GET", "PUT"])
@login_required
def api_postulacion():
    usuario, empresa = get_current_user()
    post = db.get_postulacion(empresa["id"])
    if not post:
        return jsonify({"error": "Esta cuenta no tiene una postulación."}), 404
    if request.method == "PUT":
        datos, reps, errores = _limpiar_postulacion(request.get_json(silent=True) or {})
        if errores:
            return jsonify({"error": "Revisa los campos marcados.", "campos": errores}), 400
        if not db.guardar_postulacion(empresa["id"], datos, reps):
            return jsonify({"error": "La postulación ya fue enviada y no se puede modificar."}), 409
        post = db.get_postulacion(empresa["id"])
    return jsonify({
        "estado": post["estado"],
        "nit": empresa.get("nit"),
        "datos": post["datos"],
        "representantes": post["representantes"],
        "documentos": _info_documentos(empresa["id"], post.get("documentos")),
        "enviada_at": post.get("enviada_at"),
        "contacto": {"nombre": usuario.get("nombre"), "email": usuario.get("email")},
        "consulta": _estado_consulta(post.get("job_id")),
    })


@app.route("/api/postulacion/enviar", methods=["POST"])
@rate_limit("10 per hour")
@login_required
def api_postulacion_enviar():
    """Envía la postulación y lanza la consulta en listas restrictivas de la empresa y
    de cada representante legal. Después ya no se puede editar."""
    usuario, empresa = get_current_user()
    post = db.get_postulacion(empresa["id"])
    if not post:
        return jsonify({"error": "Esta cuenta no tiene una postulación."}), 404
    datos, reps, errores = _limpiar_postulacion(request.get_json(silent=True) or {})
    errores.update(_faltantes_para_enviar(datos, reps))
    errores.update(_errores_documentos(post.get("documentos"), empresa.get("nit")))
    if errores:
        return jsonify({"error": "Faltan datos o hay campos con errores.", "campos": errores}), 400
    if not db.guardar_postulacion(empresa["id"], datos, reps) or not db.reservar_envio_postulacion(empresa["id"]):
        return jsonify({"error": "La postulación ya fue enviada."}), 409
    datos_job = {
        "nombre": datos["razon_social"], "tipo_persona": "juridica", "origen": "nacional",
        "tipo_documento": "NIT", "numero_documento": empresa["nit"], "nit": empresa["nit"],
        **{k: datos[k] for k in ("ciudad", "tipo_empresa", "objeto_social", "fecha_constitucion") if datos.get(k)},
        "empresa_id": empresa["id"],
    }
    reps_job = [{"nombre": r["nombre"], "cedula": r["cedula"],
                 "tipo_documento": (r.get("tipo_documento") or "CC").upper(),
                 "fecha_expedicion": r["fecha_expedicion"], **({"cargo": r["cargo"]} if r.get("cargo") else {})}
                for r in reps]
    try:
        job_id = bus.lanzar_busquedas_juridica(list(LISTAS_POSTULACION), datos_job, reps_job)
    except Exception:
        db.revertir_envio_postulacion(empresa["id"])
        raise
    db.completar_envio_postulacion(empresa["id"], job_id)
    return jsonify({"ok": True, "consulta": _estado_consulta(job_id)})


@app.route("/api/postulacion/reabrir", methods=["POST"])
@rate_limit("10 per hour")
@login_required
def api_postulacion_reabrir():
    """Vuelve la postulación a borrador cuando la verificación falló (reinicio, portal caído o
    dato rechazado), para corregir los datos y enviarla de nuevo. Se conservan datos y PDF."""
    usuario, empresa = get_current_user()
    post = db.get_postulacion(empresa["id"])
    if not post:
        return jsonify({"error": "Esta cuenta no tiene una postulación."}), 404
    if post["estado"] != "enviada":
        return jsonify({"error": "La postulación no está enviada."}), 409
    consulta = _estado_consulta(post.get("job_id"))
    if consulta and consulta["status"] not in ("done", "error"):
        return jsonify({"error": "La verificación sigue en curso: espera a que termine."}), 409
    if consulta and not consulta["puede_corregir"]:
        return jsonify({"error": "La verificación terminó sin fallas: no hace falta corregir nada."}), 409
    if not db.reabrir_postulacion(empresa["id"]):
        return jsonify({"error": "La postulación no está enviada."}), 409
    return jsonify({"ok": True})


@app.route("/api/postulacion/documento", methods=["POST"])
@rate_limit("30 per hour")
@login_required
def api_postulacion_documento():
    """Sube el PDF del RUT o de la Cámara de Comercio, lo guarda con la postulación y
    devuelve los datos extraídos (texto del PDF o, si es escaneado, la IA)."""
    usuario, empresa = get_current_user()
    post = db.get_postulacion(empresa["id"])
    if not post:
        return jsonify({"error": "Esta cuenta no tiene una postulación."}), 404
    if post["estado"] != "borrador":
        return jsonify({"error": "La postulación ya fue enviada: los documentos ya no se cambian."}), 409
    tipo = request.form.get("tipo", "")
    if tipo not in DOCUMENTOS_POSTULACION:
        return jsonify({"error": "Tipo de documento inválido."}), 400
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "No se envió ningún archivo."}), 400
    contenido = f.read()
    if len(contenido) < 100:
        return jsonify({"error": "El archivo PDF está vacío o corrupto."}), 400
    if not contenido.startswith(b"%PDF-") or not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "El documento debe ser un PDF."}), 400
    if len(contenido) > 20 * 1024 * 1024:
        return jsonify({"error": "El archivo supera 20 MB."}), 413

    datos = ext.extraer_camara_comercio(contenido)
    if not isinstance(datos, dict):
        datos = {"error": "No se pudo interpretar el PDF."}
    es_rut = datos.get("tipo_documento_fuente") == "RUT"
    es_camara = (not es_rut) and bool(
        datos.get("tipo_documento_fuente") == "CAMARA_COMERCIO"
        or datos.get("representantes_legales")
        or datos.get("objeto_social")
        or datos.get("matricula")
        or datos.get("camara_comercio")
    )
    if tipo == "camara_comercio" and es_rut:
        return jsonify({"error": "Este documento es un RUT. Súbelo en la casilla del RUT y aquí el certificado "
                                 "de Cámara de Comercio."}), 400
    if tipo == "rut" and es_camara:
        return jsonify({"error": "Este documento parece un certificado de Cámara de Comercio. Súbelo en su "
                                 "casilla y aquí el RUT de la DIAN."}), 400

    from werkzeug.utils import secure_filename
    nombre = (secure_filename(f.filename) or "documento.pdf")[-120:]
    ruta = UPLOAD_DIR / f"{uuid.uuid4()}.pdf"
    ruta.write_bytes(contenido)
    doc_id = db.guardar_documento(empresa_id=empresa["id"], nombre_archivo=nombre, tipo=tipo,
                                  ruta=str(ruta), datos_extraidos=datos)
    # El OCR trae el NIT con o sin DV y con cualquier separador: se compara sin DV
    error_ext = str(datos.get("error") or "").strip()
    nit_doc = separar_nit(datos.get("nit"), empresa.get("nit"))[0] if datos.get("nit") else ""
    reconocido = (not error_ext) and (es_rut if tipo == "rut" else bool(datos.get("razon_social")))
    info = {"documento_id": doc_id, "archivo": nombre,
            "subido": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "reconocido": reconocido,
            "nit": nit_doc,
            "error": error_ext}
    if not db.guardar_documento_postulacion(empresa["id"], tipo, info):
        return jsonify({"error": "La postulación ya fue enviada: los documentos ya no se cambian."}), 409
    return jsonify({"ok": True, "tipo": tipo, "datos": datos,
                    "documento": _info_documentos(empresa["id"], {tipo: info})[tipo]})


# ── API: Autollenado y verificación con Croma API ────────────────
def _clave_nombre_rep(nombre: str) -> str:
    """Normaliza nombre sin tildes ni orden de palabras para evitar duplicados."""
    n = unicodedata.normalize("NFD", str(nombre or ""))
    n = "".join(c for c in n if unicodedata.category(c) != "Mn").upper()
    return " ".join(sorted(w for w in re.split(r"\s+", n) if w))


def _croma_error_response(exc: Exception, cc):
    """Traduce excepciones de CromaError a JSON limpio (402/502/503) sin HTTP 500."""
    credits_cls = getattr(cc, "CromaCreditsError", ())
    auth_cls = getattr(cc, "CromaAuthError", ())
    upstream_cls = getattr(cc, "CromaUpstreamError", ())
    if credits_cls and isinstance(exc, credits_cls):
        return jsonify({"ok": False, "error": "Sin créditos disponibles en Croma API."}), 402
    if auth_cls and isinstance(exc, auth_cls):
        return jsonify({"ok": False, "error": "Servicio Croma API no autorizado o mal configurado."}), 503
    if upstream_cls and isinstance(exc, upstream_cls):
        return jsonify({"ok": False, "error": "La fuente consultada por Croma API no respondió correctamente."}), 502
    return jsonify({"ok": False, "error": "No se pudo completar la consulta en Croma API."}), 502


def _merge_rues_en_borrador(empresa_id: int, empresa_norm: dict) -> tuple[bool, int]:
    """Pre-llena de forma NO destructiva el borrador de la postulación actual en SQLite."""
    post = db.get_postulacion(empresa_id)
    if not post or post.get("estado") != "borrador":
        return False, 0

    datos = dict(post.get("datos") or {})
    cambios = False

    candidatos_datos = {
        "razon_social": _texto(empresa_norm.get("razon_social"), 150),
        "tipo_empresa": _texto(empresa_norm.get("organizacion_juridica"), 50),
    }
    fecha_mat = empresa_norm.get("fecha_matricula")
    if fecha_mat:
        try:
            candidatos_datos["fecha_constitucion"] = _normalizar_fecha(fecha_mat)
        except ValueError:
            pass

    for k, val in candidatos_datos.items():
        if val and not datos.get(k) and not _RE_TEXTO_PROHIBIDO.search(val):
            datos[k] = val
            cambios = True

    reps = [dict(r) for r in (post.get("representantes") or []) if isinstance(r, dict)]
    por_cedula = {}
    por_nombre = {}
    for rep in reps:
        ced = str(rep.get("cedula") or "").strip().upper()
        if ced:
            por_cedula[ced] = rep
        cnom = _clave_nombre_rep(rep.get("nombre") or "")
        if cnom:
            por_nombre[cnom] = rep

    agregados = 0
    for r in (empresa_norm.get("representantes_legales") or []):
        if not isinstance(r, dict):
            continue
        nombre_rep = _texto(r.get("nombre"), 120)
        if nombre_rep and _RE_TEXTO_PROHIBIDO.search(nombre_rep):
            nombre_rep = ""
        tipo_doc = str(r.get("tipo_documento") or "CC").strip().upper() or "CC"
        if tipo_doc not in _TIPOS_DOC_REP:
            tipo_doc = "CC"
        raw_doc = r.get("numero_documento") or r.get("cedula") or ""
        try:
            ced_rep = _normalizar_documento(raw_doc, tipo_doc) if raw_doc else ""
        except ValueError:
            ced_rep = ""
        cargo_rep = _texto(r.get("cargo"), 80)
        if cargo_rep and _RE_TEXTO_PROHIBIDO.search(cargo_rep):
            cargo_rep = ""

        if not nombre_rep and not ced_rep:
            continue

        cnom = _clave_nombre_rep(nombre_rep)
        existente = (por_cedula.get(ced_rep) if ced_rep else None) or (por_nombre.get(cnom) if cnom else None)
        if existente is not None:
            # Completar solo campos vacíos sin sobrescribir lo que editó el usuario
            if nombre_rep and not existente.get("nombre"):
                existente["nombre"] = nombre_rep
                cambios = True
            if ced_rep and not existente.get("cedula"):
                existente["cedula"] = ced_rep
                por_cedula[ced_rep] = existente
                cambios = True
            if cargo_rep and not existente.get("cargo"):
                existente["cargo"] = cargo_rep
                cambios = True
            if tipo_doc and (not existente.get("tipo_documento") or (existente.get("tipo_documento") == "CC" and tipo_doc != "CC")):
                existente["tipo_documento"] = tipo_doc
                cambios = True
        elif len(reps) < MAX_REPRESENTANTES:
            nuevo = {"tipo_documento": tipo_doc}
            if nombre_rep:
                nuevo["nombre"] = nombre_rep
            if ced_rep:
                nuevo["cedula"] = ced_rep
            if cargo_rep:
                nuevo["cargo"] = cargo_rep
            reps.append(nuevo)
            if ced_rep:
                por_cedula[ced_rep] = nuevo
            if cnom:
                por_nombre[cnom] = nuevo
            agregados += 1
            cambios = True

    if not cambios:
        return False, 0

    datos_limpios, reps_limpios, errores = _limpiar_postulacion({"datos": datos, "representantes": reps})
    if errores:
        return False, 0
    return bool(db.guardar_postulacion(empresa_id, datos_limpios, reps_limpios)), agregados


def _interpretar_registraduria_croma(raw) -> dict:
    payload = raw if isinstance(raw, dict) else {}
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    person = inner.get("person") if isinstance(inner.get("person"), dict) else {}
    raw_status = str(
        inner.get("status")
        or inner.get("vital_status")
        or inner.get("estado")
        or person.get("status")
        or person.get("vital_status")
        or payload.get("status")
        or payload.get("vital_status")
        or payload.get("estado")
        or ""
    ).strip().upper()

    if raw_status in ("ALIVE", "VIGENTE", "ACTIVA"):
        estado = "ALIVE"
    elif raw_status in ("DECEASED", "FALLECIDO", "CANCELADA_MUERTE") or "DECEASED" in raw_status or "MUERTE" in raw_status or "FALLEC" in raw_status:
        estado = "DECEASED"
    elif raw_status in ("NO_ENCONTRADA", "NOT_FOUND", "NO_EXISTE") or "NOT_FOUND" in raw_status or "NO_ENCONTRAD" in raw_status or inner.get("found") is False or payload.get("found") is False:
        estado = "NO_ENCONTRADA"
    else:
        estado = raw_status or "NO_ENCONTRADA"

    return {
        "consultada": True,
        "status": estado,
        "estado": estado,
        "raw": payload,
    }


def _interpretar_pep_croma(raw) -> dict:
    payload = raw if isinstance(raw, dict) else {}
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    person = inner.get("person") if isinstance(inner.get("person"), dict) else {}
    if isinstance(inner.get("results"), list) and inner["results"] and isinstance(inner["results"][0], dict):
        first = inner["results"][0]
    else:
        first = {}

    def _pick(*keys):
        for src in (inner, person, payload, first):
            if isinstance(src, dict):
                for k in keys:
                    if src.get(k) not in (None, ""):
                        return src[k]
        return None

    exposed_now = bool(_pick("exposed_now", "is_pep", "pep_activo"))
    related_now = bool(_pick("related_to_exposed_now", "related_pep", "familiar_pep"))
    exposed_before = bool(_pick("exposed_before", "was_exposed"))
    nombre = str(_pick("nombre", "name", "full_name", "fullName") or "").strip()

    return {
        "consultada": True,
        "exposed_now": exposed_now,
        "related_to_exposed_now": related_now,
        "exposed_before": exposed_before,
        "nombre": nombre,
        "raw": payload,
    }


@app.route("/api/croma/estado")
@login_required
def api_croma_estado():
    cc = _get_croma()
    disponible = False
    if cc is not None:
        try:
            disponible = bool(cc.croma_disponible())
        except Exception:
            disponible = False
    return jsonify({"disponible": disponible})


@app.route("/api/croma/autollenar-empresa", methods=["POST"])
@rate_limit("30 per hour")
@login_required
def api_croma_autollenar_empresa():
    usuario, empresa = get_current_user()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}

    nit_cuenta = (empresa or {}).get("nit") or ""
    nit_entrada = str(data.get("nit") or "").strip()
    nit, _dv = separar_nit(nit_entrada or nit_cuenta, nit_cuenta)
    if not re.fullmatch(r"\d{6,15}", nit):
        return jsonify({"ok": False, "error": "NIT inválido o no disponible."}), 400

    cc = _get_croma()
    if cc is None or not cc.croma_disponible():
        return jsonify({"ok": False, "error": "Croma API no está configurada o disponible."}), 503

    croma_err = getattr(cc, "CromaError", Exception)
    try:
        raw = cc.consultar_rues_por_nit(nit)
        empresa_norm = cc.normalizar_rues_empresa(raw)
    except croma_err as exc:
        return _croma_error_response(exc, cc)

    if not isinstance(empresa_norm, dict) or not empresa_norm.get("encontrado"):
        return jsonify({
            "ok": False,
            "encontrado": False,
            "empresa": empresa_norm if isinstance(empresa_norm, dict) else {"encontrado": False},
            "error": "No se encontró información en RUES para ese NIT.",
        }), 404

    resp = {"ok": True, "empresa": empresa_norm}
    if data.get("guardar_borrador") and empresa:
        actualizado, agregados = _merge_rues_en_borrador(empresa["id"], empresa_norm)
        resp["borrador_actualizado"] = actualizado
        resp["representantes_agregados"] = agregados
    return jsonify(resp)


@app.route("/api/croma/autollenar-persona", methods=["POST"])
@rate_limit("60 per hour")
@login_required
def api_croma_autollenar_persona():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Cuerpo JSON inválido."}), 400

    tipo_doc = str(data.get("tipo_documento") or "CC").strip().upper() or "CC"
    if tipo_doc not in _TIPOS_DOC_REP:
        return jsonify({"ok": False, "error": "Tipo de documento inválido (usa CC, CE, PA, PPT, PEP o TI)."}), 400

    raw_num = data.get("numero_documento") if data.get("numero_documento") not in (None, "") else data.get("cedula")
    if not raw_num:
        return jsonify({"ok": False, "error": "El número de documento es obligatorio."}), 400
    try:
        num_doc = _normalizar_documento(raw_num, tipo_doc)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    cc = _get_croma()
    if cc is None or not cc.croma_disponible():
        return jsonify({"ok": False, "error": "Croma API no está configurada o disponible."}), 503

    croma_err = getattr(cc, "CromaError", Exception)
    alertas = []

    try:
        if tipo_doc == "CC" and re.fullmatch(r"[1-9]\d{4,11}", num_doc):
            reg_raw = cc.consultar_registraduria(num_doc)
            registraduria = _interpretar_registraduria_croma(reg_raw)
            if registraduria["estado"] == "DECEASED":
                alertas.append({"codigo": "CEDULA_FALLECIDO", "nivel": "alto", "texto": "Cédula cancelada (fallecido)"})
            elif registraduria["estado"] == "NO_ENCONTRADA":
                alertas.append({"codigo": "CEDULA_NO_ENCONTRADA", "nivel": "medio", "texto": "Cédula no encontrada en Registraduría"})
        else:
            registraduria = {
                "consultada": False,
                "status": "NO_APLICA",
                "estado": "NO_APLICA",
                "motivo": "Registraduría solo aplica para CC de 5 a 12 dígitos sin cero inicial.",
            }

        pep_raw = cc.consultar_pep(num_doc)
        pep = _interpretar_pep_croma(pep_raw)
        if pep["exposed_now"]:
            alertas.append({"codigo": "PEP_ACTIVO", "nivel": "medio", "texto": "PEP activo"})
        if pep["related_to_exposed_now"]:
            alertas.append({"codigo": "FAMILIAR_PEP", "nivel": "medio", "texto": "Familiar PEP"})
    except croma_err as exc:
        return _croma_error_response(exc, cc)

    return jsonify({
        "ok": True,
        "tipo_documento": tipo_doc,
        "numero_documento": num_doc,
        "nombre": pep.get("nombre") or "",
        "registraduria": registraduria,
        "pep": pep,
        "alertas": alertas,
    })


@app.route("/documentos/<int:empresa_id>/<tipo>")
@login_required
def descargar_documento(empresa_id, tipo):
    """PDF de la postulación: solo para la empresa dueña o un superadministrador."""
    usuario, empresa = get_current_user()
    if not (_es_superadmin(usuario) or empresa["id"] == empresa_id) or tipo not in DOCUMENTOS_POSTULACION:
        abort(404)
    post = db.get_postulacion(empresa_id)
    info = (post or {}).get("documentos", {}).get(tipo)
    doc = db.get_documento(info["documento_id"], empresa_id) if info else None
    if not doc or not Path(doc["ruta"]).is_file():
        abort(404)
    emp = db.get_empresa(empresa_id) or {}
    nombre = f"{'RUT' if tipo == 'rut' else 'Camara-de-Comercio'}-{emp.get('nit') or empresa_id}.pdf"
    resp = send_file(doc["ruta"], mimetype="application/pdf", download_name=nombre)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ── Administración: postulaciones recibidas ──────────────────────
@app.route("/admin")
@login_required
@admin_required
def admin_postulaciones():
    return render_template("admin.html")


@app.route("/api/admin/postulaciones")
@login_required
@admin_required
def api_admin_postulaciones():
    out = []
    for p in db.listar_postulaciones():
        out.append({
            "empresa": p["datos"].get("razon_social") or p["empresa_nombre"],
            "nit": p["empresa_nit"],
            "contacto": p["contacto_nombre"], "email": p["contacto_email"],
            "estado": p["estado"], "representantes": len(p["representantes"]),
            "creada": p["created_at"], "enviada": p.get("enviada_at"),
            "consulta": _estado_consulta(p.get("job_id")),
            "documentos": _info_documentos(p["empresa_id"], p.get("documentos")),
            # Verificaciones que fallaron y el proveedor reabrió para corregir
            "intentos_anteriores": [{"reporte_url": c["reporte_url"], "causa": c["causa"]}
                                    for c in map(_estado_consulta, p.get("jobs_anteriores") or []) if c],
        })
    return jsonify(out)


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


def _es_admin_cupos():
    # Administrador (CUMPI_SUPERADMINS): asigna grupos y abre libros nuevos.
    usuario, _ = get_current_user()
    return _es_superadmin(usuario)


def _postulacion_para_macheo(post, nit, nombre):
    # Solo datos de la empresa: el macheo no recibe contactos ni representantes.
    datos = post.get("datos") or {}
    return {
        "nit": nit,
        "razon_social": datos.get("razon_social") or nombre,
        "objeto_social": datos.get("objeto_social"),
        "ciudad": datos.get("ciudad"),
        "estado": post.get("estado"),
        "job_id": post.get("job_id"),
        "enviada": post.get("enviada_at"),
    }


def _proveedor_cupos():
    usuario, empresa = get_current_user()
    if not usuario or not empresa or _es_superadmin(usuario):
        return None
    post = db.get_postulacion(empresa["id"])
    return _postulacion_para_macheo(post, empresa.get("nit"), empresa.get("nombre")) if post else None


def _consulta_cupos(job_id):
    # La consulta trae representantes: solo la lee macheo.debida_diligencia, que no los devuelve.
    job = bus.get_job(job_id) if job_id else None
    return {"status": job.get("status"), "resultados": job.get("resultados") or []} if job else None


def _postulaciones_cupos():
    return [_postulacion_para_macheo(p, p.get("empresa_nit"), p.get("empresa_nombre"))
            for p in db.listar_postulaciones()]


def _expedientes_cupos():
    # Tablero del Estado: qué PDF tiene cada postulación y cómo va su consulta de listas.
    # Sin rutas del servidor, contactos ni representantes.
    out = {}
    for p in db.listar_postulaciones():
        docs = p.get("documentos") or {}
        job = bus.get_job(p["job_id"]) if p.get("job_id") else None
        out[p.get("empresa_nit")] = {
            "empresa_id": p["empresa_id"],
            "razon_social": (p.get("datos") or {}).get("razon_social") or p.get("empresa_nombre"),
            "estado": p.get("estado"),
            "documentos": {t: {"subido": d.get("subido")} for t, d in docs.items()
                           if t in DOCUMENTOS_POSTULACION and d.get("documento_id")},
            "job_id": p.get("job_id"),
            "consulta": (job or {}).get("status"),
        }
    return out


def _archivos_cupos(nit):
    # Explorador de la Nación (pedido de Daniel, 2026-12-13): la Nación abre el RUT, la Cámara de
    # Comercio, el reporte y los pantallazos de la debida diligencia de una empresa, y cada apertura
    # queda en el libro (DOCUMENTO_CONSULTADO). Devuelve rutas del servidor: el blueprint solo las usa
    # para enviar el archivo, nunca las pone en JSON. `resultados` trae nombres de representantes:
    # explorador.diligencia los quita antes de mostrarlos.
    post = next((p for p in db.listar_postulaciones() if p.get("empresa_nit") == nit), None)
    if not post:
        return None
    documentos = {}
    for tipo, info in (post.get("documentos") or {}).items():
        if tipo in DOCUMENTOS_POSTULACION and info.get("documento_id"):
            doc = db.get_documento(info["documento_id"], post["empresa_id"])
            if doc and Path(doc["ruta"]).is_file():
                documentos[tipo] = doc["ruta"]
    job = bus.get_job(post["job_id"]) if post.get("job_id") else None
    capturas = {}
    if job:
        datos = job.get("datos") or {}
        grupos = [job.get("resultados") or [], datos.get("empresa_resultados") or []]
        grupos += [r.get("resultados") or [] for r in datos.get("representantes_resultados") or [] if isinstance(r, dict)]
        carpeta = Path(app.static_folder) / "screenshots"
        for r in (x for grupo in grupos for x in grupo if isinstance(x, dict)):
            url = str(r.get("screenshot_url") or "")
            nombre = url.rsplit("/", 1)[-1]
            valido = url.startswith("/static/screenshots/") and re.fullmatch(r"[A-Za-z0-9._-]+\.(png|jpe?g|webp|pdf)", nombre)
            if valido and (carpeta / nombre).is_file():
                capturas[nombre] = {"ruta": str(carpeta / nombre), "lista_id": r.get("lista_id")}
    return {
        "documentos": documentos,
        "capturas": capturas,
        "resultados": (job or {}).get("resultados") or [],
        "job_id": post.get("job_id"),
        "consulta": (job or {}).get("status"),
        "consulta_fin": (job or {}).get("finished_at"),
    }


if cupos_web is not None:
    app.register_blueprint(
        cupos_web.crear_blueprint(
            login_required, _usuario_cupos, _es_admin_cupos, es_admin=_es_admin_cupos,
            proveedor_actual=_proveedor_cupos, consulta_de=_consulta_cupos, postulaciones=_postulaciones_cupos,
            expedientes=_expedientes_cupos, archivos=_archivos_cupos, reporte=_generar_reporte,
        )
    )


# ── Inicio ─────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5050)
    args, _ = parser.parse_known_args()
    print(f"\n  Forseti iniciando en http://localhost:{args.port}\n")
    app.run(debug=False, host="0.0.0.0", port=args.port, threaded=True)
