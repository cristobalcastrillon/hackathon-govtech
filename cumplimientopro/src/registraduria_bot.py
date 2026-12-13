import os
import sys
import re
import time
import uuid
import tempfile
import base64
import random
import socket
import asyncio
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import veredicto as vd

# LLM (OpenAI GPT-5-nano por defecto via llm_client)
model = GenerativeModel()

URL_DATOS     = "https://certvigenciacedula.registraduria.gov.co/Datos.aspx"
URL_RESPUESTA = "https://certvigenciacedula.registraduria.gov.co/Respuesta.aspx"

TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")

# ── Proxy colombiano (opcional) ──────────────────────────────
COLOMBIA_PROXY = os.environ.get("COLOMBIA_PROXY", "")


def _check_portal_reachable(host: str, port: int = 443, timeout: float = 8.0) -> bool:
    """Verifica rápidamente si un portal es alcanzable."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return True
    except (socket.timeout, socket.error, OSError):
        return False


def resolver_captcha_imagen_2captcha(captcha_bytes: bytes) -> str:
    """
    Envía la imagen CAPTCHA a 2Captcha para resolución precisa.
    Mucho más confiable que Gemini para CAPTCHAs de imagen distorsionados.
    """
    import requests as req
    b64 = base64.b64encode(captcha_bytes).decode()

    print("   Enviando CAPTCHA a 2Captcha...")
    try:
        # Enviar imagen sobre HTTPS
        r = req.post("https://2captcha.com/in.php", data={
            "key": TWOCAPTCHA_API_KEY,
            "method": "base64",
            "body": b64,
            "json": 1,
            "case": 1,  # case-sensitive
        }, timeout=30)
        res = r.json()
        if res.get("status") != 1:
            print(f"   ❌ 2Captcha error: {res.get('request')}")
            return ""

        captcha_id = res["request"]
        print(f"   ⏳ En cola (ID: {captcha_id})...")

        # Esperar resolución (máx ~60s para imagen simple)
        for _ in range(20):
            time.sleep(3)
            poll = req.get("https://2captcha.com/res.php", params={
                "key": TWOCAPTCHA_API_KEY, "action": "get",
                "id": captcha_id, "json": 1
            }, timeout=15)
            p = poll.json()
            if p.get("status") == 1:
                codigo = p["request"].strip()
                print(f"   ✅ 2Captcha resolvió: '{codigo}'")
                return codigo
            if p.get("request") != "CAPCHA_NOT_READY":
                print(f"   ❌ Error: {p.get('request')}")
                return ""

        print("   ❌ Timeout esperando 2Captcha")
        return ""
    except Exception as e:
        print(f"   ❌ Excepción 2Captcha: {e}")
        return ""


def resolver_captcha_imagen_gemini(captcha_bytes: bytes) -> str:
    """Fallback: usa Gemini Vision para leer CAPTCHAs de imagen."""
    b64 = base64.b64encode(captcha_bytes).decode()
    prompt = (
        "This small image contains ONLY a CAPTCHA code — a short sequence of "
        "distorted alphanumeric characters (typically 4-7 characters). "
        "Read the characters carefully. The code is case-sensitive. "
        "Output ONLY the characters, no explanation, no quotes, nothing else."
    )
    try:
        model_flash = GenerativeModel()  # OpenAI GPT-5-nano via llm_client
        resp = model_flash.generate_content([
            {"role": "user", "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/png", "data": b64}},
            ]}
        ])
        codigo = re.sub(r"[^A-Za-z0-9]", "", resp.text.strip())
        return codigo if 3 <= len(codigo) <= 8 else ""
    except Exception as e:
        print(f"Error Gemini CAPTCHA: {e}")
        return ""


_PROMPT_REGISTRADURIA = (
    "Certificado de vigencia de cédula de la Registraduría Nacional de Colombia, documento {doc}. "
    "Extrae: nombre, número, fecha de expedición y ESTADO. "
    "Veredicto: LIMPIO solo si el estado es exactamente VIGENTE y el número coincide; "
    "HALLAZGO si el estado es otro (cancelada por muerte, por pérdida de nacionalidad, "
    "anulada, suspendida, en trámite, etc.); INDETERMINADO si no es un certificado o no se lee."
)


def _veredicto_por_texto(texto: str, numero_documento: str) -> str:
    """Decide con el texto del PDF (sin LLM) leyendo el campo 'Estado:'.
    El valor puede venir en la misma línea o en la siguiente (columnas del PDF)."""
    if not texto.strip() or not vd.documento_presente(texto, numero_documento):
        return ""
    lineas = [vd.normalizar(l) for l in texto.splitlines()]
    lineas = [l for l in lineas if l]
    for i, linea in enumerate(lineas):
        m = re.match(r"ESTADO\s*:\s*(.*)$", linea)
        if not m:
            continue
        estado = m.group(1).strip() or (lineas[i + 1] if i + 1 < len(lineas) else "")
        if not estado:
            return ""
        if estado == "VIGENTE":
            return vd.formatear(vd.LIMPIO, "La Registraduría certifica que la cédula está VIGENTE.")
        return vd.formatear(vd.HALLAZGO, f"La Registraduría reporta la cédula con estado: {estado}.")
    return ""


def analizar_certificado_pdf(ruta_archivo: str, numero_documento: str) -> str:
    """Lee el estado del certificado. Primero con el texto del PDF (determinista);
    si no se puede, envía el PDF al LLM y exige veredicto."""
    try:
        import fitz
        with fitz.open(ruta_archivo) as doc:
            texto = "\n".join(p.get_text() for p in doc)
        decidido = _veredicto_por_texto(texto, numero_documento)
        if decidido:
            return decidido
    except Exception as e:
        print(f"[Registraduría] No se pudo leer el texto del PDF: {e}")
    try:
        with open(ruta_archivo, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
    except Exception as e:
        print(f"Error leyendo PDF: {e}")
        return "VACIO"
    return vd.con_llm(model, [{
        "role": "user",
        "parts": [
            {"text": _PROMPT_REGISTRADURIA.format(doc=numero_documento)},
            {"inline_data": {"mime_type": "application/pdf", "data": b64}},
        ],
    }])


def analizar_certificado_imagen(screenshot_bytes: bytes, numero_documento: str) -> str:
    """Analiza con visión una captura del certificado y exige veredicto."""
    b64 = base64.b64encode(screenshot_bytes).decode()
    return vd.con_llm(model, [{
        "role": "user",
        "parts": [
            {"text": _PROMPT_REGISTRADURIA.format(doc=numero_documento)},
            {"inline_data": {"mime_type": "image/png", "data": b64}},
        ],
    }])


MAX_BOT_INTENTOS = 4  # reintentos completos si falla el bot


def _intentar_registraduria(numero_documento: str, dia: str, mes: str, anio: str):
    """Un intento completo de consulta a la Registraduría."""
    asyncio.set_event_loop(asyncio.new_event_loop())
    p = sync_playwright().start()
    try:
        # Firefox evade el WAF de la Registraduría (Chromium es bloqueado)
        proxy_cfg = {"server": COLOMBIA_PROXY} if COLOMBIA_PROXY else None
        if COLOMBIA_PROXY:
            print(f"   🌐 Usando proxy colombiano: {COLOMBIA_PROXY[:30]}...")
        browser = p.firefox.launch(headless=True, proxy=proxy_cfg)
        context = browser.new_context(
            viewport={"width": 1366, "height": 768},
            locale="es-CO",
            timezone_id="America/Bogota",
        )
        context.set_default_timeout(45000)

        page = context.new_page()

        # ── Primera carga para establecer cookies ──────────────────────
        print(f"Navegando a {URL_DATOS} (estableciendo cookies)...")
        page.goto(URL_DATOS, timeout=60000)
        time.sleep(4)

        # ── Loop CAPTCHA (hasta 4 intentos) ───────────────────────────
        MAX_INTENTOS = 6
        exito_form = False

        for intento in range(1, MAX_INTENTOS + 1):
            print(f"\nIntento CAPTCHA {intento}/{MAX_INTENTOS}...")

            # Navegar a Datos.aspx
            page.goto(URL_DATOS, timeout=60000)
            # Esperar que la página cargue completamente
            try:
                page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            time.sleep(1)

            # Verificar si la página es de error / bloqueo WAF
            page_title = (page.title() or "").lower()
            if "bloqueo" in page_title or "waf" in page_title:
                print(f"[Registraduría] WAF detectado: '{page.title()}'. Reintentando...")
                continue

            # Esperar campo visible — si no aparece, reintentar
            try:
                page.locator("#ContentPlaceHolder1_TextBox1").wait_for(state="visible", timeout=20000)
            except Exception:
                print(f"Campo no visible. URL: {page.url} Title: {page.title()}")
                time.sleep(3)
                continue

            # Llenar cédula
            page.locator("#ContentPlaceHolder1_TextBox1").fill("")
            page.locator("#ContentPlaceHolder1_TextBox1").type(
                numero_documento, delay=random.randint(60, 140)
            )
            time.sleep(0.3)

            # Seleccionar fecha
            page.locator("#ContentPlaceHolder1_DropDownList1").select_option(value=dia)
            page.locator("#ContentPlaceHolder1_DropDownList2").select_option(value=mes)
            page.locator("#ContentPlaceHolder1_DropDownList3").select_option(value=anio)
            time.sleep(0.5)

            # 4a. Capturar imagen del CAPTCHA
            captcha_bytes = None
            try:
                captcha_img = page.locator("#datos_contentplaceholder1_captcha1_CaptchaImage")
                if captcha_img.count() == 0:
                    captcha_img = page.locator("img[src*='captcha' i], img[src*='Captcha']").first
                captcha_img.wait_for(state="visible", timeout=10000)
                time.sleep(0.5)
                captcha_bytes = captcha_img.screenshot()
                print(f"CAPTCHA capturado ({len(captcha_bytes)} bytes)")
            except Exception as e:
                print(f"No se encontró imagen CAPTCHA: {e}")
                continue

            if not captcha_bytes:
                print("No se pudo obtener la imagen CAPTCHA.")
                continue

            # 4b. Resolver CAPTCHA (2Captcha primero, Gemini fallback)
            codigo = resolver_captcha_imagen_2captcha(captcha_bytes)
            if not codigo:
                print("   2Captcha falló, intentando Gemini...")
                codigo = resolver_captcha_imagen_gemini(captcha_bytes)
            print(f"   Código resuelto: '{codigo}'")

            if not codigo:
                print("Gemini no pudo leer el CAPTCHA. Reintentando con nuevo CAPTCHA...")
                continue

            # 4c. Escribir código en el campo "Código"
            campo_codigo = page.locator("#ContentPlaceHolder1_TextBox2")
            campo_codigo.fill(codigo)
            time.sleep(random.uniform(0.5, 1.0))

            # 4d. Clic en "Continuar"
            print("Enviando formulario (Continuar)...")
            page.locator("#ContentPlaceHolder1_Button1").click()

            # Esperar redirección a Respuesta.aspx
            try:
                page.wait_for_url("**/Respuesta.aspx**", timeout=10000)
                print("Formulario enviado correctamente. Redirigido a Respuesta.aspx.")
                exito_form = True
                break
            except Exception:
                url_actual = page.url
                print(f"No hubo redirección a Respuesta.aspx. URL: {url_actual}")
                print("CAPTCHA incorrecto o datos inválidos. Reintentando...")

        if not exito_form:
            print("\nNo se pudo superar el CAPTCHA después de los intentos. Abortando.")
            browser.close()
            return {"analisis": vd.formatear(vd.INDETERMINADO, "No se pudo superar el CAPTCHA del portal de la Registraduría."), "screenshot_url": ""}

        # ── PASO 5: Estamos en Respuesta.aspx — clic en "Generar Certificado" ──
        print("\nEn Respuesta.aspx. Configurando listeners...")
        page.wait_for_load_state("networkidle", timeout=15000)
        time.sleep(random.uniform(1.0, 1.5))

        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        _tmp_f = tempfile.NamedTemporaryFile(prefix="registraduria_", suffix=".pdf", delete=False)
        archivo_pdf = _tmp_f.name
        _tmp_f.close()
        screenshots_dir = Path(__file__).parent.parent / "web" / "static" / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        fname_png = f"registraduria_{ts}_{uuid.uuid4().hex[:12]}.png"
        screenshot_path = str(screenshots_dir / fname_png)
        _screenshot_url = ""
        pdf_capturado = {"ok": False}

        try:
            def on_response(response):
                ct = response.headers.get("content-type", "").lower()
                if "application/pdf" in ct or "octet-stream" in ct:
                    try:
                        body = response.body()
                        if body and len(body) > 500:
                            with open(archivo_pdf, "wb") as f:
                                f.write(body)
                            pdf_capturado["ok"] = True
                            print(f"PDF capturado vía response ({len(body)} bytes).")
                    except Exception:
                        pass

            page.on("response", on_response)

            # Capturar nueva pestaña si el PDF se abre en popup
            nueva_pagina = {"page": None}
            def on_popup(popup):
                nueva_pagina["page"] = popup
                print(f"Nueva pestaña: {popup.url}")
            context.on("page", on_popup)

            print("Haciendo clic en Generar Certificado...")
            try:
                with page.expect_download(timeout=15000) as dl_info:
                    page.locator("#ContentPlaceHolder1_Button1").click()
                download = dl_info.value
                download.save_as(archivo_pdf)
                pdf_capturado["ok"] = True
                print(f"PDF descargado ({download.suggested_filename}).")
            except Exception:
                # El PDF no se descargó como archivo — puede ser response o nueva pestaña
                page.remove_listener("response", on_response)
                # Esperar hasta 15 segundos a que aparezca vía response o popup
                for _ in range(15):
                    if pdf_capturado["ok"] or nueva_pagina["page"]:
                        break
                    time.sleep(1)

            page.remove_listener("response", on_response)

            # ── PASO 6: Analizar el resultado ─────────────────────────────
            analisis = ""
            if pdf_capturado["ok"]:
                print("\nAnalizando certificado PDF con Gemini AI...")
                analisis = analizar_certificado_pdf(archivo_pdf, numero_documento)
                # Generar screenshot desde el PDF con PyMuPDF
                try:
                    import fitz
                    doc = fitz.open(archivo_pdf)
                    mat = fitz.Matrix(2.0, 2.0)
                    pix = doc[0].get_pixmap(matrix=mat)
                    pix.save(screenshot_path)
                    doc.close()
                    _screenshot_url = f"/static/screenshots/{fname_png}"
                    print("✅ Screenshot del certificado generado")
                except Exception as e:
                    print(f"Screenshot PDF falló ({e}), usando página...")
                if analisis == "VACIO":
                    print("Fallback a análisis visual de la página...")
                    screenshot_bytes = page.screenshot(full_page=True)
                    analisis = analizar_certificado_imagen(screenshot_bytes, numero_documento)

            elif nueva_pagina["page"]:
                popup = nueva_pagina["page"]
                try:
                    popup.wait_for_load_state("networkidle", timeout=15000)
                except Exception:
                    pass
                time.sleep(2)
                print("\nCapturando la nueva pestaña del certificado...")
                screenshot_bytes = popup.screenshot(full_page=True)
                with open(screenshot_path, "wb") as f:
                    f.write(screenshot_bytes)
                _screenshot_url = f"/static/screenshots/{fname_png}"
                print(f"Captura guardada: {screenshot_path}")
                analisis = analizar_certificado_imagen(screenshot_bytes, numero_documento)

            else:
                # Última opción: screenshot de la página actual
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
                time.sleep(3)
                print("\nNo se detectó PDF. Capturando pantalla para análisis visual...")
                screenshot_bytes = page.screenshot(full_page=True)
                with open(screenshot_path, "wb") as f:
                    f.write(screenshot_bytes)
                _screenshot_url = f"/static/screenshots/{fname_png}"
                print(f"Captura guardada: {screenshot_path}")
                analisis = analizar_certificado_imagen(screenshot_bytes, numero_documento)
        finally:
            try:
                Path(archivo_pdf).unlink(missing_ok=True)
            except Exception:
                pass

        print("\n" + "=" * 60)
        print(f"--- REPORTE REGISTRADURÍA (GEMINI) PARA {numero_documento} ---")
        print(analisis)
        print("=" * 60 + "\n")

        print("Proceso finalizado. Cerrando navegador.")
        browser.close()
        return {"analisis": analisis, "screenshot_url": _screenshot_url}

    except Exception as e:
        print(f"[Registraduría] Error en intento: {e}")
        try:
            browser.close()
        except Exception:
            pass
        raise
    finally:
        p.stop()


def consultar_registraduria(numero_documento: str, fecha_expedicion: str):
    """
    Wrapper con reintentos para consultar la Registraduría.
    """
    # Parsear fecha DD/MM/AAAA
    try:
        partes = fecha_expedicion.strip().split("/")
        dia   = partes[0].zfill(2)
        mes   = partes[1].zfill(2)
        anio  = partes[2]
    except Exception:
        print("Formato de fecha inválido. Use DD/MM/AAAA")
        return {"analisis": vd.formatear(vd.INDETERMINADO, "Falta la fecha de expedición del documento (DD/MM/AAAA): sin ella la Registraduría no se puede consultar."), "screenshot_url": ""}

    for intento in range(1, MAX_BOT_INTENTOS + 1):
        print(f"\n{'='*60}")
        print(f"[Registraduría] Intento {intento}/{MAX_BOT_INTENTOS}")
        print(f"{'='*60}")
        try:
            resultado = _intentar_registraduria(numero_documento, dia, mes, anio)
            if resultado and resultado.get("analisis"):
                return resultado
        except Exception as e:
            print(f"[Registraduría] Intento {intento} falló: {e}")
            if intento < MAX_BOT_INTENTOS:
                wait = 3 * intento
                print(f"[Registraduría] Reintentando en {wait}s...")
                time.sleep(wait)

    return {
        "analisis": vd.formatear(vd.INDETERMINADO, "No se pudo completar la consulta a la Registraduría después de varios intentos."),
        "screenshot_url": ""
    }


if __name__ == "__main__":
    print("=" * 60)
    print("   CONSULTA VIGENCIA CÉDULA - REGISTRADURÍA NACIONAL")
    print("   Fuente: certvigenciacedula.registraduria.gov.co")
    print("=" * 60)

    num_doc = input("\nIngrese el número de cédula: ").strip()
    if not num_doc:
        print("El número de cédula no puede estar vacío.")
        sys.exit(1)

    fecha_exp = input("Ingrese la fecha de expedición (DD/MM/AAAA): ").strip()
    if not fecha_exp:
        print("La fecha de expedición no puede estar vacía.")
        sys.exit(1)

    print(f"\nIniciando consulta para cédula: {num_doc} | Fecha: {fecha_exp}...\n")
    consultar_registraduria(num_doc, fecha_exp)
