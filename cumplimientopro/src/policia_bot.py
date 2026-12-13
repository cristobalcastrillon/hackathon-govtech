import sys
import uuid
import os
import time
import random
from datetime import datetime
from pathlib import Path
import asyncio
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import re
import veredicto as vd
import captcha_utils as cu

# Configuración de 2Captcha
TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")

# LLM (OpenAI GPT-5-nano por defecto via llm_client)
model = GenerativeModel()

MAX_INTENTOS_BOT = 3

def resolver_recaptcha_2captcha(page, twocaptcha_api_key: str) -> bool:
    """
    Resuelve el reCAPTCHA usando la API de 2Captcha invisiblemente.
    Retorna True si el captcha se superó, False si no.
    """
    print("\nIniciando resolución invisible con 2Captcha...")
    try:
        from twocaptcha import TwoCaptcha
        solver = TwoCaptcha(twocaptcha_api_key)
        
        # Extraer el sitekey del iframe
        iframe_el = page.locator('iframe[src*="api2/anchor"]')
        iframe_el.wait_for(state="attached", timeout=15000)
        src = iframe_el.get_attribute('src')
        import urllib.parse
        parsed = urllib.parse.urlparse(src)
        qs = urllib.parse.parse_qs(parsed.query)
        sitekey = qs.get('k', [''])[0]
        
        if not sitekey:
            print("No se pudo extraer el sitekey del iframe.")
            return False
            
        print(f"Sitekey extraído: {sitekey}")
        print("Enviando reto a 2Captcha. Esto puede demorar entre 15 y 45 segundos asíncronos...")
        
        # Petición a la API (bloqueante sincronamente, pero no levanta sospechas en el navegador)
        result = solver.recaptcha(sitekey=sitekey, url=page.url, enterprise=1)
        token = result['code']
        print("¡Token recibido de 2Captcha resolviendo el reto analíticamente!")
        
        # Inyectar token — solo textarea.value + override de grecaptcha
        # NO usar innerHTML (muestra el token como texto visible)
        # NO hacer callback traversal (refs circulares causan loops infinitos)
        page.evaluate(f"""(() => {{
            // Rellenar textareas ocultos
            document.querySelectorAll('textarea[name="g-recaptcha-response"]').forEach(ta => {{
                ta.value = '{token}';
            }});
            const rec = document.getElementById('g-recaptcha-response');
            if (rec) rec.value = '{token}';

            // Sobrescribir grecaptcha para que el JS del portal lo acepte
            window.grecaptcha = window.grecaptcha || {{}};
            window.grecaptcha.getResponse = function() {{ return '{token}'; }};
            window.grecaptcha.execute = function() {{ return Promise.resolve('{token}'); }};
            window.grecaptcha.enterprise = window.grecaptcha.enterprise || {{}};
            window.grecaptcha.enterprise.getResponse = function() {{ return '{token}'; }};
            window.grecaptcha.enterprise.execute = function() {{ return Promise.resolve('{token}'); }};
        }})()"""
        )
        return True
    except Exception as e:
        print(f"Error resolviendo con 2Captcha: {e}")
        return False

def analizar_resultado_texto(texto: str, numero_documento: str) -> str:
    """Analiza el texto visible de la página de resultados de la Policía Nacional."""
    if not texto.strip():
        return vd.formatear(vd.INDETERMINADO, "No se pudo extraer texto de la página de la Policía.")
    if not vd.documento_presente(texto, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "La página de resultado no muestra el documento consultado.")

    # La frase de "limpio" también aparece CITADA en un párrafo legal de todas las
    # páginas de resultado: se busca solo fuera de comillas.
    t = vd.normalizar(vd.sin_citas(texto))
    if "NO TIENE ASUNTOS PENDIENTES CON LAS AUTORIDADES JUDICIALES" in t:
        return vd.formatear(vd.LIMPIO, "La Policía Nacional informa: NO TIENE ASUNTOS PENDIENTES CON "
                                       "LAS AUTORIDADES JUDICIALES.")

    prompt = f"""Analiza el siguiente texto del portal de antecedentes de la POLICÍA NACIONAL de Colombia.
El documento consultado es: {numero_documento}

Indica CLARAMENTE si la persona tiene o no asuntos pendientes con las autoridades judiciales.
Si tiene, detalla brevemente qué tipo de asunto pendiente.
Responde en máximo 3 líneas con el resultado concreto.

TEXTO DE LA PÁGINA:
{texto[:3000]}"""
    if re.search(r"(?<!NO )TIENE ASUNTOS PENDIENTES", t):
        return vd.con_veredicto_fijo(model, prompt, vd.HALLAZGO,
                                     "La Policía Nacional informa que TIENE ASUNTOS PENDIENTES con las autoridades judiciales.")
    return vd.con_llm(model, prompt)

