import os
import re
import uuid
import time
import base64
import requests
import json
from pathlib import Path
from datetime import datetime
import asyncio
from playwright.sync_api import sync_playwright
from llm_client import GenerativeModel
import veredicto as vd
import captcha_utils as cu

# ==============================================================
#  POLICÍA NACIONAL – CONSULTA INHABILIDADES (Ley 1918 de 2018)
#  Portal: https://inhabilidades.policia.gov.co:8080/
# ==============================================================

# ── Constantes hardcodeadas (empresa consultante) ───────────────
# Empresa que figura como solicitante ante el portal. BUG-14: configurable para que
# coincida con el registro de la empresa (los valores por defecto son los de siempre).
NOMBRE_EMPRESA = os.environ.get("CUMPI_EMPRESA_NOMBRE") or "Control & Risk"
NIT_EMPRESA    = os.environ.get("CUMPI_EMPRESA_NIT") or "901928149-0"

# ── APIs ────────────────────────────────────────────────────────
TWOCAPTCHA_API_KEY = os.environ.get("TWOCAPTCHA_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
RECAPTCHA_SITEKEY  = "6LflZLwUAAAAAP6-I_SuqVa1YDSTqfMyk43peb_M"
URL_BASE           = "https://inhabilidades.policia.gov.co:8080"

modelo_gemini = GenerativeModel()  # OpenAI GPT-5-nano via llm_client

TIPO_DOC_OPCIONES = {
    "1": ("CC", "Cédula de Ciudadanía"),
    "2": ("CX", "Cédula de Extranjería"),
    "3": ("PA", "Pasaporte"),
}


# ── Utilidades ──────────────────────────────────────────────────
def sep(char="─", n=65): print(char * n)


def resolver_captcha_2captcha(url_pagina: str, sitekey: str) -> str:
    """Resuelve reCAPTCHA Enterprise usando 2Captcha."""
    print("   🔐 Resolviendo CAPTCHA con 2Captcha (puede tardar ~30 seg)...")
    try:
        submit = requests.post(
            "http://2captcha.com/in.php",
            data={
                "key":      TWOCAPTCHA_API_KEY,
                "method":   "userrecaptcha",
                "version":  "enterprise",
                "googlekey": sitekey,
                "pageurl":  url_pagina,
                "json":     1,
            },
            timeout=30,
        )
        resp_en = submit.json()
        if resp_en.get("status") != 1:
            print(f"   ❌ Error al enviar CAPTCHA: {resp_en.get('request')}")
            return ""

        captcha_id = resp_en["request"]
        print(f"   ⏳ CAPTCHA en cola (ID: {captcha_id}). Esperando respuesta...")

        for _ in range(30):
            time.sleep(2)
            poll = requests.get(
                "http://2captcha.com/res.php",
                params={"key": TWOCAPTCHA_API_KEY, "action": "get", "id": captcha_id, "json": 1},
                timeout=15,
            )
            r = poll.json()
            if r.get("status") == 1:
                print("   ✅ CAPTCHA resuelto.")
                return r["request"]
            if r.get("request") != "CAPCHA_NOT_READY":
                print(f"   ❌ Error 2Captcha: {r.get('request')}")
                return ""

        print("   ❌ CAPTCHA timeout (150 seg).")
        return ""
    except Exception as e:
        print(f"   ❌ Excepción en 2Captcha: {e}")
        return ""


def extraer_datos_cedula(ruta_imagen: str):
    """
    Usa Gemini Vision para extraer los datos de una foto de cédula colombiana.
    Devuelve dict con: tipo_doc, numero_doc, fecha_expedicion.
    """
    print(f"   📸 Analizando imagen de cédula con Gemini Vision: {ruta_imagen}")
    if not os.path.exists(ruta_imagen):
        print(f"   ❌ Archivo no encontrado: {ruta_imagen}")
        return None

    with open(ruta_imagen, "rb") as f:
        imagen_bytes = f.read()
    b64 = base64.b64encode(imagen_bytes).decode()
    ext = Path(ruta_imagen).suffix.lower().replace(".", "")
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg",
            "png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg")

    prompt = """Analiza esta imagen de una cédula de ciudadanía colombiana.
Extrae ÚNICAMENTE los siguientes datos en formato JSON estricto:
{
  "tipo_doc": "CC",
  "numero_doc": "NÚMERO AQUÍ (solo dígitos, sin puntos ni espacios)",
  "fecha_expedicion": "DD/MM/AAAA",
  "nombres": "NOMBRE(S) COMPLETO(S)",
  "apellidos": "APELLIDO(S) COMPLETO(S)"
}
Si no puedes leer algún campo con certeza, pon null.
Responde SOLO el JSON, sin texto adicional."""

    try:
        resp = modelo_gemini.generate_content([
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime, "data": b64}},
                ],
            }
        ])
        texto = resp.text.strip()
        # Limpiar posibles bloques de código markdown
        if "```" in texto:
            texto = texto.split("```")[1]
            if texto.startswith("json"):
                texto = texto[4:]
        datos = json.loads(texto.strip())
        print(f"   ✅ Datos extraídos: N° {datos.get('numero_doc')} | "
              f"Fecha expedición: {datos.get('fecha_expedicion')}")
        return datos
    except Exception as e:
        print(f"   ❌ Error al extraer datos de la cédula: {e}")
        return None


