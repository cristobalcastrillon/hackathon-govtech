import uuid
import sys
import os
import re
import time
import random
import tempfile
import PyPDF2
import asyncio
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import veredicto as vd
import captcha_utils as cu

# LLM (OpenAI GPT-5-nano por defecto via llm_client)
model = GenerativeModel()

# Valores de #ddlTipoID verificados en el portal: CC=1, PEP=0, NIT=2, CE=5, PPT=10
TIPOS_PORTAL = {"CC": 1, "PEP": 0, "NIT": 2, "CE": 5, "PPT": 10}
# reCAPTCHA Enterprise v2 del iframe webcert (se lee de la página; este es el respaldo)
SITEKEY = "6LdMSLQtAAAAAAZ3AxMGOXXAuIRIREv_enlem5Do"


def tipo_portal(tipo_documento) -> int:
    """Convierte tipo de documento (int o sigla CC/NIT/CE/PEP/PPT) al valor de #ddlTipoID."""
    if isinstance(tipo_documento, int):
        return tipo_documento
    s = str(tipo_documento or "CC").strip().upper()
    if s.isdigit():
        return int(s)
    return TIPOS_PORTAL.get(s, 1)

def resolver_captcha_con_gemini(pregunta_captcha: str, numero_documento: str, nombre: str = "") -> str:
    """
    Usa Gemini 2.5 Flash para resolver la pregunta del captcha.
    Se pasa documento y nombre completo para preguntas sobre dígitos o letras del nombre.
    """
    prompt = f"""Resuelve este captcha de la Procuraduría de Colombia.

Datos de la persona consultada:
- Documento: {numero_documento}
- Nombre completo: {nombre or "(no disponible)"}

Pregunta del captcha: "{pregunta_captcha}"

Reglas:
- Si pide letras del nombre o apellido, extrae exactamente las letras pedidas del nombre completo arriba.
- Si pide dígitos del documento, usa el número arriba.
- Si NO tienes el dato específico, responde IGNORAR.
- Responde SOLO la respuesta exacta (letras en minúsculas o números), sin espacios ni explicación."""
    try:
        response = model.generate_content(prompt)
        # Limpiar la respuesta de cualquier salto de línea o espacios
        resp = (response.text or "").strip()
        return "" if resp.upper() == "IGNORAR" else resp
    except Exception as e:
        print(f"Error al resolver el captcha con Gemini: {e}")
        return ""


def _marco_formulario(page):
    """Devuelve el objeto Frame del formulario webcert dentro de la página."""
    for frame in page.frames:
        if "webcert" in (frame.url or ""):
            return frame
    raise RuntimeError("No se encontró el iframe del formulario de la Procuraduría")


def _resolver_captcha(page, iframe, numero_documento: str, nombre: str = "") -> bool:
    """Soporta tanto la pregunta de texto (#lblPregunta, fallback) como el
    reCAPTCHA Enterprise v2 + campo oculto #foo del portal (diciembre 2026)."""
    pregunta = iframe.locator("#lblPregunta")
    if pregunta.count() > 0 and pregunta.first.is_visible():
        pregunta_captcha = pregunta.first.inner_text()
        print(f"Pregunta del Captcha encontrada: '{pregunta_captcha}'")
        print("Resolviendo Captcha con IA...")
        respuesta = resolver_captcha_con_gemini(pregunta_captcha, numero_documento, nombre)
        print(f"Respuesta generada: '{respuesta}'")
        if not respuesta:
            print("No se pudo obtener la respuesta del captcha.")
            return False
        time.sleep(random.uniform(0.8, 1.5))
        iframe.locator("#txtRespuestaPregunta").type(respuesta, delay=random.randint(30, 80))
        return True

    frame = _marco_formulario(page)
    sitekey = SITEKEY
    try:
        sitekey = frame.locator("#recaptcha-container").get_attribute("data-sitekey", timeout=5000) or SITEKEY
    except Exception:
        pass
    print("Resolviendo reCAPTCHA Enterprise de Procuraduría con 2Captcha...")
    token = cu.token_recaptcha_2captcha(sitekey=sitekey, pageurl=frame.url, enterprise=True)
    if not token:
        print("No se pudo resolver reCAPTCHA Enterprise de la Procuraduría.")
        return False
    cu._inyectar_token(frame, token)
    # El callback del widget copia el token al campo oculto #foo que valida el formulario
    frame.evaluate("(t) => { const f = document.getElementById('foo'); if (f) f.value = t; }", token)
    return True

