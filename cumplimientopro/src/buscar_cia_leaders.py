import re
import threading
import time
import concurrent.futures as _cf
import requests
import sys
import unicodedata
from bs4 import BeautifulSoup
from datetime import datetime

from matcher_nombres import tokens_consulta, filtrar

# ==============================================================
#  CIA World Leaders – Búsqueda por nombre y país
#  Fuente: https://www.cia.gov/resources/world-leaders/foreign-governments/
#
#  Contrato con web/buscadores.py:
#    obtener_lideres_pais(slug)                -> list[dict] (cargo, nombre, fecha, raw, pais)
#    buscar_nombre_en_lideres(nombre, lideres) -> list[dict]
#  Nuevas:
#    listar_paises()                           -> list[{"pais", "slug"}] (todos, ~199)
#    buscar_en_todos_los_paises(nombre)        -> dict (ver docstring)
#
#  Fuente de datos: el sitio es Gatsby y publica JSON estáticos:
#    - page-data/foreign-governments/<slug>/page-data.json  (~6 KB por país,
#      con nombre, cargo y fecha de actualización)
#    - una "static query" con TODOS los países y nombres (~190 KB, 1 petición)
#  Costo medido (2026-10): 199 países; barrido completo país por país = 199
#  peticiones / 1,2 MB / ~5 s con 8 hilos; con el índice global basta 1 petición
#  (+1 por país con coincidencia para traer el cargo). Todo se cachea 24 h.
#
#  Si un país no se puede consultar (HTTP != 200, estructura inesperada,
#  timeout) se LANZA CIANoDisponible: nunca se devuelve "sin resultado" sin
#  haber consultado.
# ==============================================================

BASE_URL = "https://www.cia.gov/resources/world-leaders/foreign-governments/"
_PAGE_DATA = "https://www.cia.gov/resources/world-leaders/page-data/"
HEADERS  = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    )
}
_TIMEOUT = 20
_CACHE_TTL_S = 24 * 3600
_cache_paises: dict = {}          # slug -> (ts, lideres)
_cache_indice: dict = {"ts": 0.0, "nodos": None}
_cache_lock = threading.Lock()
_session = requests.Session()


class CIANoDisponible(RuntimeError):
    """No se pudo consultar CIA World Leaders: el resultado NO es 'sin coincidencias'."""