def pedir_datos_manual():
    """Solicita los datos al usuario por consola."""
    sep("═")
    print("   📋 INGRESO MANUAL DE DATOS")
    sep("═")

    while True:
        print("\n  Tipo de documento:")
        for k, (cod, desc) in TIPO_DOC_OPCIONES.items():
            print(f"  [{k}] {desc} ({cod})")
        tipo_sel = input("\n  Selecciona [1/2/3] (Enter para CC): ").strip() or "1"
        if tipo_sel in TIPO_DOC_OPCIONES:
            tipo_cod, tipo_desc = TIPO_DOC_OPCIONES[tipo_sel]
            break
        print(f"  ⚠️  Opción '{tipo_sel}' inválida. Escribe 1, 2 ó 3.")

    numero = input(f"\n  Número de {tipo_desc}: ").strip()
    if not numero:
        print("  ⚠️  Número de documento obligatorio.")
        return None

    fecha = input("  Fecha de expedición (DD/MM/AAAA): ").strip()
    if not fecha:
        print("  ⚠️  Fecha de expedición obligatoria.")
        return None

    return {
        "tipo_doc":        tipo_cod,
        "numero_doc":      numero,
        "fecha_expedicion": fecha,
    }


def _consultar_inhabilidades_raw(tipo_doc: str, numero_doc: str, fecha_exp: str):
    """
    Usa Playwright para:
    1. Abrir la página
    2. Llenar el formulario
    3. Resolver el CAPTCHA con 2Captcha
    4. Enviar y extraer el resultado
    """
    asyncio.set_event_loop(asyncio.new_event_loop())
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 1024},
            ignore_https_errors=True,  # El sitio usa puerto 8080 con cert no estándar
        )
        page = context.new_page()

        print(f"\n   🌐 Abriendo portal: {URL_BASE}")
        page.goto(URL_BASE, timeout=30000)
        time.sleep(5)

        # Llenar formulario
        print("   📝 Llenando formulario...")
        page.select_option("#tipo", tipo_doc)
        page.fill("#nuip", numero_doc)
        page.fill("#fechaExpNuip", fecha_exp)
        page.fill("#nombreEmpresa", NOMBRE_EMPRESA)
        page.fill("#nitEmpresa",    NIT_EMPRESA)

        # Aceptar términos — usar JS para evitar que la <label> intercepte el click
        page.evaluate("""(() => {
            const cb = document.getElementById('cbCondiciones');
            if (cb && !cb.checked) {
                cb.checked = true;
                cb.dispatchEvent(new Event('change', {bubbles: true}));
                cb.dispatchEvent(new Event('click',  {bubbles: true}));
            }
        })()""")

        # Resolver CAPTCHA con captcha_utils (sitekey fijo para este portal)
        token_captcha = cu._inyectar_token.__module__  # dummy para importar
        import captcha_utils
        # Obtener token directamente con sitekey conocido
        token_captcha = ""
        for _ in range(captcha_utils.MAX_RETRIES_2CAPTCHA):
            import requests as _req
            try:
                r = _req.post("http://2captcha.com/in.php", data={
                    "key": TWOCAPTCHA_API_KEY, "method": "userrecaptcha",
                    "version": "enterprise", "googlekey": RECAPTCHA_SITEKEY,
                    "pageurl": URL_BASE, "json": 1,
                }, timeout=30)
                res = r.json()
                if res.get("status") != 1:
                    time.sleep(2)
                    continue
                cid = res["request"]
                for _ in range(captcha_utils.POLL_MAX):
                    time.sleep(captcha_utils.POLL_INTERVAL)
                    p2 = _req.get("http://2captcha.com/res.php",
                                  params={"key": TWOCAPTCHA_API_KEY, "action": "get", "id": cid, "json": 1},
                                  timeout=15)
                    p2j = p2.json()
                    if p2j.get("status") == 1:
                        token_captcha = p2j["request"]
                        break
                    if p2j.get("request") != "CAPCHA_NOT_READY":
                        break
                if token_captcha:
                    break
            except Exception as e:
                print(f"   ⚠️ Error 2Captcha: {e}")
                time.sleep(2)

        if not token_captcha:
            browser.close()
            return "ERROR: No se pudo resolver el CAPTCHA.", ""

        # Inyectar token con captcha_utils (dispara callback + habilita botones)
        captcha_utils._inyectar_token(page, token_captcha)

        print("   🚀 Enviando formulario...")
        captcha_utils.forzar_submit(page, "form")

        # Esperar a que el resultado cargue completamente
        print("   ⏳ Esperando respuesta del portal...")
        try:
            page.wait_for_load_state("networkidle", timeout=40000)
        except Exception:
            pass
        time.sleep(6)  # Tiempo para que el JS del portal termine

        # Scroll para mostrar el área del resultado
        page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
        time.sleep(1)

        # Screenshot del resultado (más fiable que el HTML crudo)
        screenshot_bytes = page.screenshot(full_page=True, type="png")
        screenshot_url = ""
        try:
            screenshots_dir = Path(__file__).parent.parent / "web" / "static" / "screenshots"
            screenshots_dir.mkdir(parents=True, exist_ok=True)
            # Nombre no adivinable y sin colisiones entre consultas simultáneas (BUG-22/SEC-01)
            fname = f"inhabilidades_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:12]}.png"
            with open(screenshots_dir / fname, "wb") as f:
                f.write(screenshot_bytes)
            screenshot_url = f"/static/screenshots/{fname}"
        except Exception as e:
            print(f"   ⚠️ Error guardando screenshot: {e}")
        # Verificar si el portal rechazó el CAPTCHA (redirigió a página inicial)
        body_text = ""
        try:
            body_text = page.inner_text("body")
        except Exception:
            pass
        browser.close()

        if "cbCondiciones" in body_text or "Términos y Condiciones" in body_text:
            # Portal rechazó el token → marcar como fallo de CAPTCHA
            return b"__captcha_failed__", screenshot_url, ""

    finally:
        pw.stop()
    # body_text permite decidir con la frase oficial sin depender de la IA (BUG-03)
    return screenshot_bytes, screenshot_url, body_text


