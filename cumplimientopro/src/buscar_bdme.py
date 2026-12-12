import os
import time
import socket
import base64
import requests
from datetime import datetime
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import veredicto as vd

# ==============================================================
#  BDME – Boletín de Deudores Morosos del Estado
#  Portal: https://eris.contaduria.gov.co/BDME/#
#  Contaduría General de la Nación – Colombia
# ==============================================================

# ── Credenciales de acceso (desde el entorno, nunca en el código) ──
BDME_USUARIO    = os.environ.get("BDME_USUARIO", "")
BDME_PASSWORD   = os.environ.get("BDME_PASSWORD", "")

# ── APIs ──────────────────────────────────────────────────────
TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
RECAPTCHA_SITEKEY  = "6LcjpPwUAAAAAITxXi_1WDpOpzXfV0OztgN_Q2es"
URL_BDME           = "https://eris.contaduria.gov.co/BDME/#"
URL_BDME_CONSULTA  = "https://eris.contaduria.gov.co/BDME/"

# ── Proxy colombiano ─────────────────────────────────────────
# Prioridad: variable de entorno > auto-descubrimiento de proxy gratuito
COLOMBIA_PROXY = os.environ.get("COLOMBIA_PROXY", "")

# URL de API para obtener proxies colombianos frescos
_PROXY_API_URL = "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&country=co&protocol=http&proxy_format=protocolipport&format=text&timeout=5000"

# Cache de proxy funcional (evita re-descubrir en cada intento)
_working_proxy_cache = {"proxy": "", "ts": 0}
_PROXY_CACHE_TTL = 300  # 5 minutos


