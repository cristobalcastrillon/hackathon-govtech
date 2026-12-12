"""
Resolución de CAPTCHA con 2Captcha (API REST in.php / res.php).

Una sola implementación para todos los bots (antes cada bot tenía su copia):
    solicitar(params)                -> token/texto (lanza CaptchaError si falla)
    resolver_recaptcha(page, ...)    -> True/False, inyecta el token en la página
    resolver_imagen(bytes)           -> texto del captcha de imagen
    inyectar_token(page, token)      -> rellena g-recaptcha-response y dispara callbacks
    forzar_submit(page, selector)
"""
from __future__ import annotations

import base64
import logging
import time
import urllib.parse

import requests

from . import config

log = logging.getLogger(__name__)

URL_IN = "https://2captcha.com/in.php"
URL_RES = "https://2captcha.com/res.php"
INTENTOS = 3
POLL_INTERVALO = 5
POLL_MAX = 36  # 36 × 5 s = 3 min


class CaptchaError(RuntimeError):
    """No se pudo resolver el captcha."""


def disponible() -> bool:
    return bool(config.clave("TWOCAPTCHA_API_KEY"))


def solicitar(params: dict, intentos: int = INTENTOS, poll_max: int = POLL_MAX) -> str:
    """Envía un captcha a 2Captcha y espera la respuesta. params: method, googlekey…"""
    key = config.clave("TWOCAPTCHA_API_KEY")
    if not key:
        raise CaptchaError("TWOCAPTCHA_API_KEY no está configurada")
    ultimo = ""
    for intento in range(1, intentos + 1):
        try:
            r = requests.post(URL_IN, data={"key": key, "json": 1, **params}, timeout=30)
            res = r.json()
            if res.get("status") != 1:
                ultimo = str(res.get("request"))
                log.warning("2Captcha rechazó el envío (intento %s): %s", intento, ultimo)
                if ultimo in ("ERROR_WRONG_USER_KEY", "ERROR_KEY_DOES_NOT_EXIST", "ERROR_ZERO_BALANCE"):
                    break
                time.sleep(2)
                continue
            cid = res["request"]
            for _ in range(poll_max):
                time.sleep(POLL_INTERVALO)
                p = requests.get(URL_RES, params={"key": key, "action": "get", "id": cid, "json": 1},
                                 timeout=15).json()
                if p.get("status") == 1:
                    return p["request"]
                if p.get("request") != "CAPCHA_NOT_READY":
                    ultimo = str(p.get("request"))
                    log.warning("2Captcha no resolvió (intento %s): %s", intento, ultimo)
                    break
            else:
                ultimo = "tiempo agotado esperando a 2Captcha"
        except Exception as e:  # red, JSON inválido…
            ultimo = str(e)
            log.warning("Error con 2Captcha (intento %s): %s", intento, e)
            time.sleep(3)
    raise CaptchaError(f"2Captcha no resolvió el captcha: {ultimo}")


def saldo() -> float:
    """Saldo de la cuenta de 2Captcha (USD)."""
    key = config.clave("TWOCAPTCHA_API_KEY")
    if not key:
        raise CaptchaError("TWOCAPTCHA_API_KEY no está configurada")
    r = requests.get(URL_RES, params={"key": key, "action": "getbalance", "json": 1}, timeout=15).json()
    if r.get("status") != 1:
        raise CaptchaError(f"2Captcha: {r.get('request')}")
    return float(r["request"])


def sitekey_de_pagina(page, timeout_ms: int = 15000) -> str:
    """Extrae el sitekey del iframe de reCAPTCHA (parámetro k=)."""
    iframe = page.locator('iframe[src*="recaptcha"][src*="anchor"], iframe[src*="api2/anchor"], '
                          'iframe[src*="recaptcha/api2"], iframe[src*="recaptcha/enterprise"]').first
    iframe.wait_for(state="attached", timeout=timeout_ms)
    src = iframe.get_attribute("src") or ""
    return urllib.parse.parse_qs(urllib.parse.urlparse(src).query).get("k", [""])[0]


def token_recaptcha(sitekey: str, url: str, enterprise: bool = False, invisible: bool = False) -> str:
    params = {"method": "userrecaptcha", "googlekey": sitekey, "pageurl": url, "version": "v2"}
    if enterprise:
        params["enterprise"] = 1
    if invisible:
        params["invisible"] = 1
    return solicitar(params)


def resolver_recaptcha(page, sitekey: str | None = None, enterprise: bool = False,
                       invisible: bool = False, callbacks: bool = True) -> bool:
    """Resuelve el reCAPTCHA v2 de la página y lo inyecta. True si se inyectó."""
    try:
        sitekey = sitekey or sitekey_de_pagina(page)
        if not sitekey:
            log.warning("No se encontró el sitekey de reCAPTCHA")
            return False
        token = token_recaptcha(sitekey, page.url, enterprise=enterprise, invisible=invisible)
    except Exception as e:
        log.warning("reCAPTCHA no resuelto: %s", e)
        return False
    inyectar_token(page, token, callbacks=callbacks)
    return True


def resolver_imagen(imagen: bytes, **extra) -> str:
    """Texto de un captcha de imagen (method=base64)."""
    return solicitar({"method": "base64", "body": base64.b64encode(imagen).decode(), **extra},
                     poll_max=24)


def inyectar_token(page, token: str, callbacks: bool = True) -> None:
    """Rellena g-recaptcha-response, sobrescribe grecaptcha.getResponse/execute,
    dispara los callbacks del widget (si callbacks=True) y habilita los botones."""
    js = """([token, callbacks]) => {
        document.querySelectorAll('textarea[name="g-recaptcha-response"], #g-recaptcha-response')
            .forEach(ta => { ta.value = token; });
        window.grecaptcha = window.grecaptcha || {};
        window.grecaptcha.getResponse = () => token;
        window.grecaptcha.execute = () => Promise.resolve(token);
        window.grecaptcha.enterprise = window.grecaptcha.enterprise || {};
        window.grecaptcha.enterprise.getResponse = () => token;
        window.grecaptcha.enterprise.execute = () => Promise.resolve(token);
        if (callbacks) {
            try {
                const clients = (typeof ___grecaptcha_cfg !== 'undefined') && ___grecaptcha_cfg.clients;
                for (const c of Object.values(clients || {})) {
                    for (const w of Object.values(c || {})) {
                        if (w && typeof w.callback === 'function') { try { w.callback(token); } catch (e) {} }
                        if (w && typeof w === 'object') {
                            for (const s of Object.values(w)) {
                                if (s && typeof s.callback === 'function') { try { s.callback(token); } catch (e) {} }
                            }
                        }
                    }
                }
            } catch (e) {}
        }
        document.querySelectorAll('button[type="submit"][disabled], input[type="submit"][disabled], button[disabled]')
            .forEach(b => { b.disabled = false; b.removeAttribute('disabled'); });
    }"""
    try:
        page.evaluate(js, [token, callbacks])
    except Exception as e:
        log.warning("No se pudo inyectar el token: %s", e)


def forzar_submit(page, selector: str = "form") -> None:
    try:
        page.evaluate("(sel) => { const f = document.querySelector(sel); if (f) f.submit(); }", selector)
    except Exception as e:
        log.warning("forzar_submit: %s", e)