def consultar_inhabilidades(tipo_doc: str, numero_doc: str, fecha_exp: str):
    """Intenta hasta 3 veces resolver el CAPTCHA y obtener el resultado de inhabilidades."""
    MAX_INTENTOS = 3
    for intento in range(1, MAX_INTENTOS + 1):
        print(f"\n{'='*55}\n   INHABILIDADES POLICÍA — Intento {intento}/{MAX_INTENTOS}\n{'='*55}")
        try:
            resultado = _consultar_inhabilidades_raw(tipo_doc, numero_doc, fecha_exp)
            if isinstance(resultado, tuple):
                screen_bytes = resultado[0]
                if screen_bytes == b"__captcha_failed__":
                    print(f"   ❌ CAPTCHA rechazado intento {intento}. {'Reintentando...' if intento < MAX_INTENTOS else 'Sin más intentos.'}")
                    time.sleep(2)
                    continue
                return resultado
            # Error string
            if isinstance(resultado, str) and resultado.startswith("ERROR"):
                print(f"   ❌ Error intento {intento}: {resultado}")
                time.sleep(2)
                continue
            return resultado
        except Exception as e:
            print(f"   ❌ Excepción intento {intento}: {e}")
            time.sleep(2)
    return "ERROR: No se pudo resolver el CAPTCHA de Inhabilidades después de varios intentos.", ""


_RE_NO_REGISTRA = re.compile(r"\bNO\s+(?:SE\s+)?REGISTRA\w*\s+(?:ALGUNA\s+)?INHABILIDAD")
_RE_REGISTRA = re.compile(r"(?<!\bNO )\bREGISTRA\w*\s+(?:UNA\s+|ALGUNA\s+)?INHABILIDAD")


def veredicto_por_texto(body_text: str, numero_doc: str):
    """BUG-03. Decide con la frase oficial del certificado ("NO REGISTRA INHABILIDAD" /
    "REGISTRA INHABILIDAD") sin usar IA. Exige que el número consultado aparezca en la
    página, para no confundir el formulario o un texto explicativo con el resultado.
    Devuelve el análisis con veredicto, o None si el texto no es concluyente."""
    texto = vd.normalizar(vd.sin_citas(body_text or ""))
    if not texto or not vd.documento_presente(texto, numero_doc):
        return None
    no_registra = bool(_RE_NO_REGISTRA.search(texto))
    registra = bool(_RE_REGISTRA.search(_RE_NO_REGISTRA.sub(" ", texto)))
    if no_registra and not registra:
        return vd.formatear(vd.LIMPIO, "El certificado de la Policía Nacional (Ley 1918 de 2018) "
                                       "indica: NO REGISTRA INHABILIDAD para el documento consultado.")
    if registra and not no_registra:
        return vd.formatear(vd.HALLAZGO, "El certificado de la Policía Nacional (Ley 1918 de 2018) "
                                         "indica que el documento consultado REGISTRA INHABILIDAD.")
    return None


