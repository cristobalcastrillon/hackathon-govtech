"""
BDME – Boletín de Deudores Morosos del Estado (Contaduría General de la Nación).

Portal GWT (https://eris.contaduria.gov.co/BDME/) con usuario propio y reCAPTCHA
v2. Se entra a "Consultas al Boletín", se inicia sesión, se llena el formulario
(tipo de documento, motivo y número), se resuelve el captcha con 2Captcha y la
IA lee la captura del resultado (el portal no tiene una frase oficial estable).

El portal sirve SSL sin la cadena intermedia y, según la red, puede exigir IP
colombiana: si no responde directamente se usa COLOMBIA_PROXY o se busca un
proxy colombiano gratuito (el último que funcionó se guarda 10 min en
config.cache_dir()/bdme_proxy.txt).

    consultar(datos)                  contrato de fuente (ver fuentes/base.py)
    tipo_portal(tipo_documento)       ID GWT del tipo de documento
    elegir_proxy(descartar="")        '' directo | 'http://…' proxy | None sin salida
    descubrir_proxy()                 busca un proxy colombiano que alcance el portal
    analizar_captura(png, numero)     veredicto a partir de la captura del resultado
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import logging
import socket
import time

import requests

from .. import captcha, config, navegador
from .. import veredicto as vd
from ..llm import GenerativeModel
from .base import resultado_bot, vacio

log = logging.getLogger(__name__)

URL = "https://eris.contaduria.gov.co/BDME/"
HOST = "eris.contaduria.gov.co"
FUENTE = "el BDME"
RECAPTCHA_SITEKEY = "6LcjpPwUAAAAAITxXi_1WDpOpzXfV0OztgN_Q2es"   # verificado en el JS del portal (dic. 2026)
MAX_INTENTOS = 2          # intentos completos (cada uno ~3 min en un host pequeño)
PLAZO_INTENTO = 180       # segundos máximos por intento
PAUSA_REINTENTO = 3

# Tipo de documento → ID del <select> GWT del portal
TIPOS_PORTAL = {"CC": "28979", "NIT": "28980", "TI": "28981", "CE": "28982", "PA": "28983", "PPT": "263418"}
# Motivo de la consulta: 2 = Relación contractual (3 riesgos, 4 mercado, 5 comerciales,
# 6 estadísticas, 7 trámite entidad pública, 8 trámite entidad privada, 9 servidor público)
MOTIVO_CONSULTA = "2"

# ── Proxy colombiano ──
PROXY_TTL = 600           # segundos que se reutiliza el último proxy que funcionó
PLAZO_DESCUBRIMIENTO = 20
FUENTES_PROXY = (
    "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&country=co"
    "&protocol=http&proxy_format=protocolipport&format=text&timeout=5000",
    "https://api.proxyscrape.com/v2/?request=displayproxies&country=co&protocol=http"
    "&proxy_format=protocolipport&format=text&timeout=6000",
    "https://proxylist.geonode.com/api/proxy-list?country=CO&protocols=http%2Chttps&limit=100"
    "&page=1&sort_by=lastChecked&sort_type=desc",
)

_PROMPT = (
    "Captura del portal BDME (Boletín de Deudores Morosos del Estado, Contaduría General "
    "de Colombia), documento {numero}. LIMPIO solo si la página muestra el resultado para "
    "ese documento e indica que NO registra deudas/reportes. HALLAZGO si registra. "
    "INDETERMINADO si se ve el formulario, un captcha, un error o una página distinta."
)


def tipo_portal(tipo_documento: str) -> str:
    """ID GWT del tipo de documento (cédula si no se reconoce)."""
    return TIPOS_PORTAL.get((tipo_documento or "CC").upper(), TIPOS_PORTAL["CC"])


def clave_faltante() -> str:
    """Nombre de la primera clave obligatoria que falta ('' si están todas)."""
    for nombre in ("BDME_USUARIO", "BDME_PASSWORD", "TWOCAPTCHA_API_KEY", "OPENAI_API_KEY"):
        if not config.clave(nombre):
            return nombre
    return ""


def consultar(datos: dict) -> dict:
    falta = clave_faltante()
    if falta:
        return vacio(error=f"No se pudo consultar {FUENTE}: {falta} no configurada")

    tipo = tipo_portal(datos.get("tipo_documento", "CC"))
    numero = datos["numero_documento"]
    proxy = elegir_proxy()
    if proxy is None:
        return vacio(error="Portal BDME no disponible (requiere IP colombiana). No se encontró proxy funcional.")

    motivo, evidencia = "", ""
    for intento in range(1, MAX_INTENTOS + 1):
        log.info("BDME: intento %s/%s%s", intento, MAX_INTENTOS, " (con proxy)" if proxy else "")
        try:
            r = _intento(tipo, numero, proxy)
        except Exception as e:
            log.warning("BDME: error en el intento %s: %s", intento, e)
            r = {"fallo": f"error en el portal ({e})"}
        if r.get("captura"):
            log.info("BDME: analizando la captura del resultado")
            evidencia = navegador.guardar_evidencia("bdme", numero, r["captura"])
            return resultado_bot(FUENTE, analizar_captura(r["captura"], numero), evidencia)

        motivo = r.get("fallo") or "el portal no devolvió resultado"
        evidencia = r.get("evidencia") or evidencia
        log.warning("BDME: intento %s fallido: %s", intento, motivo)
        if r.get("definitivo") or intento == MAX_INTENTOS:
            break
        if proxy:  # el proxy pudo ser la causa: se busca otro
            proxy = elegir_proxy(descartar=proxy)
            if proxy is None:
                motivo += "; no hay otro proxy colombiano disponible"
                break
        time.sleep(PAUSA_REINTENTO)
    return resultado_bot(FUENTE, vd.formatear(
        vd.INDETERMINADO, f"{motivo} (el portal puede estar en mantenimiento o requerir conexión "
                          "desde Colombia)."), evidencia)


# ─────────────────────────── Navegador ───────────────────────────

class _PlazoAgotado(RuntimeError):
    pass


def _intento(tipo: str, numero: str, proxy: str) -> dict:
    """Un intento completo. Devuelve {"captura": png} o {"fallo", "evidencia"?, "definitivo"?}."""
    limite = time.monotonic() + PLAZO_INTENTO

    def plazo():
        if time.monotonic() > limite:
            raise _PlazoAgotado(f"se agotaron los {PLAZO_INTENTO} s del intento")

    args = navegador.ARGS_CHROMIUM + (["--ignore-certificate-errors"] if proxy else [])
    with navegador.abrir_pagina("chromium", proxy=proxy or None, launch_args=args,
                                viewport={"width": 1280, "height": 900}) as page:
        def fallo(motivo: str, definitivo: bool = False) -> dict:
            try:
                cuerpo = page.evaluate("() => document.body.innerText.substring(0, 300)")
                log.warning("BDME: %s. Contenido visible: %s", motivo, " ".join(cuerpo.split())[:200])
            except Exception:
                pass
            r = {"fallo": motivo, "evidencia": navegador.captura(page, "bdme", numero)}
            if definitivo:
                r["definitivo"] = True
            return r

        try:
            log.info("BDME: abriendo el portal")
            page.goto(URL, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector('[class*="gwt-"]', timeout=50000, state="attached")
            except Exception:
                return fallo("la aplicación GWT del portal no cargó en 50 s")
            time.sleep(1)

            _abrir_consultas(page)
            time.sleep(1)
            try:
                page.wait_for_selector("input.gwt-PasswordTextBox", timeout=30000, state="visible")
            except Exception:
                return fallo("no apareció el formulario de inicio de sesión")

            plazo()
            log.info("BDME: iniciando sesión")
            page.locator("input.gwt-TextBox").first.fill(config.clave("BDME_USUARIO"))
            page.locator("input.gwt-PasswordTextBox").first.fill(config.clave("BDME_PASSWORD"))
            page.locator("button.gwt-Button:has-text('Ingresar')").click()
            if _esperar_login(page) == "credenciales-invalidas":
                return fallo("el portal rechazó el usuario o la contraseña del BDME (BDME_USUARIO/BDME_PASSWORD)",
                             definitivo=True)

            try:
                page.wait_for_selector("select.gwt-ListBox", timeout=20000, state="attached")
            except Exception:
                _cerrar_dialogos(page)
                log.info("BDME: el formulario no apareció; se vuelve al módulo de consultas")
                try:
                    page.locator("text=Consultas al Boletín").first.click()
                except Exception:
                    pass
                try:
                    page.wait_for_selector("select.gwt-ListBox", timeout=15000, state="attached")
                except Exception:
                    return fallo("no apareció el formulario de consulta tras iniciar sesión")
            time.sleep(1)

            log.info("BDME: llenando el formulario")
            _llenar_formulario(page, tipo, numero)

            plazo()
            if not _resolver_y_consultar(page):
                return fallo("no se pudo resolver el CAPTCHA del portal")
            if _hay_error_captcha(page):
                log.warning("BDME: el portal rechazó el CAPTCHA; se intenta de nuevo")
                page.evaluate("""() => {
                    const b = Array.from(document.querySelectorAll('button')).find(b => b.innerText.trim() === 'Aceptar');
                    if (b) b.click();
                }""")
                time.sleep(2)
                plazo()
                _resolver_y_consultar(page)

            page.evaluate("window.scrollTo(0, 300)")
            time.sleep(1)
            log.info("BDME: resultado capturado")
            return {"captura": page.screenshot(full_page=True, type="png")}
        except _PlazoAgotado as e:
            return fallo(str(e))


def _abrir_consultas(page) -> None:
    """Clic en 'Consultas al Boletín' (con alternativa por JS)."""
    for _ in range(4):
        try:
            loc = page.locator("text=Consultas al Boletín").first
            if loc.is_visible():
                loc.click()
                return
        except Exception:
            pass
        try:
            page.evaluate("""() => {
                const t = Array.from(document.querySelectorAll('a, td, div, span'))
                    .find(el => el.innerText && el.innerText.includes('Consultas'));
                if (t) t.click();
            }""")
            return
        except Exception:
            pass
        time.sleep(2)


def _esperar_login(page) -> str:
    """Hasta 15 s: cierra diálogos bloqueantes y espera a que el login se confirme.
    Devuelve 'ok', 'credenciales-invalidas' o '' (sin confirmar)."""
    for _ in range(15):
        time.sleep(1)
        cerrado = _cerrar_dialogos(page)
        if cerrado:
            log.info("BDME: diálogo cerrado: %s", cerrado)
            if cerrado == "credenciales-invalidas":
                return cerrado
            time.sleep(1)
        if _login_exitoso(page):
            return "ok"
    log.info("BDME: login aún no confirmado; se espera el formulario")
    return ""


def _cerrar_dialogos(page) -> str:
    """Cierra diálogos que bloquean el flujo tras el login (sesión activa en otro
    equipo, términos, credenciales inválidas, errores con 'Aceptar').
    Devuelve una etiqueta si cerró algo, o '' si no había diálogos."""
    try:
        return page.evaluate("""() => {
            const body = (document.body.innerText || '').toLowerCase();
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
        }""") or ""
    except Exception:
        return ""


def _login_exitoso(page) -> bool:
    """Login exitoso: ya no se ve la contraseña o apareció el select del formulario."""
    try:
        return bool(page.evaluate("""() => {
            const pw = document.querySelector('input.gwt-PasswordTextBox');
            const pwVisible = pw && pw.offsetParent !== null;
            return (!pwVisible) || document.querySelectorAll('select.gwt-ListBox').length > 0;
        }"""))
    except Exception:
        return False


def _llenar_formulario(page, tipo: str, numero: str) -> None:
    """Tipo de documento (select 1), motivo (select 2) y número (primer TextBox visible)."""
    js_select = """([i, v]) => {
        const s = document.querySelectorAll('select.gwt-ListBox')[i];
        if (s) { s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }
    }"""
    page.evaluate(js_select, [0, tipo])
    time.sleep(0.5)
    page.evaluate(js_select, [1, MOTIVO_CONSULTA])
    time.sleep(0.5)
    page.evaluate("""(numero) => {
        for (const inp of document.querySelectorAll('input.gwt-TextBox')) {
            if (inp.getBoundingClientRect().width > 0) {
                inp.value = numero;
                inp.dispatchEvent(new Event('input', {bubbles: true}));
                inp.dispatchEvent(new Event('change', {bubbles: true}));
                inp.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true, key: 'End'}));
                break;
            }
        }
    }""", numero)
    time.sleep(0.5)


def _resolver_y_consultar(page) -> bool:
    """Resuelve el reCAPTCHA, inyecta el token, pulsa Consultar y espera el resultado."""
    log.info("BDME: resolviendo reCAPTCHA con 2Captcha")
    try:
        token = captcha.token_recaptcha(RECAPTCHA_SITEKEY, URL)
    except captcha.CaptchaError as e:
        log.warning("BDME: reCAPTCHA no resuelto: %s", e)
        return False
    # Sin recorrer los callbacks del widget: en este portal provocaba bucles (referencias circulares)
    captcha.inyectar_token(page, token, callbacks=False)
    time.sleep(0.5)
    log.info("BDME: enviando la consulta")
    page.evaluate("""() => {
        const b = Array.from(document.querySelectorAll('button.gwt-Button')).find(b => b.innerText.trim() === 'Consultar');
        if (b) b.click();
    }""")
    time.sleep(1)
    try:
        page.wait_for_load_state("domcontentloaded", timeout=20000)
    except Exception:
        pass
    _esperar_resultado(page, 45)
    return True


def _hay_error_captcha(page) -> bool:
    try:
        return bool(page.evaluate("""() => {
            const t = document.body.innerText || '';
            return t.includes('Captcha no válido') || t.includes('captcha no válido')
                   || t.includes('presionar la caja') || t.includes('No soy un robot');
        }"""))
    except Exception:
        return False


def _estado_resultado(page) -> str:
    """'loading' | 'negativo' | 'positivo' | 'error' | 'indeterminado' según lo que muestra el portal.
    Solo sirve para saber cuándo capturar: el veredicto lo da el análisis de la captura."""
    try:
        return page.evaluate("""() => {
            const loaders = Array.from(document.querySelectorAll('*')).filter(el => {
                const t = (el.innerText || '').trim().toLowerCase();
                const style = window.getComputedStyle(el);
                const visible = style.display !== 'none' && style.visibility !== 'hidden' && el.offsetParent !== null;
                return visible && ['cargando', 'cargando...', 'procesando', 'procesando...', 'espere', 'espere...'].includes(t);
            });
            if (loaders.length > 0) return 'loading';
            const glass = document.querySelector('.gwt-PopupPanelGlass');
            if (glass && glass.offsetParent !== null) return 'loading';

            const body = (document.body.innerText || '').toLowerCase();
            const neg = ['no registra', 'no se encontraron', 'no se encontró', 'no se encontro',
                         'sin registros', 'no aparece', 'ningún registro', 'ningun registro'];
            if (neg.some(k => body.includes(k))) return 'negativo';
            // 'boletín de deudores' sale en el título del portal: solo frases fuertes
            const pos = ['registra deuda', 'aparece como deudor', 'moroso del estado'];
            if (pos.some(k => body.includes(k))) return 'positivo';
            if (body.includes('error al procesar') || body.includes('ocurrió un error')
                || body.includes('ocurrio un error') || body.includes('servicio no disponible')) return 'error';
            return 'indeterminado';
        }""") or "indeterminado"
    except Exception:
        return "indeterminado"


def _esperar_resultado(page, segundos: int = 45) -> str:
    """Espera a que el resultado cargue: sale en cuanto hay texto claro, o tras 6 s
    estables sin cargador ni texto claro, o al agotar el tiempo."""
    t0 = time.monotonic()
    indeterminado_desde = None
    estado = "loading"
    while time.monotonic() - t0 < segundos:
        estado = _estado_resultado(page)
        if estado in ("negativo", "positivo", "error"):
            log.info("BDME: resultado listo en %.1f s (%s)", time.monotonic() - t0, estado)
            return estado
        if estado == "indeterminado":
            if indeterminado_desde is None:
                indeterminado_desde = time.monotonic()
            elif time.monotonic() - indeterminado_desde >= 6:
                return estado
        else:
            indeterminado_desde = None
        time.sleep(1)
    log.info("BDME: se agotaron %s s esperando el resultado (último estado: %s)", segundos, estado)
    return estado


def analizar_captura(captura: bytes, numero: str) -> str:
    """La IA lee la captura del resultado y debe responder con veredicto."""
    return vd.con_llm(GenerativeModel(), [{"role": "user", "parts": [
        {"text": _PROMPT.format(numero=numero)},
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(captura).decode()}},
    ]}])


# ─────────────────────────── Proxy colombiano ───────────────────────────

def portal_directo(timeout: float = 8.0) -> bool:
    """El portal responde sin proxy (conexión TCP al 443)."""
    try:
        socket.create_connection((HOST, 443), timeout=timeout).close()
        return True
    except OSError:
        return False


def _ruta_cache():
    return config.cache_dir() / "bdme_proxy.txt"


def leer_cache_proxy() -> tuple[str, float]:
    """Último proxy que funcionó y cuándo ('', 0.0 si no hay o el archivo está dañado)."""
    try:
        proxy, ts = _ruta_cache().read_text().strip().split("|")
        return proxy, float(ts)
    except Exception:
        return "", 0.0


def guardar_cache_proxy(proxy: str) -> None:
    try:
        _ruta_cache().write_text(f"{proxy}|{time.time()}")
    except OSError as e:
        log.warning("BDME: no se pudo guardar el proxy en caché: %s", e)


def elegir_proxy(descartar: str = "") -> str | None:
    """Cómo llegar al portal: '' conexión directa, 'http://ip:puerto' proxy, None sin salida.
    `descartar` = proxy que acaba de fallar (no se vuelve a ofrecer desde la caché)."""
    if not descartar and portal_directo():
        log.info("BDME: portal alcanzable directamente")
        return ""
    proxy_env = config.clave("COLOMBIA_PROXY")
    if proxy_env:
        log.info("BDME: usando COLOMBIA_PROXY")
        return proxy_env
    cache, ts = leer_cache_proxy()
    if cache and cache != descartar and time.time() - ts < PROXY_TTL:
        log.info("BDME: proxy en caché: %s", cache)
        return cache
    nuevo = descubrir_proxy(descartar)
    if nuevo:
        guardar_cache_proxy(nuevo)
        return nuevo
    if cache and cache != descartar:
        log.warning("BDME: ningún proxy nuevo funciona; se reutiliza el de la caché vencida: %s", cache)
        return cache
    log.warning("BDME: ningún proxy colombiano alcanzó el portal")
    return None


def parsear_lista_proxies(texto: str) -> list[str]:
    """Lista de texto de proxyscrape ('http://ip:puerto' o 'ip:puerto' por línea)."""
    return [p.strip() for p in (texto or "").strip().splitlines() if p.strip() and ":" in p]


def parsear_geonode(datos: dict) -> list[str]:
    """Respuesta JSON de proxylist.geonode.com."""
    return [f"http://{d['ip']}:{d['port']}" for d in (datos or {}).get("data", [])
            if d.get("ip") and d.get("port")]


def normalizar_proxies(proxies: list[str]) -> list[str]:
    """Antepone http:// si falta y quita duplicados conservando el orden."""
    vistos, unicos = set(), []
    for p in proxies:
        p = p if p.startswith("http") else "http://" + p
        if p not in vistos:
            vistos.add(p)
            unicos.append(p)
    return unicos


