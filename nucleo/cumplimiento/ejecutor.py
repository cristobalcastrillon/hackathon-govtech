"""
Ejecuta UNA fuente en un proceso aislado (lo usa el motor para las fuentes con navegador).

Entrada por stdin:  {"funcion": "cumplimiento.fuentes.policia:consultar", "datos": {...}}
                    (o {"fuente": "policia", ...}: se busca la función en el registro)
Salida por stdout:  {"ok": true, "resultado": {...}}  |  {"ok": false, "error": "..."}
Los logs del bot van a stderr.
"""
import json
import logging
import sys
import traceback


def main() -> None:
    salida = sys.stdout
    sys.stdout = sys.stderr  # cualquier print() de librerías no ensucia la respuesta
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="  [%(name)s] %(message)s")
    try:
        import importlib
        req = json.loads(sys.stdin.read())
        funcion = req.get("funcion")
        if not funcion:
            from cumplimiento.fuentes import obtener
            funcion = obtener(req["fuente"]).funcion
        modulo, _, nombre = funcion.partition(":")
        fn = getattr(importlib.import_module(modulo), nombre or "consultar")
        resultado = fn(req.get("datos") or {})
        respuesta = {"ok": True, "resultado": resultado}
    except Exception:
        respuesta = {"ok": False, "error": traceback.format_exc(limit=5)}
    salida.write(json.dumps(respuesta, ensure_ascii=False, default=str) + "\n")
    salida.flush()


if __name__ == "__main__":
    main()