def interpretar_resultado_gemini(screenshot_bytes: bytes, numero_doc: str) -> str:
    """Lee con visión la captura del resultado (Registro de inhabilidades por delitos
    sexuales contra menores, Ley 1918 de 2018) y exige veredicto."""
    import base64
    b64 = base64.b64encode(screenshot_bytes).decode()
    prompt = (
        f"Captura del portal de consulta de inhabilidades de la Policía Nacional de Colombia "
        f"(Ley 1918 de 2018), documento {numero_doc}. "
        f"LIMPIO solo si la página muestra el resultado de la consulta para ese documento e indica "
        f"explícitamente que NO registra inhabilidades. HALLAZGO si indica que SÍ registra. "
        f"INDETERMINADO si se ve el formulario, un captcha sin resolver, un mensaje de error o "
        f"'los datos no coinciden'."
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
    print("   👮 POLICÍA NACIONAL – CONSULTA INHABILIDADES (Ley 1918/2018)")
    print("       Empresa: Control & Risk | NIT: 901928149-0")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    while True:
        sep("═")
        print("  ¿Cómo deseas ingresar los datos?")
        print("  [1] 📸 Foto de la cédula (Gemini extrae los datos automáticamente)")
        print("  [2] ⌨️  Ingresar datos manualmente")
        print("  [3] 🚪 Salir")
        opcion = input("\n  Selecciona [1/2/3]: ").strip()

        if opcion == "3":
            print("\n  ¡Hasta luego!\n")
            break

        datos = None

        if opcion == "1":
            sep()
            ruta = input("  Ruta de la imagen de la cédula (jpg/png): ").strip().strip("'\"")
            if not ruta:
                print("  ⚠️  Debes ingresar la ruta de la imagen.")
                continue
            datos_cedula = extraer_datos_cedula(ruta)
            if not datos_cedula:
                print("  ⚠️  No se pudieron extraer datos. ¿Ingresar manualmente? (s/n): ", end="")
                if input().strip().lower() == "s":
                    datos = pedir_datos_manual()
            else:
                datos = {
                    "tipo_doc":        datos_cedula.get("tipo_doc", "CC"),
                    "numero_doc":      datos_cedula.get("numero_doc", ""),
                    "fecha_expedicion": datos_cedula.get("fecha_expedicion", ""),
                }
                sep()
                print("  Datos extraídos de la cédula:")
                print(f"  • Tipo:   {datos['tipo_doc']}")
                print(f"  • Número: {datos['numero_doc']}")
                print(f"  • F. Exp: {datos['fecha_expedicion']}")
                if datos_cedula.get("nombres"):
                    print(f"  • Nombre: {datos_cedula.get('nombres')} {datos_cedula.get('apellidos','')}")
                confirmar = input("\n  ¿Los datos son correctos? (s/n): ").strip().lower()
                if confirmar != "s":
                    datos = pedir_datos_manual()

        elif opcion == "2":
            datos = pedir_datos_manual()
        else:
            print("  ⚠️  Opción no válida.")
            continue

        if not datos:
            if input("\n  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        if not datos.get("numero_doc") or not datos.get("fecha_expedicion"):
            print("  ❌ Faltan datos obligatorios.")
            continue

        sep("═")
        print(f"\n  🔍 Consultando inhabilidades para:")
        print(f"     Tipo documento: {datos['tipo_doc']}")
        print(f"     N° Documento:   {datos['numero_doc']}")
        print(f"     Fecha Exp.:     {datos['fecha_expedicion']}")
        print(f"     Empresa:        {NOMBRE_EMPRESA} | NIT: {NIT_EMPRESA}")
        print("\n  ⏳ Abriendo el portal de la Policía Nacional...\n")

        html = consultar_inhabilidades(
            tipo_doc=datos["tipo_doc"],
            numero_doc=datos["numero_doc"],
            fecha_exp=datos["fecha_expedicion"],
        )

        if html.startswith("ERROR"):
            sep("═")
            print(f"\n  ❌ {html}\n")
        else:
            sep("═")
            print("\n  🤖 INTERPRETANDO RESULTADO CON GEMINI AI...\n")
            sep()
            interpretacion = interpretar_resultado_gemini(html, datos["numero_doc"])
            for linea in interpretacion.split("\n"):
                print(f"  {linea}")
            print()

        sep("═")
        if input("  ¿Realizar otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