def analizar_pdf(ruta_archivo: str, numero_documento: str) -> str:
    """Extrae texto del PDF y lo envía a Gemini para saber si la persona tiene antecedentes"""
    text = ""
    try:
        with open(ruta_archivo, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    text += extracted + "\n"
    except Exception as e:
        return vd.formatear(vd.INDETERMINADO, f"Error leyendo el PDF de la Procuraduría: {e}")

    if not text.strip():
        return vd.formatear(vd.INDETERMINADO, "El PDF de la Procuraduría está vacío o no se pudo leer.")
    if not vd.documento_presente(text, numero_documento):
        return vd.formatear(vd.INDETERMINADO, "El certificado descargado no muestra el documento consultado.")

    if "NO REGISTRA SANCIONES NI INHABILIDADES VIGENTES" in vd.normalizar(text):
        return vd.formatear(vd.LIMPIO, "El certificado de la Procuraduría indica: NO REGISTRA SANCIONES "
                                       "NI INHABILIDADES VIGENTES.")

    prompt = f"""Analiza el siguiente texto extraído del certificado de la Procuraduría General de la Nación de Colombia.
El documento consultado es: {numero_documento}

Ignora las secciones de ADVERTENCIA y NOTA que son texto legal estándar.
Indica CLARAMENTE si la persona:
1. NO registra sanciones ni inhabilidades vigentes (resultado limpio)
2. SÍ registra sanciones o inhabilidades (indicar detalles)

Responde en máximo 3 líneas con el resultado concreto.

TEXTO DEL CERTIFICADO:
{text[:3000]}"""
    return vd.con_llm(model, prompt)

MAX_INTENTOS_BOT = 3


def _intentar_procuraduria(tipo_id: int, numero_documento: str, nombre: str = "") -> dict:
    """Un intento de consulta a la Procuraduría."""
    return _generar_antecedentes_raw(tipo_id, numero_documento, nombre)


def generar_antecedentes(tipo_id: int, numero_documento: str, nombre: str = "") -> dict:
    """Wrapper con retries para la Procuraduría."""
    tipo_cod = tipo_portal(tipo_id)
    for intento in range(1, MAX_INTENTOS_BOT + 1):
        print(f"\n{'='*55}\n   PROCURADURÍA — Intento {intento}/{MAX_INTENTOS_BOT}\n{'='*55}")
        try:
            resultado = _generar_antecedentes_raw(tipo_cod, numero_documento, nombre)
            if not isinstance(resultado, dict):
                resultado = {"analisis": vd.formatear(vd.INDETERMINADO, str(resultado or "Sin respuesta del portal.")),
                             "screenshot_url": ""}
            if resultado.get("definitivo"):
                return {"analisis": resultado["analisis"], "screenshot_url": resultado.get("screenshot_url", "")}
            analisis = resultado.get("analisis", "")
            # Reintentar si no hay un veredicto claro (captcha, tiempo agotado, error)
            if vd.leer(analisis) in (None, vd.INDETERMINADO):
                print(f"   ❌ Posible fallo de CAPTCHA/formulario intento {intento}. {'Reintentando...' if intento < MAX_INTENTOS_BOT else 'Sin más intentos.'}")
                time.sleep(2)
                continue
            return resultado
        except Exception as e:
            print(f"   ❌ Excepción intento {intento}: {e}")
            time.sleep(2)
    return {"analisis": vd.formatear(vd.INDETERMINADO, "No se pudo completar la consulta en la Procuraduría después de varios intentos."), "screenshot_url": ""}


def _generar_antecedentes_raw(tipo_id: int, numero_documento: str, nombre: str = ""):
    """
    Navega a la página de la procuraduría, llena los datos, resuelve el captcha y da clic en generar.
    
    El mapa de tipo de identificación normalmente es:
    1 - Cédula de ciudadanía
    2 - NIT
    3 - Cédula de Extranjería
    4 - PEP
    5 - Permiso por Protección Temporal (PPT)
    (Nota: Estos valores varían, pero por lo general se manejan 1 al 5)
    """
    url = "https://www.procuraduria.gov.co/Pages/Generacion-de-antecedentes.aspx"
    
    _analisis_resultado = ""
    _screenshot_url = ""
    _definitivo = False
    tipo_id = tipo_portal(tipo_id)
    asyncio.set_event_loop(asyncio.new_event_loop())
    p = sync_playwright().start()
    try:
        # Modo headless para ejecución en segundo plano
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            ignore_https_errors=True,
        )
        page = context.new_page()
        
        print(f"Navegando a: {url}")
        page.goto(url, timeout=60000)
        
        # El formulario en la web de la procuraduría está contenido dentro de un iframe
        iframe = page.frame_locator('iframe.embed-responsive-item')
        
        # 1. Seleccionar tipo de identificación
        time.sleep(random.uniform(1.0, 2.0))
        print(f"Seleccionando tipo de documento: {tipo_id}")
        iframe.locator('#ddlTipoID').wait_for(state="visible", timeout=45000)
        iframe.locator('#ddlTipoID').select_option(value=str(tipo_id))

        # 2. Ingresar número de identificación
        time.sleep(random.uniform(0.8, 1.5))
        print(f"Ingresando número de documento: {numero_documento}")
        iframe.locator('#txtNumID').type(numero_documento, delay=random.randint(30, 80))

        # 3. Resolver CAPTCHA (reCAPTCHA Enterprise v2 + #foo, o fallback #lblPregunta)
        time.sleep(random.uniform(0.8, 1.5))
        if not _resolver_captcha(page, iframe, numero_documento, nombre):
            _analisis_resultado = vd.formatear(
                vd.INDETERMINADO, "No se pudo resolver el CAPTCHA de la Procuraduría."
            )
            print(_analisis_resultado)
            browser.close()
            return {"analisis": _analisis_resultado, "screenshot_url": ""}

        # 6. Dar clic en el botón "Exportar/Generar"
        time.sleep(random.uniform(1.0, 2.0))
        print("Dando clic en el botón Generar...")
        
        # Realizamos el clic
        iframe.locator('#btnExportar').click(force=True)
        
        # Opcionamos capturar la página intermedia de descarga o el error
        print("Esperando a que la página procese la consulta (esto puede tomar varios segundos)...")
        # Esperamos dinámicamente hasta 30 segundos para que uno de los dos eventos ocurra:
        # A) Aparece el botón de descargar 
        # B) Aparece el mensaje de error "EL NÚMERO DE IDENTIFICACIÓN"

        try:
            # En la nueva página, el botón de descarga suele ser un input type image
            boton_descargar = page.locator('#btnDescargar, input[name="btnDescargar"]').first
            
            # Hay veces que recarga el iframe en vez de la página entera
            boton_descargar_iframe = iframe.locator('#btnDescargar, input[name="btnDescargar"]').first
            
            error_locator = iframe.locator('text="EL NÚMERO DE IDENTIFICACIÓN INGRESADO", span[style*="color:Red"]').first

            # Espera inteligente: wait_for_selector sale apenas aparece el elemento
            encontrado = None
            try:
                # Esperar a que aparezca botón de descarga O mensaje de error (máx 20s)
                page.wait_for_function("""() => {
                    const main = document.querySelector('#btnDescargar, input[name="btnDescargar"]');
                    if (main && main.offsetParent !== null) return true;
                    const imgs = document.querySelectorAll('input[src*="descargar" i]');
                    for (const img of imgs) { if (img.offsetParent !== null) return true; }
                    const iframes = document.querySelectorAll('iframe');
                    for (const ifr of iframes) {
                        try {
                            const d = ifr.contentDocument;
                            if (!d) continue;
                            const btn = d.querySelector('#btnDescargar, input[name="btnDescargar"]');
                            if (btn && btn.offsetParent !== null) return true;
                            const img2 = d.querySelectorAll('input[src*="descargar" i]');
                            for (const i of img2) { if (i.offsetParent !== null) return true; }
                            const errs = d.querySelectorAll('span[style*="color:Red"], span[style*="color:red"]');
                            for (const e of errs) { if (e.offsetParent !== null && e.textContent.includes('IDENTIFICACIÓN')) return true; }
                        } catch(e) {}
                    }
                    return false;
                }""", timeout=20000)
            except Exception:
                pass  # timeout — check what we got

            # Determine what appeared
            try:
                if boton_descargar.is_visible() or boton_descargar_iframe.is_visible() or page.locator('input[src*="descargar" i]').first.is_visible() or iframe.locator('input[src*="descargar" i]').first.is_visible():
                    encontrado = "descargar"
                elif error_locator.is_visible():
                    encontrado = "error"
            except Exception:
                pass

            if encontrado == "descargar":
                print("¡Se detectó la página intermedia de descarga! Dando clic al botón...")
                # Por si acaso le damos un segundo para que los scripts de la web terminen de arrancar
                time.sleep(1.0)
                
                # Descubrimos en cuál de los dos contextos está el botón visible
                # Recalculamos locators explícitos por si acaso
                if boton_descargar.is_visible():
                    boton_activo = boton_descargar
                elif boton_descargar_iframe.is_visible():
                    boton_activo = boton_descargar_iframe
                elif page.locator('input[src*="descargar" i]').first.is_visible():
                    boton_activo = page.locator('input[src*="descargar" i]').first
                else:
                    boton_activo = iframe.locator('input[src*="descargar" i]').first
                
                _tmp_f = tempfile.NamedTemporaryFile(prefix="procuraduria_", suffix=".pdf", delete=False)
                pdf_tmp = _tmp_f.name
                _tmp_f.close()
                try:
                    screenshots_dir = Path(__file__).parent.parent / "web" / "static" / "screenshots"
                    screenshots_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"procuraduria_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:12]}.png"  # sin cédula (BUG-22)
                    screenshot_path = str(screenshots_dir / fname)

                    with page.expect_download(timeout=60000) as download_info:
                        boton_activo.click()
                    download = download_info.value
                    download.save_as(pdf_tmp)
                    print(f"\n¡ÉXITO! PDF descargado en archivo temporal.")

                    # Convertir primera página del PDF a PNG con PyMuPDF
                    try:
                        import fitz
                        doc = fitz.open(pdf_tmp)
                        mat = fitz.Matrix(2.0, 2.0)
                        pix = doc[0].get_pixmap(matrix=mat)
                        pix.save(screenshot_path)
                        doc.close()
                        _screenshot_url = f"/static/screenshots/{fname}"
                        print("✅ Screenshot del certificado generado")
                    except Exception as e:
                        print(f"Screenshot PDF falló ({e}), usando página...")
                        try:
                            page.screenshot(path=screenshot_path, full_page=True)
                            _screenshot_url = f"/static/screenshots/{fname}"
                        except Exception:
                            _screenshot_url = ""

                    print("\nAnalizando el certificado...")
                    analisis = analizar_pdf(pdf_tmp, numero_documento)
                    _analisis_resultado = analisis
                    print("\n" + "="*60)
                    print(f"--- REPORTE DE CUMPLIMIENTO PARA {numero_documento} ---")
                    print(analisis)
                    print("="*60 + "\n")
                except Exception as click_err:
                    _analisis_resultado = vd.formatear(
                        vd.INDETERMINADO, f"Error al descargar certificado: {click_err}"
                    )
                    _screenshot_url = ""
                    print(_analisis_resultado)
                finally:
                    try:
                        Path(pdf_tmp).unlink(missing_ok=True)
                    except Exception:
                        pass
                    
            elif encontrado == "error":
                msg_err = (error_locator.inner_text() or "").strip()
                _analisis_resultado = vd.formatear(
                    vd.INDETERMINADO, f"Sin antecedentes / respuesta del portal: {msg_err}"
                )
                _definitivo = True
                print(_analisis_resultado)
                print("Nota: La respuesta es negativa. El proceso no generó certificado.")
            else:
                # Revisar validación del lado del cliente (#ValidationSummary1)
                val_texto = ""
                try:
                    val_loc = iframe.locator("#ValidationSummary1")
                    if val_loc.is_visible():
                        val_texto = (val_loc.inner_text() or "").strip()
                except Exception:
                    pass
                if val_texto:
                    if "CAPTCHA" in vd.normalizar(val_texto):
                        _analisis_resultado = vd.formatear(
                            vd.INDETERMINADO, f"El portal no aceptó el CAPTCHA: {val_texto}"
                        )
                    else:
                        _analisis_resultado = vd.formatear(
                            vd.INDETERMINADO, f"El portal rechazó el documento: {val_texto}"
                        )
                        _definitivo = True
                else:
                    _analisis_resultado = vd.formatear(
                        vd.INDETERMINADO, "Tiempo de espera agotado. No cargó el botón Descargar."
                    )
                print("\n" + _analisis_resultado)

        except Exception as err:
            _analisis_resultado = vd.formatear(vd.INDETERMINADO, f"Error en el flujo: {err}")
            print(_analisis_resultado)

        print("\nProceso finalizado. Cerrando el navegador.")
        browser.close()
        out = {"analisis": _analisis_resultado, "screenshot_url": _screenshot_url}
        if _definitivo:
            out["definitivo"] = True
        return out

    finally:
        p.stop()
if __name__ == "__main__":
    print("=== CONSULTA DE ANTECEDENTES PROCURADURÍA ===")
    print("Seleccione el Tipo de Identificación:")
    print("1 - Cédula de ciudadanía")
    print("2 - NIT")
    print("3 - Cédula de Extranjería")
    print("4 - PEP")
    print("5 - Permiso por Protección Temporal (PPT)")
    
    tipo_input = input("\nIngrese el número correspondiente al tipo de documento (Ej: 1): ").strip()
    
    # Validar entrada tipo de documento
    try:
        tipo_doc_arg = int(tipo_input)
    except ValueError:
        print("Entrada inválida. Se usará el tipo 1 (Cédula de ciudadanía) por defecto.")
        tipo_doc_arg = 1
        
    num_doc_arg = input("Ingrese el número de documento: ").strip()
    
    if not num_doc_arg:
        print("Número de documento no puede estar vacío.")
        sys.exit(1)
        
    print(f"\nIniciando automatización para el Tipo de Documento: {tipo_doc_arg} y Número: {num_doc_arg}...\n")
    generar_antecedentes(tipo_doc_arg, num_doc_arg)
