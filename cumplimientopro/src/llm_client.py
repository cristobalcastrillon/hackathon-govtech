"""
Cliente LLM unificado — wrapper drop-in compatible con google.generativeai.GenerativeModel,
pero internamente usando OpenAI (GPT-5-nano por defecto).

Permite migrar el código existente cambiando UNA línea:
    # antes
    import google.generativeai as genai
    genai.configure(api_key=GEMINI_API_KEY)
    _modelo = genai.GenerativeModel('gemini-2.5-flash')

    # después
    from llm_client import GenerativeModel
    _modelo = GenerativeModel('gpt-5-nano')

El método .generate_content() acepta los mismos formatos que Gemini:
    - str:                       solo texto
    - list[str, dict]:           texto + imagen/PDF inline (Gemini-style)
    - list[dict con 'parts']:    formato Gemini extendido con role/parts/inline_data
    - dict con 'inline_data':    parte multimodal individual

Retorna un objeto con atributo .text — igual que Gemini.
"""
from __future__ import annotations

import base64
import os
from typing import Any

try:
    from openai import OpenAI
    _HAS_OPENAI = True
except ImportError:
    _HAS_OPENAI = False
    OpenAI = None  # type: ignore

# Proveedor: "openai" (por defecto), "gemini" o "vertex". Los dos de Google se usan por su
# API compatible con OpenAI (mismo SDK y formato de mensajes):
#   gemini → Gemini API (AI Studio), clave GEMINI_API_KEY.
#   vertex → Vertex AI con clave de API de Google Cloud (VERTEX_API_KEY, formato "AQ.…") en
#            el proyecto VERTEX_PROJECT. Vertex no acepta la clave como "Bearer": va en el
#            encabezado x-goog-api-key, y los modelos llevan el prefijo "google/".
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openai").strip().lower()
ES_GOOGLE = LLM_PROVIDER in ("gemini", "vertex")
GEMINI_BASE_URL = (os.environ.get("GEMINI_BASE_URL")
                   or "https://generativelanguage.googleapis.com/v1beta/openai/")
VERTEX_PROJECT = os.environ.get("VERTEX_PROJECT", "").strip()
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "").strip() or "global"
VERTEX_BASE_URL = os.environ.get("VERTEX_BASE_URL") or (
    f"https://aiplatform.googleapis.com/v1/projects/{VERTEX_PROJECT}/locations/"
    f"{VERTEX_LOCATION}/endpoints/openapi")
# Modelo por defecto. Override por env var LLM_MODEL.
# Con Gemini, gemini-2.5-flash-lite es el más barato vigente (gemini-2.5-flash ahora se
# redirige a gemini-3.5-flash-lite, que cuesta más).
DEFAULT_MODEL = os.environ.get("LLM_MODEL") or (
    "gemini-2.5-flash-lite" if ES_GOOGLE else "gpt-6-luna")
# Reasoning effort: bajo evita gastar tokens en "thinking" interno (GPT-5/GPT-6).
# Valores según el modelo: none | minimal | low | medium | high (gpt-6-luna no acepta minimal)
REASONING_EFFORT = os.environ.get("LLM_REASONING_EFFORT") or "low"
# Timeout por llamada (segundos) y reintentos del SDK. Sin esto el SDK de OpenAI
# espera hasta 600 s y reintenta 2 veces → una consulta podía colgarse ~30 min.
try:
    LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "60"))
except ValueError:
    LLM_TIMEOUT = 60.0
LLM_MAX_RETRIES = 1


class LLMRespuestaVacia(RuntimeError):
    """El modelo respondió sin texto: no hay análisis (no debe leerse como 'limpio')."""


class LLMError(RuntimeError):
    """El proveedor rechazó la petición. El mensaje incluye su motivo real: el SDK solo
    decía "Error code: 400" y el motivo (p. ej. clave inválida) se perdía."""

    def __init__(self, mensaje: str, status: int | None = None, body: Any = None):
        super().__init__(mensaje)
        self.status_code = status
        self.body = body


def _motivo_proveedor(body: Any) -> str:
    """Mensaje de error del proveedor (OpenAI o Gemini, que lo envuelve en una lista)."""
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("status") or "")[:300]
        return str(err)[:300]
    return str(body or "")[:300]


def describir_error(e: Exception) -> LLMError:
    """Convierte un error del SDK en uno con el motivo legible."""
    status = getattr(e, "status_code", None)
    motivo = _motivo_proveedor(getattr(e, "body", None)) or str(e)
    if "api key" in motivo.lower() or status in (401, 403):
        clave = {"gemini": "GEMINI_API_KEY", "vertex": "VERTEX_API_KEY"}.get(LLM_PROVIDER, "OPENAI_API_KEY")
        texto = (f"La clave de la IA no es válida o no tiene permiso ({clave}): {motivo}. "
                 "Hay que renovarla en la configuración del servidor.")
    else:
        texto = f"La IA rechazó la petición{f' (HTTP {status})' if status else ''}: {motivo}"
    return LLMError(texto, status, getattr(e, "body", None))