# ── Mapa de nombre normalizado → slug de la CIA ──────────────────
# Nombres en español y sus slugs de la URL de CIA
PAISES = {
    # A
    "afganistan": "afghanistan", "afghanistan": "afghanistan",
    "albania": "albania",
    "argelia": "algeria", "algeria": "algeria",
    "andorra": "andorra",
    "angola": "angola",
    "antigua y barbuda": "antigua-and-barbuda",
    "argentina": "argentina",
    "armenia": "armenia",
    "australia": "australia",
    "austria": "austria",
    "azerbaiyan": "azerbaijan", "azerbaiyán": "azerbaijan",
    # B
    "bahamas": "bahamas-the",
    "bahrein": "bahrain", "bahréin": "bahrain",
    "bangladesh": "bangladesh",
    "barbados": "barbados",
    "bielorrusia": "belarus", "belarus": "belarus",
    "belgica": "belgium", "bélgica": "belgium",
    "belice": "belize", "belice": "belize",
    "benin": "benin", "benín": "benin",
    "butan": "bhutan", "bhután": "bhutan",
    "bolivia": "bolivia",
    "bosnia": "bosnia-and-herzegovina",
    "botswana": "botswana",
    "brasil": "brazil", "brazil": "brazil",
    "brunei": "brunei",
    "bulgaria": "bulgaria",
    "burkina faso": "burkina-faso",
    "burundi": "burundi",
    # C
    "cabo verde": "cabo-verde",
    "camboya": "cambodia", "cambodia": "cambodia",
    "camerun": "cameroon", "camerún": "cameroon",
    "canada": "canada", "canadá": "canada",
    "republica centroafricana": "central-african-republic",
    "chad": "chad",
    "chile": "chile",
    "china": "china",
    "colombia": "colombia",
    "comoras": "comoros",
    "congo": "congo-republic-of-the",
    "republica democratica del congo": "congo-democratic-republic-of-the",
    "costa rica": "costa-rica",
    "croacia": "croatia",
    "cuba": "cuba",
    "chipre": "cyprus", "cyprus": "cyprus",
    "republica checa": "czechia", "czechia": "czechia",
    # D
    "dinamarca": "denmark", "denmark": "denmark",
    "djibouti": "djibouti",
    "dominica": "dominica",
    "republica dominicana": "dominican-republic",
    # E
    "ecuador": "ecuador",
    "egipto": "egypt", "egypt": "egypt",
    "el salvador": "el-salvador",
    "guinea ecuatorial": "equatorial-guinea",
    "eritrea": "eritrea",
    "estonia": "estonia",
    "eswatini": "eswatini",
    "etiopia": "ethiopia", "etiopía": "ethiopia",
    # F
    "fiji": "fiji",
    "finlandia": "finland", "finland": "finland",
    "francia": "france", "france": "france",
    # G
    "gabon": "gabon", "gabón": "gabon",
    "gambia": "gambia-the",
    "georgia": "georgia",
    "alemania": "germany", "germany": "germany",
    "ghana": "ghana",
    "grecia": "greece", "greece": "greece",
    "granada": "grenada",
    "guatemala": "guatemala",
    "guinea": "guinea",
    "guinea-bisau": "guinea-bissau",
    "guyana": "guyana",
    # H
    "haiti": "haiti", "haití": "haiti",
    "honduras": "honduras",
    "hungria": "hungary", "hungría": "hungary",
    # I
    "islandia": "iceland",
    "india": "india",
    "indonesia": "indonesia",
    "iran": "iran", "irán": "iran",
    "irak": "iraq", "iraq": "iraq",
    "irlanda": "ireland",
    "israel": "israel",
    "italia": "italy", "italy": "italy",
    # J
    "jamaica": "jamaica",
    "japon": "japan", "japón": "japan",
    "jordania": "jordan",
    # K
    "kazajistan": "kazakhstan", "kazajistán": "kazakhstan",
    "kenia": "kenya",
    "kiribati": "kiribati",
    "corea del norte": "korea-north",
    "corea del sur": "korea-south",
    "kuwait": "kuwait",
    "kirguistan": "kyrgyzstan", "kirguistán": "kyrgyzstan",
    # L
    "laos": "laos",
    "letonia": "latvia",
    "libano": "lebanon", "líbano": "lebanon",
    "lesoto": "lesotho",
    "liberia": "liberia",
    "libia": "libya",
    "liechtenstein": "liechtenstein",
    "lituania": "lithuania",
    "luxemburgo": "luxembourg",
    # M
    "madagascar": "madagascar",
    "malaui": "malawi",
    "malasia": "malaysia",
    "maldivas": "maldives",
    "mali": "mali", "malí": "mali",
    "malta": "malta",
    "islas marshall": "marshall-islands",
    "mauritania": "mauritania",
    "mauricio": "mauritius",
    "mexico": "mexico", "méxico": "mexico",
    "micronesia": "micronesia-federated-states-of",
    "moldavia": "moldova",
    "monaco": "monaco", "mónaco": "monaco",
    "mongolia": "mongolia",
    "montenegro": "montenegro",
    "marruecos": "morocco",
    "mozambique": "mozambique",
    "myanmar": "burma", "birmania": "burma", "burma": "burma",
    # N
    "namibia": "namibia",
    "nauru": "nauru",
    "nepal": "nepal",
    "paises bajos": "netherlands", "holanda": "netherlands",
    "nueva zelanda": "new-zealand",
    "nicaragua": "nicaragua",
    "niger": "niger", "níger": "niger",
    "nigeria": "nigeria",
    "noruega": "norway",
    # O
    "oman": "oman", "omán": "oman",
    # P
    "pakistan": "pakistan", "pakistán": "pakistan",
    "palau": "palau",
    "panama": "panama", "panamá": "panama",
    "papua nueva guinea": "papua-new-guinea",
    "paraguay": "paraguay",
    "peru": "peru", "perú": "peru",
    "filipinas": "philippines",
    "polonia": "poland",
    "portugal": "portugal",
    # Q
    "qatar": "qatar",
    # R
    "rumania": "romania",
    "rusia": "russia",
    "ruanda": "rwanda",
    # S
    "saint kitts y nevis": "saint-kitts-and-nevis",
    "santa lucia": "saint-lucia",
    "san vicente": "saint-vincent-and-the-grenadines",
    "samoa": "samoa",
    "san marino": "san-marino",
    "santo tome y principe": "sao-tome-and-principe",
    "arabia saudita": "saudi-arabia",
    "senegal": "senegal",
    "serbia": "serbia",
    "seychelles": "seychelles",
    "sierra leona": "sierra-leone",
    "singapur": "singapore",
    "eslovaquia": "slovakia",
    "eslovenia": "slovenia",
    "islas salomon": "solomon-islands",
    "somalia": "somalia",
    "sudafrica": "south-africa", "sudáfrica": "south-africa",
    "sudan del sur": "south-sudan",
    "espana": "spain", "españa": "spain",
    "sri lanka": "sri-lanka",
    "sudan": "sudan", "sudán": "sudan",
    "surinam": "suriname",
    "suecia": "sweden",
    "suiza": "switzerland",
    "siria": "syria",
    # T
    "taiwan": "taiwan",
    "tayikistan": "tajikistan",
    "tanzania": "tanzania",
    "tailandia": "thailand",
    "timor oriental": "timor-leste",
    "togo": "togo",
    "tonga": "tonga",
    "trinidad y tobago": "trinidad-and-tobago",
    "tunez": "tunisia", "túnez": "tunisia",
    "turquia": "turkey", "turquía": "turkey",
    "turkmenistan": "turkmenistan",
    "tuvalu": "tuvalu",
    # U
    "uganda": "uganda",
    "ucrania": "ukraine",
    "emiratos arabes unidos": "united-arab-emirates",
    "reino unido": "united-kingdom",
    # Estados Unidos no aparece: CIA World Leaders solo publica gobiernos extranjeros.
    "uruguay": "uruguay",
    "uzbekistan": "uzbekistan",
    # V
    "vanuatu": "vanuatu",
    "ciudad del vaticano": "holy-see-vatican-city", "vaticano": "holy-see-vatican-city",
    "venezuela": "venezuela",
    "vietnam": "vietnam",
    # Y
    "yemen": "yemen",
    # Z
    "zambia": "zambia",
    "zimbabue": "zimbabwe",
    # Agregados (existen en cia.gov y no estaban mapeados)
    "aruba": "aruba", "bermudas": "bermuda", "bermuda": "bermuda",
    "islas cook": "cook-islands", "costa de marfil": "cote-divoire",
    "kosovo": "kosovo", "niue": "niue", "macedonia del norte": "north-macedonia",
}


