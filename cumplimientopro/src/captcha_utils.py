"""
Utilidades compartidas de resolución de CAPTCHA para los bots nacionales.
"""
import os
import time
import requests


TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")
TWOCAPTCHA_IN_URL = "https://2captcha.com/in.php"
TWOCAPTCHA_RES_URL = "https://2captcha.com/res.php"
MAX_RETRIES_2CAPTCHA = 3   # intentos de envío a 2Captcha
POLL_INTERVAL = 5          # segundos entre polls
POLL_MAX = 36              # 36 × 5s = 3 min máximo


def token_recaptcha_2captcha(
    sitekey: str,
    pageurl: str,
    enterprise: bool = False,
    api_key: str = None,
) -> str:
    """Solicita un token de reCAPTCHA v2 / Enterprise a 2Captcha sobre HTTPS."""
    api_key = api_key or os.environ.get("TWOCAPTCHA_API_KEY", "") or TWOCAPTCHA_API_KEY
    if not api_key:
        print("   ❌ TWOCAPTCHA_API_KEY no configurada.")
        return ""
    if not sitekey:
        print("   ❌ Sitekey vacío.")
        return ""

    payload = {
        "key": api_key,
        "method": "userrecaptcha",
        "googlekey": sitekey,
        "pageurl": pageurl,
        "version": "v2",
        "json": 1,
    }
    if enterprise:
        payload["enterprise"] = 1

    for intento in range(1, MAX_RETRIES_2CAPTCHA + 1):
        try:
            r = requests.post(TWOCAPTCHA_IN_URL, data=payload, timeout=30)
            res = r.json()
            if res.get("status") != 1:
                print(f"   ⚠️  2Captcha error (intento {intento}): {res.get('request')}")
                if res.get("request") in (
                    "ERROR_WRONG_USER_KEY",
                    "ERROR_KEY_DOES_NOT_EXIST",
                    "ERROR_ZERO_BALANCE",
                ):
                    return ""
                time.sleep(2)
                continue

            captcha_id = res["request"]
            print(f"   ⏳ En cola (ID: {captcha_id})...")

            for _ in range(POLL_MAX):
                time.sleep(POLL_INTERVAL)
                poll = requests.get(
                    TWOCAPTCHA_RES_URL,
                    params={"key": api_key, "action": "get", "id": captcha_id, "json": 1},
                    timeout=15,
                )
                p = poll.json()
                if p.get("status") == 1:
                    token = p["request"]
                    print(f"   ✅ Token recibido ({len(token)} chars)")
                    return token
                if p.get("request") != "CAPCHA_NOT_READY":
                    print(f"   ❌ Error poll: {p.get('request')}")
                    break

        except Exception as e:
            print(f"   ❌ Excepción 2Captcha intento {intento}: {e}")
            time.sleep(5)

    print("   ❌ No se obtuvo token de 2Captcha.")
    return ""


def resolver_recaptcha_2captcha(
    page,
    sitekey: str = None,
    api_key: str = None,
    enterprise: bool = False,
) -> bool:
    """
    Resuelve reCAPTCHA v2 / Enterprise usando 2Captcha REST sobre HTTPS.
    1. Extrae sitekey del iframe si no se pasa explícitamente.
    2. Solicita token a 2Captcha (reintentos incluidos).
    3. Inyecta el token correctamente:
       - Rellena todos los <textarea name="g-recaptcha-response">
       - Dispara el callback del widget vía ___grecaptcha_cfg
       - Fuerza habilitación de botones submit
    Retorna True si el token fue inyectado, False si falló.
    """
    import urllib.parse

    print("   🔐 Resolviendo reCAPTCHA con 2Captcha...")

    # ── 1. Extraer sitekey ────────────────────────────────────────
    if not sitekey:
        try:
            iframe_el = page.locator(
                'iframe[src*="recaptcha"][src*="anchor"], '
                'iframe[src*="api2/anchor"], '
                'iframe[src*="recaptcha/api2"], '
                'iframe[src*="recaptcha/enterprise"]'
            ).first
            iframe_el.wait_for(state="attached", timeout=15000)
            src = iframe_el.get_attribute("src") or ""
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(src).query)
            sitekey = qs.get("k", [""])[0]
        except Exception as e:
            print(f"   ❌ No se encontró iframe reCAPTCHA: {e}")
            return False

    if not sitekey:
        print("   ❌ Sitekey vacío.")
        return False

    print(f"   Sitekey: {sitekey[:20]}...")

    # ── 2. Enviar a 2Captcha sobre HTTPS (con reintentos) ─────────
    token = token_recaptcha_2captcha(
        sitekey=sitekey,
        pageurl=page.url,
        enterprise=enterprise,
        api_key=api_key,
    )
    if not token:
        return False

    # ── 3. Inyectar token en la página ────────────────────────────
    _inyectar_token(page, token)
    return True


def _inyectar_token(page, token: str):
    """
    Inyecta el token reCAPTCHA en la página de forma completa:
    - Rellena textareas ocultos
    - Dispara el callback real del widget (___grecaptcha_cfg)
    - Fuerza habilitación de botones submit
    """
    js = """(token) => {
        // 1. Rellenar todos los textareas g-recaptcha-response
        document.querySelectorAll('textarea[name="g-recaptcha-response"], #g-recaptcha-response').forEach(ta => {
            ta.value = token;
            ta.innerHTML = token;
        });

        // 2. Disparar callback real del widget via ___grecaptcha_cfg
        try {
            const clients = (typeof ___grecaptcha_cfg !== 'undefined') && ___grecaptcha_cfg.clients;
            if (clients) {
                for (const k of Object.keys(clients)) {
                    const w = clients[k];
                    for (const wk of Object.keys(w)) {
                        const widget = w[wk];
                        if (widget && typeof widget.callback === 'function') {
                            try { widget.callback(token); } catch(e) {}
                        }
                        if (widget && typeof widget === 'object') {
                            for (const wk2 of Object.keys(widget)) {
                                const sub = widget[wk2];
                                if (sub && typeof sub.callback === 'function') {
                                    try { sub.callback(token); } catch(e) {}
                                }
                            }
                        }
                    }
                }
            }
        } catch(e) {}

        // 3. Override global grecaptcha
        window.grecaptcha = window.grecaptcha || {};
        window.grecaptcha.getResponse  = () => token;
        window.grecaptcha.execute      = () => Promise.resolve(token);
        window.grecaptcha.enterprise   = window.grecaptcha.enterprise || {};
        window.grecaptcha.enterprise.getResponse = () => token;
        window.grecaptcha.enterprise.execute     = () => Promise.resolve(token);

        // 4. Forzar habilitación de todos los botones submit
        document.querySelectorAll(
            'button[type="submit"][disabled], input[type="submit"][disabled], button[disabled]'
        ).forEach(b => {
            b.disabled = false;
            b.removeAttribute('disabled');
        });
    }"""
    try:
        page.evaluate(js, token)
        print("   ✅ Token inyectado y callback disparado.")
    except Exception as e:
        print(f"   ⚠️  Error al inyectar token: {e}")


def forzar_submit(page, form_selector: str = "form"):
    """Fuerza el envío del formulario vía JS, ignorando el estado disabled del botón."""
    try:
        page.evaluate("(sel) => { const f = document.querySelector(sel); if (f) f.submit(); }", form_selector)
        print("   📤 Formulario enviado vía JS.")
    except Exception as e:
        print(f"   ⚠️  forzar_submit: {e}")
