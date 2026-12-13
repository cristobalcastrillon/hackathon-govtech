import sys
import tempfile
import uuid
import time
import os
import random
import requests
import urllib.parse
from datetime import datetime
from pathlib import Path
import PyPDF2
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import veredicto as vd
import captcha_utils as cu

# Configuración de 2Captcha
TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")

# LLM (OpenAI GPT-5-nano por defecto via llm_client)
model = GenerativeModel()

MAX_INTENTOS_BOT = 3  # reintentos completos si el CAPTCHA falla

def resolver_recaptcha_2captcha(page, twocaptcha_api_key: str) -> bool:
    """
    Resuelve el reCAPTCHA v2 usando la API REST de 2Captcha directamente.
    Retorna True si el captcha se superó, False si no.
    """
    print("\nIniciando resolución de reCAPTCHA con 2Captcha...")
    try:
        # ── 1. Extraer sitekey del iframe ─────────────────────────────
        iframe_el = page.locator('iframe[src*="recaptcha"][src*="anchor"]').first
        iframe_el.wait_for(state="attached", timeout=15000)
        src = iframe_el.get_attribute('src')
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(src).query)
        sitekey = qs.get('k', [''])[0]

        if not sitekey:
            print("❌ No se pudo extraer el sitekey del iframe reCAPTCHA.")
            return False

        print(f"   Sitekey: {sitekey}")
        print("   Enviando a 2Captcha (~30 seg)...")

        # ── 2. Enviar tarea a 2Captcha ────────────────────────────────
        r = requests.post(
            "https://2captcha.com/in.php",
            data={
                "key": twocaptcha_api_key,
                "method": "userrecaptcha",
                "googlekey": sitekey,
                "pageurl": page.url,
                "json": 1,
            },
            timeout=30,
        )
        res = r.json()
        if res.get("status") != 1:
            print(f"❌ Error enviando a 2Captcha: {res.get('request')}")
            return False

        captcha_id = res["request"]
        print(f"   En cola (ID: {captcha_id})...")

        # ── 3. Esperar resolución ─────────────────────────────────────
        token = ""
        for _ in range(40):
            time.sleep(3)
            poll = requests.get(
                "https://2captcha.com/res.php",
                params={"key": twocaptcha_api_key, "action": "get",
                        "id": captcha_id, "json": 1},
                timeout=15,
            )
            p = poll.json()
            if p.get("status") == 1:
                token = p["request"]
                print(f"✅ Token recibido ({len(token)} chars)")
                break
            if p.get("request") != "CAPCHA_NOT_READY":
                print(f"❌ Error 2Captcha: {p.get('request')}")
                return False

        if not token:
            print("❌ Timeout esperando resolución del CAPTCHA.")
            return False

        # ── 4. Inyectar token (sin innerHTML, sin callback traversal) ──
        page.evaluate(f"""(() => {{
            document.querySelectorAll('textarea[name="g-recaptcha-response"]').forEach(ta => {{
                ta.value = '{token}';
            }});
            const ta = document.getElementById('g-recaptcha-response');
            if (ta) ta.value = '{token}';

            window.grecaptcha = window.grecaptcha || {{}};
            window.grecaptcha.getResponse = function() {{ return '{token}'; }};
            window.grecaptcha.execute = function() {{ return Promise.resolve('{token}'); }};
        }})()""")

        time.sleep(2)
        print("✅ Token inyectado y callback disparado.")
        return True

    except Exception as e:
        print(f"❌ Excepción en resolver_recaptcha_2captcha: {e}")
        return False