def _intentar_policia(tipo_id_codigo: str, numero_documento: str) -> dict:
    """Un intento completo al portal de la Policía Nacional."""
    url = "https://antecedentes.policia.gov.co:7005/WebJudicial/antecedentes.xhtml"
    tipo_id_codigo = tipo_id_codigo.lower()
    if tipo_id_codigo == 'ce':
        tipo_id_codigo = 'cx'

    asyncio.set_event_loop(asyncio.new_event_loop())
    p = sync_playwright().start()
    try:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(
            viewport={'width': 1280, 'height': 800},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            ignore_https_errors=True,
        )
        page = context.new_page()

        print(f"   Navegando a la Policía Nacional...")
        page.goto(url, timeout=60000)

        # Aceptar Términos de Uso
        time.sleep(random.uniform(1.0, 2.0))
        try:
            page.locator("label[for='aceptaOption:0']").click()
            time.sleep(random.uniform(0.5, 1.0))
            page.locator("#continuarBtn").click()
        except Exception:
            pass

        # Seleccionar tipo doc
        time.sleep(random.uniform(1.0, 2.0))
        try:
            page.locator('#cedulaTipo').select_option(value=tipo_id_codigo)
        except Exception:
            time.sleep(5)
            page.locator('#cedulaTipo').select_option(value=tipo_id_codigo)

        # Ingresar número
        time.sleep(random.uniform(0.5, 1.0))
        page.locator('#cedulaInput').fill("")
        page.locator('#cedulaInput').type(numero_documento, delay=random.randint(50, 130))

        # Resolver CAPTCHA
        time.sleep(random.uniform(1.0, 1.5))
        exito_captcha = cu.resolver_recaptcha_2captcha(page, enterprise=True)

        screenshots_dir = Path(__file__).parent.parent / "web" / "static" / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d%H%M%S')
        fname = f"policia_{ts}_{uuid.uuid4().hex[:12]}.png"  # sin cédula (BUG-22/SEC-01)
        screenshot_url = ""

        if not exito_captcha:
            try:
                page.screenshot(path=str(screenshots_dir / fname), full_page=True)
                screenshot_url = f"/static/screenshots/{fname}"
            except Exception:
                pass
            browser.close()
            return {"__captcha_failed": True, "screenshot_url": screenshot_url}

        # Dar clic en Consultar — primero forzar habilitación del botón
        time.sleep(1.5)
        page.evaluate("""() => {
            document.querySelectorAll('button[type="submit"][disabled], button[disabled]').forEach(b => {
                b.disabled = false; b.removeAttribute('disabled');
            });
        }""")
        time.sleep(0.5)

        try:
            page.locator("form#formAntecedentes button[type='submit']").click(force=True)
        except Exception:
            try:
                page.locator('button[id*="j_idt"]').last.click(force=True)
            except Exception:
                cu.forzar_submit(page, "form#formAntecedentes")

        # Esperar respuesta AJAX
        print("   ⏳ Esperando resultado del portal...")
        time.sleep(10)

        # Leer resultado
        _analisis = ""
        error_loc = page.locator('.ui-messages-error')
        resultado_form = page.locator("form#formAntecedentes")
        if error_loc.count() > 0:
            try:
                txt = error_loc.inner_text()
                if txt.strip():
                    _analisis = f"Error de validación: {txt}"
            except Exception:
                pass

        if not _analisis:
            try:
                resultado_texto = resultado_form.inner_text() if resultado_form.count() > 0 else page.inner_text('body')
                if "El uso de esta página obliga" in resultado_texto or "Acepto" in resultado_texto:
                    # Redirigió a inicio → CAPTCHA rechazado por el portal
                    browser.close()
                    return {"__captcha_failed": True, "screenshot_url": ""}
                _analisis = analizar_resultado_texto(resultado_texto, numero_documento)
            except Exception as e:
                _analisis = f"Error extrayendo resultado: {e}"

        try:
            page.screenshot(path=str(screenshots_dir / fname), full_page=True)
            screenshot_url = f"/static/screenshots/{fname}"
        except Exception:
            pass

        browser.close()
        return {"analisis": _analisis, "screenshot_url": screenshot_url}
    finally:
        p.stop()


def consultar_policia(tipo_id_codigo: str, numero_documento: str) -> dict:
    """Intenta hasta MAX_INTENTOS_BOT veces consultar la Policía Nacional."""
    for intento in range(1, MAX_INTENTOS_BOT + 1):
        print(f"\n{'='*55}\n   POLICÍA NACIONAL — Intento {intento}/{MAX_INTENTOS_BOT}\n{'='*55}")
        try:
            resultado = _intentar_policia(tipo_id_codigo, numero_documento)
            if resultado.get("__captcha_failed"):
                print(f"   ❌ CAPTCHA fallido en intento {intento}. {'Reintentando...' if intento < MAX_INTENTOS_BOT else 'Sin más intentos.'}")
                time.sleep(2)
                continue
            return resultado
        except Exception as e:
            print(f"   ❌ Excepción intento {intento}: {e}")
            time.sleep(2)
    return {"analisis": vd.formatear(vd.INDETERMINADO, "No se pudo resolver el CAPTCHA del portal de la Policía Nacional después de varios intentos."), "screenshot_url": ""}
if __name__ == "__main__":
    print("=== CONSULTA DE ANTECEDENTES POLICÍA NACIONAL ===")
    print("Seleccione el Tipo de Identificación:")
    print("CC - Cédula de ciudadanía")
    print("CE - Cédula de Extranjería")
    print("PA - Pasaporte")
    print("DP - Documento País Origen")
    
    tipo_input = input("\nIngrese las LETRAS correspondientes al tipo de documento (Ej: CC): ").strip().lower()
    
    # Validar y normalizar
    if tipo_input == 'ce':
        tipo_input = 'cx' # La policia lo llama 'cx'
    
    if tipo_input not in ['cc', 'cx', 'pa', 'dp']:
        print("Tipo inválido. Se usará 'cc' (Cédula) por defecto.")
        tipo_input = 'cc'
        
    num_doc_arg = input("Ingrese el número de documento: ").strip()
    
    if not num_doc_arg:
        print("Número de documento no puede estar vacío.")
        sys.exit(1)
        
    print(f"\nIniciando automatización Policía para: {tipo_input.upper()} {num_doc_arg}...\n")
    consultar_policia(tipo_input, num_doc_arg)