_client: OpenAI | None = None


def nombre_modelo(modelo: str) -> str:
    """Nombre del modelo como lo espera el proveedor (Vertex: "google/<modelo>")."""
    if LLM_PROVIDER == "vertex" and "/" not in modelo:
        return f"google/{modelo}"
    return modelo


def crear_cliente(timeout: float = None, max_retries: int = None) -> OpenAI:
    """Cliente del proveedor configurado (también lo usa estados_financieros.py)."""
    if not _HAS_OPENAI:
        raise RuntimeError("openai SDK no instalado. Agrégalo a requirements.txt: openai>=1.50")
    timeout = LLM_TIMEOUT if timeout is None else timeout
    max_retries = LLM_MAX_RETRIES if max_retries is None else max_retries
    if LLM_PROVIDER == "vertex":
        api_key = os.environ.get("VERTEX_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            raise RuntimeError("VERTEX_API_KEY no está configurado en el entorno.")
        if not VERTEX_PROJECT and not os.environ.get("VERTEX_BASE_URL"):
            raise RuntimeError("VERTEX_PROJECT no está configurado en el entorno.")

        # El SDK siempre agrega "Authorization: Bearer <clave>" y Vertex rechaza la petición
        # si llega: se quita justo antes de enviar, y la clave va en x-goog-api-key.
        import openai as _oa

        def _sin_bearer(request):
            request.headers.pop("Authorization", None)

        http = _oa.DefaultHttpxClient(timeout=timeout, event_hooks={"request": [_sin_bearer]})
        return OpenAI(api_key=api_key, base_url=VERTEX_BASE_URL, timeout=timeout,
                      max_retries=max_retries, http_client=http,
                      default_headers={"x-goog-api-key": api_key})
    if LLM_PROVIDER == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY no está configurado en el entorno.")
        return OpenAI(api_key=api_key, base_url=GEMINI_BASE_URL, timeout=timeout, max_retries=max_retries)
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY no está configurado en el entorno.")
    return OpenAI(api_key=api_key, timeout=timeout, max_retries=max_retries)


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = crear_cliente()
    return _client


class _Response:
    """Compatible con google.generativeai response — tiene .text."""

    def __init__(self, text: str):
        self.text = text


class GenerativeModel:
    """
    Drop-in replacement para google.generativeai.GenerativeModel.

    Internamente usa OpenAI /chat/completions con un modelo que soporta vision (GPT-5-nano).
    """

    def __init__(self, model_name: str = DEFAULT_MODEL):
        # Si el caller pasa un nombre de modelo Gemini ("gemini-2.5-flash"), lo ignoramos
        # y usamos el modelo por defecto (LLM_MODEL): así el modelo y su costo se eligen
        # solo por configuración.
        if model_name.startswith("gemini") or not model_name:
            self.model_name = DEFAULT_MODEL
        else:
            self.model_name = model_name

    def generate_content(self, content: Any, **kwargs) -> _Response:
        """Acepta los mismos formatos que Gemini y retorna un objeto con .text."""
        messages = [{"role": "user", "content": self._to_openai_content(content)}]
        response_format = kwargs.pop("response_format", None)

        # Si el prompt pide JSON explícitamente, forzar JSON mode para evitar markdown raro.
        if response_format is None and self._prompt_pide_json(content):
            response_format = {"type": "json_object"}

        params = {
            "model": nombre_modelo(self.model_name),
            "messages": messages,
        }
        # reasoning_effort solo aplica a modelos de razonamiento: OpenAI (GPT-5, GPT-6, o-series) y
        # Gemini 3/4 (lo traduce a su nivel de "thinking"; gemini-4-hydrogen piensa en "high" por defecto)
        if (self.model_name.startswith(("gpt-5", "gpt-6", "gemini-3", "gemini-4"))
                or "o1" in self.model_name or "o3" in self.model_name):
            params["reasoning_effort"] = REASONING_EFFORT

        if response_format:
            params["response_format"] = response_format

        try:
            client = _get_client()
            try:
                resp = client.chat.completions.create(**params)
            except Exception as e:
                # Si JSON mode falló (modelo no lo soporta), reintentar sin response_format.
                if response_format and "response_format" in (str(e) + _motivo_proveedor(getattr(e, "body", None))):
                    params.pop("response_format", None)
                    resp = client.chat.completions.create(**params)
                else:
                    raise
        except Exception as e:
            if getattr(e, "status_code", None) is not None:
                raise describir_error(e) from e
            raise
        return _Response(self._extraer_texto(resp))

    @staticmethod
    def _extraer_texto(resp) -> str:
        """Texto de la respuesta; lanza LLMRespuestaVacia si viene vacío."""
        try:
            choice = resp.choices[0]
        except (AttributeError, IndexError, TypeError):
            raise LLMRespuestaVacia("El modelo de IA no devolvió ninguna respuesta")
        msg = getattr(choice, "message", None)
        text = (getattr(msg, "content", None) or "") if msg is not None else ""
        if not text.strip():
            motivo = getattr(choice, "finish_reason", "") or ""
            rechazo = getattr(msg, "refusal", None) if msg is not None else None
            detalle = f" (finish_reason={motivo})" if motivo else ""
            if rechazo:
                detalle += f" (rechazo: {str(rechazo)[:120]})"
            raise LLMRespuestaVacia(f"El modelo de IA devolvió una respuesta vacía{detalle}")
        return text

    @staticmethod
    def _to_openai_content(content: Any) -> list[dict] | str:
        """
        Convierte formatos estilo Gemini a formato OpenAI multimodal.

        Casos:
          - str: "hola"                                              → texto
          - [str, dict_inline]:  ["analiza", {"mime_type":"image/jpeg","data":"..."}]
          - [dict_inline, str]:  inverso
          - list de dicts con 'inline_data':  formato Gemini full
          - dict con 'parts':                  formato Gemini con role
        """
        # Caso 1: string simple → texto plano (OpenAI lo acepta como string)
        if isinstance(content, str):
            return content

        # Caso 2: lista → puede ser mezcla de strings y dicts multimodales
        if isinstance(content, list):
            parts_out: list[dict] = []
            for item in content:
                parts_out.extend(GenerativeModel._convert_part(item))
            # Si todo terminó siendo solo texto, devolverlo como string
            if all(p.get("type") == "text" for p in parts_out):
                return "\n".join(p["text"] for p in parts_out)
            return parts_out

        # Caso 3: dict individual
        if isinstance(content, dict):
            return GenerativeModel._convert_part(content)  # type: ignore

        # Fallback: convertir a string
        return str(content)

    @staticmethod
    def _convert_part(item: Any) -> list[dict]:
        """Convierte un item suelto a lista de parts OpenAI."""
        # String → texto
        if isinstance(item, str):
            return [{"type": "text", "text": item}]

        if not isinstance(item, dict):
            return [{"type": "text", "text": str(item)}]

        # Formato Gemini con role + parts
        if "parts" in item:
            out: list[dict] = []
            for p in item["parts"]:
                out.extend(GenerativeModel._convert_part(p))
            return out

        # Formato {"text": "..."}
        if "text" in item and "mime_type" not in item and "inline_data" not in item:
            return [{"type": "text", "text": item["text"]}]

        # Formato Gemini compact: {"mime_type": "image/jpeg", "data": "<b64>"}
        if "mime_type" in item and "data" in item:
            return [GenerativeModel._build_media_part(item["mime_type"], item["data"])]

        # Formato Gemini extendido: {"inline_data": {"mime_type": ..., "data": ...}}
        if "inline_data" in item:
            mt = item["inline_data"].get("mime_type", "")
            data = item["inline_data"].get("data", "")
            return [GenerativeModel._build_media_part(mt, data)]

        # Desconocido — convertir a string como fallback
        return [{"type": "text", "text": str(item)}]

    @staticmethod
    def _build_media_part(mime_type: str, data: str | bytes) -> dict:
        """Construye un part multimodal OpenAI desde mime_type + base64."""
        # Normalizar data a string base64
        if isinstance(data, bytes):
            data = base64.b64encode(data).decode("ascii")

        if mime_type.startswith("image/"):
            return {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{data}"},
            }
        if mime_type == "application/pdf" and LLM_PROVIDER == "vertex":
            # Vertex no acepta partes "file": el PDF va como data URL en image_url
            return {"type": "image_url", "image_url": {"url": f"data:application/pdf;base64,{data}"}}
        if mime_type == "application/pdf":
            return {
                "type": "file",
                "file": {
                    "filename": "document.pdf",
                    "file_data": f"data:application/pdf;base64,{data}",
                },
            }
        # Otro mime — degradamos a texto con aviso
        return {"type": "text", "text": f"[Archivo {mime_type} no soportado]"}

    @staticmethod
    def _prompt_pide_json(content: Any) -> bool:
        """Detecta si el prompt pide respuesta JSON, para activar JSON mode."""
        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            for it in content:
                if isinstance(it, str):
                    text += " " + it
                elif isinstance(it, dict):
                    if "text" in it:
                        text += " " + str(it.get("text", ""))
                    if "parts" in it:
                        for p in it["parts"]:
                            if isinstance(p, dict) and "text" in p:
                                text += " " + p["text"]
        low = text.lower()
        return ("json" in low and ("solo json" in low or "only json" in low or "responde json" in low
                or "sin markdown" in low or "responde solo" in low or "respond only" in low))


# ── API compatible con google.generativeai (para minimizar cambios en imports) ──
def configure(api_key: str = "", **kwargs):
    """No-op — la key se lee de OPENAI_API_KEY directamente. Mantenido por compat."""
    # Si alguien pasa una key (compat con genai.configure), la respetamos
    if api_key and not os.environ.get("OPENAI_API_KEY"):
        os.environ["OPENAI_API_KEY"] = api_key