def analizar_pdf(ruta_archivo: str, numero_documento: str) -> str:
    """Extrae texto del PDF de la Contraloría y lo envía a Gemini para el reporte final"""
    text = ""
    try:
        with open(ruta_archivo, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    text += extracted + "\n"
    except Exception as e:
        return vd.formatear(vd.INDETERMINADO, f"Error leyendo el PDF de la Contraloría: {e}")

    if not text.strip():
        return vd.formatear(vd.INDETERMINADO, "El PDF de la Contraloría está vacío o no se pudo leer.")
    if not vd.documento_presente(text, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "El certificado descargado no muestra el documento consultado.")

    t = vd.normalizar(text)
    if "NO SE ENCUENTRA REPORTADO COMO RESPONSABLE FISCAL" in t:
        return vd.formatear(vd.LIMPIO, "El certificado de la Contraloría indica: NO SE ENCUENTRA "
                                       "REPORTADO COMO RESPONSABLE FISCAL.")

    prompt = f"""Analiza el siguiente texto extraído del certificado de la Contraloría General de la República de Colombia.
El documento consultado es: {numero_documento}

Ignora las secciones de ADVERTENCIA y NOTA que son texto legal estándar.
Indica CLARAMENTE si la persona:
1. NO se encuentra reportada en el Boletín de Responsables Fiscales (resultado limpio)
2. SÍ se encuentra reportada (indicar detalles: entidad, proceso, valor si aparece)

Responde en máximo 3 líneas con el resultado concreto.

TEXTO DEL CERTIFICADO:
{text[:3000]}"""
    if "SE ENCUENTRA REPORTADO COMO RESPONSABLE FISCAL" in t:
        return vd.con_veredicto_fijo(model, prompt, vd.HALLAZGO,
                                     "El certificado indica que SÍ se encuentra reportado como responsable fiscal.")
    return vd.con_llm(model, prompt)

def _intentar_contraloria(tipo_id_codigo: str, numero_documento: str) -> dict:
    """Un intento completo: navegar → llenar → CAPTCHA → descargar PDF."""
    import asyncio
    asyncio.set_event_loop(asyncio.new_event_loop())
    url = "https://cfiscal.contraloria.gov.co/certificados/certificadopersonanatural.aspx"
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = browser.new_context(
            viewport={'width': 1280, 'height': 800},
            user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            ignore_https_errors=True,
        )
        page = context.new_page()

        print(f"   Navegando a la Contraloría...")
        page.goto(url, timeout=60000)

        time.sleep(random.uniform(1.0, 2.5))
        page.locator('#ddlTipoDocumento').select_option(value=tipo_id_codigo)

        time.sleep(random.uniform(0.8, 1.5))
        page.locator('#txtNumeroDocumento').fill("")
        page.locator('#txtNumeroDocumento').type(numero_documento, delay=random.randint(50, 130))

        time.sleep(random.uniform(1.0, 1.5))
        exito_captcha = cu.resolver_recaptcha_2captcha(page)

        screenshots_dir = Path(__file__).parent.parent / "web" / "static" / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d%H%M%S')
        fname = f"contraloria_{ts}_{uuid.uuid4().hex[:12]}.png"  # sin cédula (BUG-22/SEC-01)
        screenshot_path = str(screenshots_dir / fname)
        screenshot_url = ""

        if not exito_captcha:
            try:
                page.screenshot(path=screenshot_path, full_page=True)
                screenshot_url = f"/static/screenshots/{fname}"
            except Exception:
                pass
            browser.close()
            return {"__captcha_failed": True, "screenshot_url": screenshot_url}

        time.sleep(3)

        _tmp_f = tempfile.NamedTemporaryFile(prefix="contraloria_", suffix=".pdf", delete=False)
        pdf_tmp = _tmp_f.name
        _tmp_f.close()
        _analisis = ""

        try:
            print("   📥 Descargando certificado PDF...")
            # Forzar el botón habilitado y enviar (múltiples estrategias)
            page.evaluate("""() => {
                // Habilitar TODOS los botones
                document.querySelectorAll('input[type="submit"], button').forEach(b => {
                    b.disabled = false;
                    b.removeAttribute('disabled');
                });
            }""")
            time.sleep(1)

            download = None
            # Estrategia 1: click normal con expect_download
            try:
                with page.expect_download(timeout=60000) as dl_info:
                    page.locator('#btnBuscar').click(force=True)
                download = dl_info.value
            except Exception as e1:
                print(f"   ⚠️ Click normal falló: {e1}")
                # Estrategia 2: forzar submit del form
                try:
                    with page.expect_download(timeout=60000) as dl_info:
                        cu.forzar_submit(page)
                    download = dl_info.value
                except Exception as e2:
                    print(f"   ⚠️ Form submit falló: {e2}")
                    # Estrategia 3: __doPostBack
                    try:
                        with page.expect_download(timeout=60000) as dl_info:
                            page.evaluate("__doPostBack('btnBuscar','')")
                        download = dl_info.value
                    except Exception as e3:
                        print(f"   ⚠️ PostBack falló: {e3}")

            if not download:
                raise RuntimeError("No se pudo descargar el PDF con ninguna estrategia")

            download.save_as(pdf_tmp)
            print(f"   ✅ PDF guardado.")

            # Screenshot del PDF
            try:
                import fitz
                doc = fitz.open(pdf_tmp)
                pix = doc[0].get_pixmap(matrix=fitz.Matrix(2.0, 2.0))
                pix.save(screenshot_path)
                doc.close()
                screenshot_url = f"/static/screenshots/{fname}"
            except Exception as e:
                print(f"   Screenshot PDF falló: {e}")
                try:
                    page.screenshot(path=screenshot_path, full_page=True)
                    screenshot_url = f"/static/screenshots/{fname}"
                except Exception:
                    pass

            _analisis = analizar_pdf(pdf_tmp, numero_documento)

        except Exception as err:
            _analisis = vd.formatear(vd.INDETERMINADO, f"Error al generar certificado: {err}")
            print(f"   ❌ Error descarga: {err}")
            try:
                page.screenshot(path=screenshot_path, full_page=True)
                screenshot_url = f"/static/screenshots/{fname}"
            except Exception:
                pass
        finally:
            try:
                Path(pdf_tmp).unlink(missing_ok=True)
            except Exception:
                pass

        browser.close()
        return {"analisis": _analisis, "screenshot_url": screenshot_url}
    finally:
        pw.stop()


def generar_antecedentes_contraloria(tipo_id_codigo: str, numero_documento: str):
    """Intenta hasta MAX_INTENTOS_BOT veces resolver el CAPTCHA y obtener el certificado."""
    for intento in range(1, MAX_INTENTOS_BOT + 1):
        print(f"\n{'='*55}\n   CONTRALORÍA — Intento {intento}/{MAX_INTENTOS_BOT}\n{'='*55}")
        try:
            resultado = _intentar_contraloria(tipo_id_codigo, numero_documento)
            if resultado.get("__captcha_failed"):
                print(f"   ❌ CAPTCHA fallido en intento {intento}. {'Reintentando...' if intento < MAX_INTENTOS_BOT else 'Sin más intentos.'}")
                time.sleep(2)
                continue
            return resultado
        except Exception as e:
            print(f"   ❌ Excepción intento {intento}: {e}")
            time.sleep(2)
    return {"analisis": vd.formatear(vd.INDETERMINADO, "No se pudo resolver el CAPTCHA del portal de la Contraloría después de varios intentos."), "screenshot_url": ""}

if __name__ == "__main__":
    print("=== CONSULTA DE ANTECEDENTES CONTRALORÍA ===")
    print("Seleccione el Tipo de Identificación:")
    print("CC - Cédula de ciudadanía")
    print("CE - Cédula de Extranjería")
    print("TI - Tarjeta de identidad")
    print("PA - Pasaporte")
    print("PEP - Permiso Especial de Permanencia")
    print("PPT - Permiso por Protección Temporal")
    print("NIT - (Intente con CC si es Nit o revise las opciones de la web)")
    
    tipo_input = input("\nIngrese las LETRAS correspondientes al tipo de documento (Ej: CC): ").strip().upper()
    
    if not tipo_input:
        tipo_input = "CC"
        print("Entrada vacía. Se usará 'CC' por defecto.")
        
    num_doc_arg = input("Ingrese el número de documento: ").strip()
    
    if not num_doc_arg:
        print("Número de documento no puede estar vacío.")
        sys.exit(1)
        
    print(f"\nIniciando automatización Contraloría para: {tipo_input} {num_doc_arg}...\n")
    generar_antecedentes_contraloria(tipo_input, num_doc_arg)