def _descargar_lista(url: str) -> list[str]:
    try:
        r = requests.get(url, timeout=7)
        return parsear_geonode(r.json()) if "geonode" in url else parsear_lista_proxies(r.text)
    except Exception:
        return []


def _probar_proxy(proxy: str, limite: float) -> str | None:
    espera = min(8.0, max(3.0, limite - time.monotonic() - 0.5))
    try:
        r = requests.get(URL, proxies={"http": proxy, "https": proxy}, timeout=espera, verify=False)
        if r.status_code in (200, 301, 302) and len(r.text) > 500:
            return proxy
    except Exception:
        pass
    return None


def descubrir_proxy(descartar: str = "", plazo: float = PLAZO_DESCUBRIMIENTO) -> str:
    """Descarga listas de proxies colombianos gratuitos (en paralelo) y devuelve el
    primero que alcanza el portal dentro del plazo ('' si ninguno)."""
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)  # SSL del portal sin cadena

    limite = time.monotonic() + plazo
    log.info("BDME: buscando proxy colombiano (máx. %s s)", plazo)
    with cf.ThreadPoolExecutor(max_workers=len(FUENTES_PROXY)) as pool:
        proxies = [p for lista in pool.map(_descargar_lista, FUENTES_PROXY) for p in lista]
    proxies = [p for p in normalizar_proxies(proxies) if p != descartar][:50]
    if not proxies:
        log.warning("BDME: no hay proxies colombianos disponibles")
        return ""
    if limite - time.monotonic() < 3:
        log.warning("BDME: sin tiempo para probar proxies")
        return ""

    log.info("BDME: probando %s proxies en paralelo", len(proxies))
    pool = cf.ThreadPoolExecutor(max_workers=16)
    try:
        futuros = [pool.submit(_probar_proxy, p, limite) for p in proxies]
        for futuro in cf.as_completed(futuros, timeout=max(1.0, limite - time.monotonic())):
            proxy = futuro.result()
            if proxy:
                log.info("BDME: proxy funcional: %s", proxy)
                return proxy
    except cf.TimeoutError:
        log.warning("BDME: se agotó el plazo probando proxies")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return ""