def _check_portal_reachable(host: str = "eris.contaduria.gov.co", port: int = 443, timeout: float = 8.0) -> bool:
    """Verifica rápidamente si el portal es alcanzable antes de abrir Playwright."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return True
    except (socket.timeout, socket.error, OSError):
        return False


def _encontrar_proxy_colombiano() -> str:
    """
    Busca un proxy HTTP colombiano funcional que pueda alcanzar el portal BDME.
    Retorna la URL del proxy (ej: 'http://1.2.3.4:8080') o '' si no encuentra.
    """
    import time as _t

    # 1. Si hay proxy configurado por env, usarlo directamente
    if COLOMBIA_PROXY:
        return COLOMBIA_PROXY

    # 2. Revisar cache
    now = _t.time()
    if _working_proxy_cache["proxy"] and (now - _working_proxy_cache["ts"]) < _PROXY_CACHE_TTL:
        print(f"   📋 Usando proxy en cache: {_working_proxy_cache['proxy']}")
        return _working_proxy_cache["proxy"]

    # 3. Descargar lista de proxies colombianos frescos
    print("   🔍 Buscando proxy colombiano funcional...")
    try:
        r = requests.get(_PROXY_API_URL, timeout=10)
        proxies = [p.strip() for p in r.text.strip().split("\n") if p.strip()]
    except Exception as e:
        print(f"   ❌ Error obteniendo lista de proxies: {e}")
        return ""

    if not proxies:
        print("   ❌ No se encontraron proxies colombianos disponibles.")
        return ""

    print(f"   📋 {len(proxies)} proxies colombianos encontrados. Probando...")

    # 4. Pre-filtrar con requests (HTTPS CONNECT rápido) antes de probar Playwright
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    candidates = []
    for proxy_url in proxies[:20]:
        try:
            resp = requests.get(
                URL_BDME_CONSULTA,
                proxies={"http": proxy_url, "https": proxy_url},
                timeout=12,
                verify=False,
            )
            if resp.status_code in (200, 301, 302) and len(resp.text) > 500:
                print(f"   ✅ Pre-test OK: {proxy_url} (HTTP {resp.status_code}, {len(resp.text)} bytes)")
                candidates.append(proxy_url)
                if len(candidates) >= 3:  # máximo 3 candidatos
                    break
        except Exception:
            pass

    if not candidates:
        print("   ❌ Ningún proxy colombiano pudo alcanzar el portal BDME.")
        return ""

    # Ya no validamos con Playwright aquí — el pre-check en requests es suficiente
    # y la validación con Playwright se hace en _intentar_bdme() directamente
    if candidates:
        best = candidates[0]
        _working_proxy_cache["proxy"] = best
        _working_proxy_cache["ts"] = now
        print(f"   ✅ Mejor proxy (requests): {best}")
        return best

    print("   ❌ Ningún proxy colombiano funciona para BDME.")
    return ""

modelo_gemini = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

# ── Opciones tipo de documento (valor del select GWT) ─────────
TIPO_DOC_OPCIONES = {
    "1": ("28979", "Cédula de Ciudadanía"),
    "2": ("28980", "NIT"),
    "3": ("28981", "Tarjeta de Identidad"),
    "4": ("28982", "Cédula de Extranjería"),
    "5": ("28983", "Pasaporte"),
    "6": ("263418","Permiso por Protección Temporal"),
}

# ── Opciones motivo de consulta ───────────────────────────────
MOTIVO_OPCIONES = {
    "1": ("2", "Relación contractual"),
    "2": ("3", "Evaluación de riesgos"),
    "3": ("4", "Estudios de mercado"),
    "4": ("5", "Investigaciones comerciales"),
    "5": ("6", "Investigaciones estadísticas"),
    "6": ("7", "Trámite ante entidad pública"),
    "7": ("8", "Trámite ante entidad privada"),
    "8": ("9", "Verificación de servidor público"),
}


def sep(char="─", n=65): print(char * n)


def resolver_captcha_2captcha(url_pagina: str, sitekey: str, enterprise: int = 0) -> str:
    """Resuelve reCAPTCHA usando 2Captcha (enterprise=0 para v2 checkbox)."""
    print("   🔐 Resolviendo reCAPTCHA con 2Captcha (~60 seg)...")
    try:
        r = requests.post(
            "http://2captcha.com/in.php",
            data={
                "key": TWOCAPTCHA_API_KEY,
                "method": "userrecaptcha",
                "googlekey": sitekey,
                "pageurl": url_pagina,
                "enterprise": enterprise,
                "json": 1,
            },
            timeout=30,
        )
        res = r.json()
        if res.get("status") != 1:
            print(f"   ❌ Error enviando CAPTCHA: {res.get('request')}")
            return ""

        captcha_id = res["request"]
        print(f"   ⏳ CAPTCHA en cola (ID: {captcha_id})...")

        for _ in range(50):
            time.sleep(3)
            poll = requests.get(
                "http://2captcha.com/res.php",
                params={"key": TWOCAPTCHA_API_KEY, "action": "get",
                        "id": captcha_id, "json": 1},
                timeout=15,
            )
            p = poll.json()
            if p.get("status") == 1:
                print("   ✅ CAPTCHA resuelto.")
                return p["request"]
            if p.get("request") != "CAPCHA_NOT_READY":
                print(f"   ❌ Error 2Captcha: {p.get('request')}")
                return ""

        print("   ❌ Timeout del CAPTCHA (150 s).")
        return ""
    except Exception as e:
        print(f"   ❌ Excepción 2Captcha: {e}")
        return ""


def pedir_datos_consulta() -> dict | None:
    """Pide al usuario tipo de documento, número e identificación y motivo."""
    sep("═")
    print("   📋 DATOS DE LA CONSULTA BDME")
    sep("═")

    # ── Tipo de documento ────────────────────────────────────
    print("\n  Tipo de documento:")
    for k, (val, desc) in TIPO_DOC_OPCIONES.items():
        print(f"  [{k}] {desc}")
    while True:
        sel_tipo = input("\n  Selecciona [1-6]: ").strip() or "1"
        if sel_tipo in TIPO_DOC_OPCIONES:
            tipo_val, tipo_desc = TIPO_DOC_OPCIONES[sel_tipo]
            break
        print(f"  ⚠️  Opción inválida.")

    # ── Número de identificación ──────────────────────────────
    numero = input(f"\n  Número de {tipo_desc}: ").strip()
    if not numero:
        print("  ⚠️  Número obligatorio.")
        return None

    # ── Motivo de consulta ────────────────────────────────────
    print("\n  Motivo de la consulta:")
    for k, (val, desc) in MOTIVO_OPCIONES.items():
        print(f"  [{k}] {desc}")
    while True:
        sel_motivo = input("\n  Selecciona [1-8] (Enter = Relación contractual): ").strip() or "1"
        if sel_motivo in MOTIVO_OPCIONES:
            motivo_val, motivo_desc = MOTIVO_OPCIONES[sel_motivo]
            break
        print(f"  ⚠️  Opción inválida.")

    return {
        "tipo_val":    tipo_val,
        "tipo_desc":   tipo_desc,
        "numero":      numero,
        "motivo_val":  motivo_val,
        "motivo_desc": motivo_desc,
    }


def _inyectar_token_captcha(page, token: str):
    """Inyecta un token de reCAPTCHA Enterprise resuelto en la página BDME."""
    # 1. Llenar textareas de g-recaptcha-response
    page.evaluate(f"""(() => {{
        document.querySelectorAll('textarea[name="g-recaptcha-response"]').forEach(ta => {{
            ta.style.display = 'block';
            ta.value = '{token}';
            ta.innerHTML = '{token}';
        }});
        const ta2 = document.getElementById('g-recaptcha-response');
        if (ta2) {{ ta2.value = '{token}'; ta2.innerHTML = '{token}'; }}
        document.querySelectorAll('textarea').forEach(ta => {{
            if (ta.id && ta.id.includes('recaptcha')) {{
                ta.value = '{token}'; ta.innerHTML = '{token}';
            }}
        }});
    }})()""")

    # 2. Sobreescribir grecaptcha API
    page.evaluate(f"""(() => {{
        window.grecaptcha = window.grecaptcha || {{}};
        window.grecaptcha.enterprise = window.grecaptcha.enterprise || {{}};
        window.grecaptcha.getResponse = function() {{ return '{token}'; }};
        window.grecaptcha.execute = function() {{ return Promise.resolve('{token}'); }};
        window.grecaptcha.enterprise.getResponse = function() {{ return '{token}'; }};
        window.grecaptcha.enterprise.execute = function() {{ return Promise.resolve('{token}'); }};
    }})()""")

    # 3. NO hacer callback traversal — causa loops infinitos por refs circulares.
    #    El textarea + grecaptcha.getResponse override es suficiente.
    time.sleep(0.5)


def _click_consultar(page):
    """Click en el botón Consultar del formulario BDME."""
    page.evaluate("""() => {
        const btns = Array.from(document.querySelectorAll('button.gwt-Button'));
        const b = btns.find(b => b.innerText.trim() === 'Consultar');
        if(b) b.click();
    }""")


def _hay_error_captcha(page) -> bool:
    """Detecta si la página muestra error de CAPTCHA."""
    return page.evaluate("""() => {
        const all = document.body.innerText || '';
        return all.includes('Captcha no válido') || all.includes('captcha no válido')
               || all.includes('presionar la caja') || all.includes('No soy un robot');
    }""")


def _cerrar_dialogos_bloqueantes(page) -> str:
    """
    Cierra diálogos modales que pueden bloquear el flujo tras el login:
      - 'Sesión activa en otro equipo' → click Aceptar/Continuar/Cerrar
      - Errores genéricos con botón 'Aceptar'
      - Avisos de términos y condiciones
    Retorna una etiqueta descriptiva si cerró algo, o '' si no había diálogos.
    NO modifica el flujo normal; solo actúa si detecta diálogos.
    """
    try:
        return page.evaluate("""() => {
            const body = (document.body.innerText || '').toLowerCase();
            // Señales típicas de diálogos bloqueantes en el portal BDME
            const patrones = [
                {match: ['sesión activa', 'sesion activa', 'sesión ya', 'otro equipo', 'cerrar sesión anterior'], label: 'sesion-activa', btns: ['Continuar','Aceptar','Sí','Si','Cerrar sesión']},
                {match: ['términos y condiciones', 'terminos y condiciones', 'acepto', 'aviso de privacidad'], label: 'terminos', btns: ['Acepto','Aceptar','Continuar']},
                {match: ['usuario o contraseña', 'credenciales inválidas', 'contraseña incorrecta'], label: 'credenciales-invalidas', btns: ['Aceptar']},
                {match: ['error', 'intente nuevamente', 'inténtelo'], label: 'error-generico', btns: ['Aceptar','Cerrar']},
            ];
            for (const p of patrones) {
                if (p.match.some(m => body.includes(m))) {
                    const btns = Array.from(document.querySelectorAll('button, input[type="button"], input[type="submit"], a.gwt-Anchor'));
                    for (const label of p.btns) {
                        const b = btns.find(x => (x.innerText || x.value || '').trim().toLowerCase() === label.toLowerCase());
                        if (b) { b.click(); return p.label; }
                    }
                }
            }
            return '';
        }""") or ''
    except Exception:
        return ''


def _resultado_listo(page) -> str:
    """
    Detecta si la página BDME ya cargó el resultado final de la consulta.
    Retorna:
      - 'negativo' si claramente no registra deudas
      - 'positivo' si registra deudas
      - 'error'    si el portal devolvió un error/modal
      - 'loading'  si aún se ve el loader o la página no terminó
      - 'indeterminado' si no hay loader pero tampoco keywords claras
        (→ igual se considera listo para screenshot; Gemini decide)
    """
    try:
        return page.evaluate("""() => {
            // 1. Loader GWT activo → aún cargando
            const loaders = Array.from(document.querySelectorAll('*')).filter(el => {
                const t = (el.innerText || '').trim().toLowerCase();
                const style = window.getComputedStyle(el);
                const visible = style.display !== 'none' && style.visibility !== 'hidden' && el.offsetParent !== null;
                return visible && (t === 'cargando' || t === 'cargando...' || t === 'procesando' || t === 'procesando...' || t === 'espere' || t === 'espere...');
            });
            if (loaders.length > 0) return 'loading';

            // 2. glassPanel de GWT (overlay de carga)
            const glass = document.querySelector('.gwt-PopupPanelGlass');
            if (glass && glass.offsetParent !== null) return 'loading';

            const body = (document.body.innerText || '').toLowerCase();

            // 3. Resultado negativo
            const negKw = ['no registra', 'no se encontraron', 'no se encontró', 'no se encontro',
                           'sin registros', 'no aparece', 'ningún registro', 'ningun registro'];
            if (negKw.some(k => body.includes(k))) return 'negativo';

            // 4. Resultado positivo
            const posKw = ['registra deuda', 'registra como', 'aparece como deudor',
                           'boletín de deudores', 'moroso del estado'];
            // El título del portal ya incluye 'boletín de deudores'; para ser positivo
            // necesitamos una coincidencia más fuerte
            const posStrong = ['registra deuda', 'aparece como deudor', 'moroso del estado'];
            if (posStrong.some(k => body.includes(k))) return 'positivo';

            // 5. Error
            if (body.includes('error al procesar') || body.includes('ocurrió un error')
                || body.includes('ocurrio un error') || body.includes('servicio no disponible')) {
                return 'error';
            }

            // 6. Si no hay loader ni texto claro, esperamos un poco más por defecto
            return 'indeterminado';
        }""") or 'indeterminado'
    except Exception:
        return 'indeterminado'


def _esperar_resultado_bdme(page, timeout_seg: int = 45) -> str:
    """
    Espera hasta que el resultado del BDME esté listo o se agote el timeout.
    Retorna el estado final ('negativo'|'positivo'|'error'|'indeterminado'|'loading').
    - Hace early-return en cuanto detecta keywords claras (mucho más rápido que esperar el timeout).
    - Si solo ve 'indeterminado' de forma estable por 6 segundos, asume que ya cargó lo que iba a cargar.
    """
    t0 = time.time()
    indet_desde = None
    ultimo = 'loading'
    while time.time() - t0 < timeout_seg:
        estado = _resultado_listo(page)
        ultimo = estado
        if estado in ('negativo', 'positivo', 'error'):
            print(f"   ⏱️  Resultado listo en {round(time.time()-t0,1)}s → {estado}")
            return estado
        if estado == 'indeterminado':
            if indet_desde is None:
                indet_desde = time.time()
            elif time.time() - indet_desde >= 6:
                print(f"   ⏱️  Sin loader ni keywords por 6s; capturando tras {round(time.time()-t0,1)}s")
                return 'indeterminado'
        else:
            # volvió a 'loading' → resetear contador de indeterminado
            indet_desde = None
        time.sleep(1)
    print(f"   ⏱️  Timeout {timeout_seg}s esperando resultado BDME; último estado: {ultimo}")
    return ultimo


def _login_exitoso(page) -> bool:
    """El login fue exitoso si el input de contraseña ya no está visible o apareció el select del form."""
    try:
        return page.evaluate("""() => {
            const pw = document.querySelector('input.gwt-PasswordTextBox');
            const pwVisible = pw && pw.offsetParent !== null;
            const selects = document.querySelectorAll('select.gwt-ListBox');
            return (!pwVisible) || selects.length > 0;
        }""")
    except Exception:
        return False


MAX_BDME_INTENTOS = 2  # reintentos completos si falla (host pequeño: 2 intentos × ~3min)
BDME_WATCHDOG_SEG  = 180  # timeout duro por intento completo


def _intentar_bdme(tipo_val: str, numero: str, motivo_val: str, proxy_url: str = "") -> bytes | None:
    """Un intento completo de consulta BDME."""
    import asyncio, threading
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

    # ── Watchdog global por intento: si supera BDME_WATCHDOG_SEG, fuerza cierre ──
    _watchdog_state = {"browser": None, "pw": None, "expired": False}
    def _watchdog():
        time.sleep(BDME_WATCHDOG_SEG)
        if _watchdog_state["browser"] is None and _watchdog_state["pw"] is None:
            return
        _watchdog_state["expired"] = True
        print(f"   ⏰ Watchdog BDME disparado tras {BDME_WATCHDOG_SEG}s → cerrando navegador.")
        try:
            if _watchdog_state["browser"]:
                _watchdog_state["browser"].close()
        except Exception:
            pass
        try:
            if _watchdog_state["pw"]:
                _watchdog_state["pw"].stop()
        except Exception:
            pass
    threading.Thread(target=_watchdog, daemon=True).start()

    pw = sync_playwright().start()
    _watchdog_state["pw"] = pw
    try:
        # ── Proxy colombiano ──
        launch_args = ["--no-sandbox"]
        proxy_cfg = None
        if proxy_url:
            print(f"   🌐 Usando proxy: {proxy_url}")
            proxy_cfg = {"server": proxy_url}

        if proxy_url:
            launch_args.append("--ignore-certificate-errors")

        browser = pw.chromium.launch(
            headless=True,
            args=launch_args,
            proxy=proxy_cfg,
        )
        _watchdog_state["browser"] = browser
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            ignore_https_errors=True,
        )
        page = context.new_page()

        # ── 1. Navegar al portal ──
        print("\n   🌐 Abriendo portal BDME...")
        page.goto(URL_BDME_CONSULTA, wait_until="domcontentloaded", timeout=45000)

        # ── 2. Esperar que GWT cargue (wait_for_selector único, sin polling fallback) ──
        print("   ⏳ Esperando carga de GWT...")
        gwt_loaded = False
        try:
            page.wait_for_selector('[class*="gwt-"]', timeout=50000, state="attached")
            gwt_loaded = True
            print("   ✅ GWT cargado")
        except Exception:
            pass

        if not gwt_loaded:
            print("   ❌ GWT no cargó en 50s")
            try:
                page.screenshot(path="/tmp/bdme_gwt_fail.png")
                body = page.evaluate("() => document.body.innerText.substring(0, 300)")
                print(f"   📄 Contenido: {body[:200]}")
            except Exception:
                pass
            browser.close()
            return None

        time.sleep(1)

        # ── 3. Click en "Consultas al Boletín" ──
        print("   🖱️  Abriendo módulo de consultas...")
        clicked = False
        for _ in range(4):
            try:
                loc = page.locator("text=Consultas al Boletín").first
                if loc.is_visible():
                    loc.click()
                    clicked = True
                    break
            except Exception:
                pass
            try:
                page.evaluate("""() => {
                    const links = Array.from(document.querySelectorAll('a, td, div, span'));
                    const t = links.find(el => el.innerText && el.innerText.includes('Consultas'));
                    if (t) { t.click(); return true; }
                    return false;
                }""")
                clicked = True
                break
            except Exception:
                pass
            time.sleep(2)

        time.sleep(1)

        # ── 4. Esperar formulario de login ────────────────────────────
        print("   ⏳ Esperando formulario de login...")
        try:
            page.wait_for_selector("input.gwt-PasswordTextBox",
                                   timeout=30000, state="visible")
        except Exception as e:
            print(f"   ❌ Formulario de login no encontrado: {e}")
            try:
                page.screenshot(path="/tmp/bdme_login_error.png")
                body = page.evaluate("() => document.body.innerText.substring(0, 300)")
                print(f"   📄 Contenido visible: {body[:200]}")
            except Exception:
                pass
            browser.close()
            return None

        # ── 4. Iniciar sesión ─────────────────────────────────────────
        print("   🔑 Iniciando sesión...")
        page.locator("input.gwt-TextBox").first.fill(BDME_USUARIO)
        page.locator("input.gwt-PasswordTextBox").first.fill(BDME_PASSWORD)
        page.locator("button.gwt-Button:has-text('Ingresar')").click()

        # ── 4.1 Polling corto: cerrar diálogos bloqueantes y detectar login OK ──
        #        Se hace en ventanas de 1s hasta 15s. Si detecta 'sesión activa' o
        #        diálogo similar, lo cierra y sigue esperando el form.
        print("   ⏳ Verificando estado post-login (diálogos + formulario)...")
        login_ok = False
        for i in range(15):
            time.sleep(1)
            cerrado = _cerrar_dialogos_bloqueantes(page)
            if cerrado:
                print(f"   🧹 Diálogo cerrado: {cerrado}")
                # Si era credenciales inválidas, abortar el intento sin esperar más
                if cerrado == 'credenciales-invalidas':
                    print("   ❌ Credenciales BDME inválidas.")
                    try: page.screenshot(path="/tmp/bdme_creds_error.png")
                    except Exception: pass
                    browser.close()
                    return None
                time.sleep(1)  # dar un tick después de cerrar diálogo

            if _login_exitoso(page):
                login_ok = True
                break

        # ── 5. Esperar formulario de consulta post-login ──────────────
        if not login_ok:
            print("   ⏳ Login aún no confirmado; esperando formulario...")
        try:
            page.wait_for_selector("select.gwt-ListBox",
                                   timeout=20000, state="attached")
        except Exception:
            # Antes de re-navegar, un último intento de cerrar diálogos residuales
            _cerrar_dialogos_bloqueantes(page)
            # Si no aparece, re-navegar al módulo consultas
            print("   🔄 Re-navegando al módulo consultas...")
            try:
                page.locator("text=Consultas al Boletín").first.click()
            except Exception:
                pass
            try:
                page.wait_for_selector("select.gwt-ListBox",
                                       timeout=15000, state="attached")
            except Exception as e:
                print(f"   ❌ Formulario de consulta no apareció: {e}")
                try:
                    page.screenshot(path="/tmp/bdme_form_error.png")
                    body = page.evaluate("() => document.body.innerText.substring(0, 300)")
                    print(f"   📄 Contenido visible: {body[:200]}")
                except Exception:
                    pass
                browser.close()
                return None
        time.sleep(1)
        print("   ✅ Sesión y formulario listos.")

        # ── 6. Llenar formulario ──────────────────────────────────────
        print("   📝 Llenando formulario...")
        page.evaluate(f"""() => {{
            const s = document.querySelectorAll('select.gwt-ListBox');
            if(s[0]) {{ s[0].value = '{tipo_val}'; s[0].dispatchEvent(new Event('change', {{bubbles:true}})); }}
        }}""")
        time.sleep(0.5)

        page.evaluate(f"""() => {{
            const s = document.querySelectorAll('select.gwt-ListBox');
            if(s[1]) {{ s[1].value = '{motivo_val}'; s[1].dispatchEvent(new Event('change', {{bubbles:true}})); }}
        }}""")
        time.sleep(0.5)

        page.evaluate(f"""() => {{
            const inputs = document.querySelectorAll('input.gwt-TextBox');
            for(const inp of inputs) {{
                const r = inp.getBoundingClientRect();
                if(r.width > 0) {{
                    inp.value = '{numero}';
                    inp.dispatchEvent(new Event('input', {{bubbles:true}}));
                    inp.dispatchEvent(new Event('change', {{bubbles:true}}));
                    inp.dispatchEvent(new KeyboardEvent('keyup', {{bubbles:true, key:'End'}}));
                    break;
                }}
            }}
        }}""")
        time.sleep(0.5)
        page.screenshot(path="/tmp/bdme_form_filled.png")
        print("   ✅ Formulario lleno.")

        # ── 7. Resolver CAPTCHA (intento 1) ───────────────────────────
        token = resolver_captcha_2captcha(URL_BDME_CONSULTA, RECAPTCHA_SITEKEY)
        if not token:
            print("   ❌ No se pudo resolver CAPTCHA.")
            page.screenshot(path="/tmp/bdme_captcha_fail.png")
            browser.close()
            return None

        print("   💉 Inyectando token CAPTCHA...")
        _inyectar_token_captcha(page, token)
        page.screenshot(path="/tmp/bdme_captcha_injected.png")

        # ── 8. Enviar consulta ────────────────────────────────────────
        print("   🚀 Enviando consulta...")
        _click_consultar(page)

        time.sleep(1)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:
            pass
        # Esperar a que el resultado REALMENTE esté listo (no screenshot prematuro)
        print("   ⏳ Esperando que el resultado termine de cargar...")
        _esperar_resultado_bdme(page, timeout_seg=45)

        # ── 9. Verificar si CAPTCHA fue rechazado → reintentar ────────
        if _hay_error_captcha(page):
            print("   ⚠️  CAPTCHA rechazado. Reintentando...")
            # Cerrar diálogo
            page.evaluate("""() => {
                const btns = Array.from(document.querySelectorAll('button'));
                const b = btns.find(b => b.innerText.trim() === 'Aceptar');
                if(b) b.click();
            }""")
            time.sleep(2)

            token2 = resolver_captcha_2captcha(URL_BDME_CONSULTA, RECAPTCHA_SITEKEY)
            if token2:
                print("   💉 Inyectando token CAPTCHA (intento 2)...")
                _inyectar_token_captcha(page, token2)

                print("   🚀 Re-enviando consulta...")
                _click_consultar(page)
                time.sleep(1)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=20000)
                except Exception:
                    pass
                print("   ⏳ Esperando que el resultado termine de cargar (retry)...")
                _esperar_resultado_bdme(page, timeout_seg=45)

        # ── 10. Capturar resultado ────────────────────────────────────
        page.evaluate("window.scrollTo(0, 300)")
        time.sleep(1)
        screenshot = page.screenshot(full_page=True, type="png")
        page.screenshot(path="/tmp/bdme_resultado.png")
        print("   📸 Screenshot del resultado capturado.")
        browser.close()
        return screenshot
    except Exception as e:
        if _watchdog_state.get("expired"):
            print("   ⏰ Intento BDME abortado por watchdog global.")
        else:
            print(f"   ❌ Error en _intentar_bdme: {e}")
        return None
    finally:
        # Marcar watchdog como 'ya no vigilar' limpiando refs
        _watchdog_state["browser"] = None
        _watchdog_state["pw"] = None
        try:
            pw.stop()
        except Exception:
            pass


def consultar_bdme(tipo_val: str, numero: str, motivo_val: str, proxy_url: str = "") -> bytes | None:
    """Intenta hasta MAX_BDME_INTENTOS veces la consulta BDME."""
    # If proxy was pre-discovered by the main process, use it directly
    if proxy_url:
        print(f"   🌐 Usando proxy pre-descubierto: {proxy_url}")
        proxy = proxy_url
    else:
        # Fallback: discover proxy in-process (only if called standalone)
        direct = _check_portal_reachable()
        if not direct:
            print("   ⚠️  Portal BDME no alcanzable directamente. Buscando proxy colombiano...")
            proxy = _encontrar_proxy_colombiano()
            if not proxy:
                print("   ❌ No se pudo encontrar un proxy colombiano funcional.")
                print("   💡 Configure COLOMBIA_PROXY=http://ip:port en variables de entorno.")
                return None
        else:
            proxy = ""  # Conexión directa funciona

    for intento in range(1, MAX_BDME_INTENTOS + 1):
        print(f"\n{'='*55}\n   BDME — Intento {intento}/{MAX_BDME_INTENTOS}\n{'='*55}")
        resultado = _intentar_bdme(tipo_val, numero, motivo_val, proxy_url=proxy)
        if resultado is not None:
            return resultado
        print(f"   ❌ Intento {intento} fallido. {'Reintentando...' if intento < MAX_BDME_INTENTOS else 'Sin más intentos.'}")
        # Si el proxy falló, invalidar cache y buscar otro
        if proxy:
            _working_proxy_cache["proxy"] = ""
            _working_proxy_cache["ts"] = 0
            proxy = _encontrar_proxy_colombiano()
        time.sleep(3)
    return None


def analizar_bdme_gemini(screenshot_bytes: bytes, numero: str) -> str:
    """Lee con visión la captura del resultado del BDME y exige veredicto."""
    b64 = base64.b64encode(screenshot_bytes).decode()
    prompt = (
        f"Captura del portal BDME (Boletín de Deudores Morosos del Estado, Contaduría General "
        f"de Colombia), documento {numero}. LIMPIO solo si la página muestra el resultado para "
        f"ese documento e indica que NO registra deudas/reportes. HALLAZGO si registra. "
        f"INDETERMINADO si se ve el formulario, un captcha, un error o una página distinta."
    )
    return vd.con_llm(modelo_gemini, [{
        "role": "user",
        "parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": "image/png", "data": b64}},
        ],
    }])


def main():
    print("\n" + "═" * 65)
    print("   🏛️  BDME – BOLETÍN DE DEUDORES MOROSOS DEL ESTADO")
    print("       Fuente: Contaduría General de la Nación (Colombia)")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    while True:
        datos = pedir_datos_consulta()
        if not datos:
            if input("\n  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        sep("═")
        print(f"\n  🔍 Consultando BDME:")
        print(f"     Tipo:   {datos['tipo_desc']}")
        print(f"     N°:     {datos['numero']}")
        print(f"     Motivo: {datos['motivo_desc']}")
        print("\n  ⏳ Abriendo portal (navegador en segundo plano, ~60 seg)...\n")

        screenshot = consultar_bdme(
            tipo_val=datos["tipo_val"],
            numero=datos["numero"],
            motivo_val=datos["motivo_val"],
        )

        sep("═")
        if not screenshot:
            print("  ❌ No se pudo completar la consulta en el BDME.")
        else:
            print("   🤖 Analizando resultado con Gemini Vision...\n")
            resultado = analizar_bdme_gemini(screenshot, datos["numero"])
            sep()
            print(f"\n  {resultado}\n")

        sep("═")
        if input("  ¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