def normalizar(texto: str) -> str:
    """Elimina tildes y pasa a minúsculas para comparaciones robustas."""
    sin_tildes = unicodedata.normalize("NFD", texto)
    sin_tildes = "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn")
    return sin_tildes.lower().strip()


def resolver_slug(pais_input: str) -> tuple[str, str]:
    """Devuelve (slug_cia, nombre_normalizado) o ('', '') si no se encuentra."""
    norm = normalizar(pais_input)
    # Búsqueda exacta
    if norm in PAISES:
        return PAISES[norm], norm
    # Búsqueda parcial
    for clave, slug in PAISES.items():
        if norm in clave or clave in norm:
            return slug, clave
    return "", ""


def _slugify(pais: str) -> str:
    """'Congo, Democratic Republic of the' -> 'congo-democratic-republic-of-the'."""
    t = unicodedata.normalize("NFKD", pais or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[\'’()]", "", t)
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def _get_json(url: str, que: str) -> dict:
    try:
        resp = _session.get(url, headers=HEADERS, timeout=_TIMEOUT)
    except requests.Timeout:
        raise CIANoDisponible(f"CIA World Leaders no respondió a tiempo ({que})")
    except requests.RequestException as e:
        raise CIANoDisponible(f"No se pudo conectar con CIA World Leaders ({que}): {type(e).__name__}")
    if resp.status_code != 200:
        raise CIANoDisponible(f"CIA World Leaders respondió {resp.status_code} ({que})")
    try:
        return resp.json()
    except ValueError:
        raise CIANoDisponible(f"CIA World Leaders devolvió una respuesta que no es JSON ({que})")


def _indice_global() -> list:
    """Static query de Gatsby con todos los países y sus líderes (solo nombres)."""
    c = _cache_indice
    if c["nodos"] and time.time() - c["ts"] < _CACHE_TTL_S:
        return c["nodos"]
    with _cache_lock:
        if c["nodos"] and time.time() - c["ts"] < _CACHE_TTL_S:
            return c["nodos"]
        pagina = _get_json(_PAGE_DATA + "foreign-governments/page-data.json", "índice de países")
        hashes = pagina.get("staticQueryHashes") or []
        for h in hashes:
            try:
                sq = _get_json(_PAGE_DATA + f"sq/d/{h}.json", "índice de países")
            except CIANoDisponible:
                continue
            nodos = (((sq or {}).get("data") or {}).get("leaders") or {}).get("nodes")
            if isinstance(nodos, list) and len(nodos) >= 150:
                c["nodos"] = nodos
                c["ts"] = time.time()
                return nodos
        raise CIANoDisponible("CIA World Leaders cambió de estructura: no se encontró el índice de países")


def listar_paises() -> list:
    """Todos los países publicados por CIA World Leaders: [{"pais", "slug"}].
    1 petición (~190 KB), caché 24 h."""
    return [{"pais": n.get("country", ""), "slug": _slugify(n.get("country", ""))}
            for n in _indice_global() if n.get("country")]


def _lideres_desde_json(slug: str) -> list:
    data = _get_json(_PAGE_DATA + f"foreign-governments/{slug}/page-data.json", slug)
    page = (((data or {}).get("result") or {}).get("data") or {}).get("page")
    if not isinstance(page, dict) or not isinstance(page.get("leaders"), list):
        raise CIANoDisponible(f"CIA World Leaders cambió de estructura ({slug})")
    fecha = page.get("date_updated") or ""
    pais = page.get("country") or slug
    lideres = []
    for l in page["leaders"]:
        nombre = (l.get("name") or "").strip()
        if not nombre or nombre.upper() in ("VACANT", "--"):
            continue
        cargo = (l.get("title") or "").strip() or "N/D"
        hon = (l.get("honorific") or "").strip()
        lideres.append({
            "cargo": cargo,
            "nombre": f"{hon} {nombre}".strip() if hon else nombre,
            "fecha": f"Last updated: {fecha}" if fecha else "",
            "raw": f"{cargo} {nombre}",
            "pais": pais,
        })
    return lideres


def obtener_lideres_pais(slug: str) -> list[dict]:
    """
    Líderes de un país: lista de dicts con 'cargo', 'nombre', 'fecha', 'raw', 'pais'.
    Usa el JSON de Gatsby (fallback: HTML). Caché por país de 24 h en memoria.
    Lanza CIANoDisponible si no se pudo consultar o la página no trae líderes.
    """
    slug = (slug or "").strip().strip("/")
    if not slug:
        raise ValueError("País vacío para CIA World Leaders")
    ent = _cache_paises.get(slug)
    if ent and time.time() - ent[0] < _CACHE_TTL_S:
        return ent[1]
    try:
        lideres = _lideres_desde_json(slug)
    except CIANoDisponible as e_json:
        try:
            lideres = _lideres_desde_html(slug)
        except CIANoDisponible:
            raise e_json
    if not lideres:
        raise CIANoDisponible(f"CIA World Leaders no devolvió líderes para '{slug}'")
    _cache_paises[slug] = (time.time(), lideres)
    return lideres


def _lideres_desde_html(slug: str) -> list[dict]:
    """
    Fallback: descarga la página HTML del país y extrae los líderes.
    La CIA usa divs con class='leader-info' que contienen cargo+nombre concatenados.
    """
    url = f"{BASE_URL}{slug}/"
    try:
        resp = _session.get(url, headers=HEADERS, timeout=_TIMEOUT)
    except requests.RequestException as e:
        raise CIANoDisponible(f"No se pudo conectar con CIA World Leaders ({slug}): {type(e).__name__}")
    if resp.status_code != 200:
        raise CIANoDisponible(f"CIA World Leaders respondió {resp.status_code} ({slug})")

    soup = BeautifulSoup(resp.text, "html.parser")
    lideres = []

    # Detectar fecha de actualización (está en un elemento separado)
    fecha_actualizacion = ""
    for tag in soup.find_all(True):
        txt = tag.get_text(strip=True)
        if "last updated" in txt.lower() and len(txt) < 60:
            fecha_actualizacion = txt
            break

    bloques = soup.find_all("div", class_="leader-info")
    for bloque in bloques:
        texto = bloque.get_text(strip=True)
        if not texto or texto.upper() == "VACANT" or texto == "--":
            continue
        partes = re.split(
            r'(?<=[a-z\.\)])([A-Z][a-záéíóú]+\s+[A-Z]+)',
            texto, maxsplit=1
        )
        if len(partes) >= 2:
            cargo  = partes[0].strip()
            nombre = (partes[1] + (partes[2] if len(partes) > 2 else "")).strip()
        else:
            m = re.match(r'^([A-Z][a-z]+\.?\s*(?:of\s+\S+(?:\s+\S+)?\s*)*)\s*(.+)$', texto)
            if m:
                cargo  = m.group(1).strip()
                nombre = m.group(2).strip()
            else:
                cargo  = "N/D"
                nombre = texto
        lideres.append({"cargo": cargo, "nombre": nombre, "fecha": fecha_actualizacion,
                        "raw": texto, "pais": slug})
    if not lideres:
        raise CIANoDisponible(f"CIA World Leaders: página de '{slug}' sin líderes reconocibles")
    return lideres


def buscar_nombre_en_lideres(nombre_buscar: str, lideres: list[dict]) -> list[dict]:
    """Líderes cuyo nombre contiene TODAS las palabras significativas del nombre
    buscado (orden libre, sin tildes). Antes bastaba UNA palabra (p.ej. "JUAN")."""
    if any(isinstance(l, dict) and "error" in l for l in (lideres or [])):
        raise CIANoDisponible(f"Lista de líderes con error: {lideres[0].get('error')}")
    if not tokens_consulta(nombre_buscar):
        raise ValueError("El nombre a buscar en CIA está vacío o no tiene palabras significativas")
    return filtrar(nombre_buscar, lideres or [], ["nombre"])


def buscar_en_todos_los_paises(nombre: str, max_hilos: int = 8) -> dict:
    """
    Busca el nombre en TODOS los países de CIA World Leaders.
    1) Índice global (1 petición, caché 24 h) para encontrar los países con
       coincidencia; 2) detalle (cargo) solo de esos países.
    Si el índice global no está disponible, barre país por país (~199
    peticiones de ~6 KB, ~5 s con 8 hilos, caché 24 h por país).
    Retorna {"registros": [...], "paises_consultados": int,
             "paises_con_resultado": [...], "paises_no_consultados": [...]}.
    Lanza CIANoDisponible si no se pudo consultar y no hay coincidencias.
    """
    if not tokens_consulta(nombre):
        raise ValueError("El nombre a buscar en CIA está vacío o no tiene palabras significativas")
    registros, con_res, fallidos = [], [], []
    try:
        nodos = _indice_global()
        paises = [(n.get("country", ""), _slugify(n.get("country", "")),
                   [{"nombre": (l or {}).get("name", "")} for l in (n.get("leaders") or [])])
                  for n in nodos if n.get("country")]
        candidatos = [(p, s) for p, s, lid in paises if buscar_nombre_en_lideres(nombre, lid)]
        total = len(paises)
    except CIANoDisponible:
        candidatos = None
        total = 0

    if candidatos is None:
        # Fallback: barrido país por país
        try:
            lista = listar_paises()
        except CIANoDisponible:
            lista = [{"pais": k, "slug": v} for k, v in {_slugify(v): v for v in PAISES.values()}.items()]
        candidatos = [(p["pais"], p["slug"]) for p in lista]
        total = len(candidatos)

    def _uno(ps):
        pais, slug = ps
        return pais, slug, buscar_nombre_en_lideres(nombre, obtener_lideres_pais(slug))

    with _cf.ThreadPoolExecutor(max_workers=max_hilos) as ex:
        futs = {ex.submit(_uno, c): c for c in candidatos}
        for f in _cf.as_completed(futs):
            pais, slug = futs[f]
            try:
                _, _, hits = f.result()
            except Exception as e:
                fallidos.append(f"{pais}: {e}")
                continue
            if hits:
                con_res.append(pais)
                for h in hits:
                    h = dict(h)
                    h["pais"] = pais
                    registros.append(h)

    if fallidos and not registros:
        raise CIANoDisponible("No se pudo consultar CIA World Leaders para: " + "; ".join(fallidos[:5]))
    return {"registros": registros, "paises_consultados": total,
            "paises_con_resultado": sorted(con_res), "paises_no_consultados": fallidos}


def sep(char="─", n=65): print(char * n)


def main():
    print("\n" + "═" * 65)
    print("   🌐 CIA WORLD LEADERS – BÚSQUEDA DE LÍDERES MUNDIALES")
    print(f"   Fuente: cia.gov/resources/world-leaders/foreign-governments")
    print(f"   {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("═" * 65 + "\n")

    while True:
        sep("═")
        nombre = input("  👤 Nombre a buscar (parcial):        ").strip()
        pais   = input("  🌎 País (en español o inglés):       ").strip()

        if not nombre or not pais:
            print("  ⚠️  Debes ingresar nombre y país.")
            if input("  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        # Resolver slug del país
        slug, nombre_pais_norm = resolver_slug(pais)
        if not slug:
            print(f"\n  ❌ País «{pais}» no reconocido.")
            print("  Verifica el nombre en español o inglés (ej: Colombia, France, Germany).")
            if input("  ¿Reintentar? (s/n): ").strip().lower() != "s": break
            continue

        url_pais = f"{BASE_URL}{slug}/"
        print(f"\n  ⏳ Consultando líderes de {pais.upper()} en CIA.gov...")
        print(f"     URL: {url_pais}\n")

        try:
            lideres = obtener_lideres_pais(slug)
            coincidencias = buscar_nombre_en_lideres(nombre, lideres)
        except Exception as e:
            sep("═")
            print(f"  ❌ Error al consultar la CIA: {e}")
            sep("═")
            if input("  ¿Otra consulta? (s/n): ").strip().lower() != "s": break
            continue

        sep("═")
        print(f"  País consultado:  {pais.upper()}")
        print(f"  Nombre buscado:   {nombre}")
        print(f"  Total líderes encontrados en la página: {len(lideres)}")
        sep()

        if not coincidencias:
            print(f"\n  ✅ RESULTADO: «{nombre}» NO aparece como líder de {pais.upper()}")
            print("     según el registro actual de la CIA World Leaders.\n")
        else:
            print(f"\n  ⚠️  COINCIDENCIA(S) ENCONTRADA(S): {len(coincidencias)} resultado(s)\n")
            for c in coincidencias:
                print(f"  ┌─ CARGO:  {c.get('cargo', 'N/D')}")
                print(f"  └─ NOMBRE: {c.get('nombre', 'N/D')}")
                if c.get("fecha"):
                    print(f"     Activo al: {c['fecha']}")
                print()

            print(f"  ❗ Esta persona aparece como líder activo o reciente de {pais.upper()}.")
            print("     Considera esto como una señal PEP (Persona Políticamente Expuesta).\n")

        # Mostrar todos los líderes del país (opcional)
        sep()
        ver_todos = input("  ¿Ver todos los líderes de este país? (s/n): ").strip().lower()
        if ver_todos == "s":
            print(f"\n  Todos los líderes de {pais.upper()} ({len(lideres)} registros):\n")
            for i, l in enumerate(lideres, 1):
                print(f"  [{i:3d}] {l.get('cargo', ''):<45} {l.get('nombre', '')}")
            print()

        sep("═")
        if input("  ¿Otra consulta? (s/n): ").strip().lower() != "s":
            print("\n  ¡Hasta luego!\n")
            break


if __name__ == "__main__":
    main()
