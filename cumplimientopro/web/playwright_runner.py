"""
Ejecuta un bot Playwright en proceso completamente aislado.
Recibe JSON por stdin → devuelve JSON por stdout.

Al importar buscadores se obtiene toda la lógica de wrapping ya hecha.
Los print() del bot van a stderr (visible en el log del servidor).
"""
import sys, json, os, traceback

_WEB = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_WEB, '..', 'src')
sys.path.insert(0, _SRC)
sys.path.insert(0, _WEB)

_BDME_TIPO_MAP = {
    "CC":"28979","NIT":"28980","TI":"28981",
    "CE":"28982","PA":"28983","PPT":"263418",
}


def _run(req: dict) -> dict:
    bot  = req['bot']
    args = req.get('args', [])

    import buscadores as b

    if bot == 'contraloria':
        return b.buscar_contraloria(args[0], args[1])

    if bot == 'policia':
        return b.buscar_policia(args[0], args[1])

    if bot == 'inhabilidades':
        return b.buscar_inhabilidades(args[0], args[1], args[2] if len(args) > 2 else "")

    if bot == 'registraduria':
        return b.buscar_registraduria(args[0], args[1] if len(args) > 1 else "")

    if bot == 'procuraduria':
        return b.buscar_procuraduria(int(args[0]), args[1], args[2] if len(args) > 2 else "")

    if bot == 'bdme':
        return b.buscar_bdme(args[0], args[1], args[2] if len(args) > 2 else "")

    raise ValueError(f"Bot desconocido: {bot}")


if __name__ == '__main__':
    _real_stdout = sys.stdout
    sys.stdout = sys.stderr          # logs del bot → stderr (log del servidor)
    try:
        req = json.loads(sys.stdin.read())
        result = _run(req)
        sys.stdout = _real_stdout
        print(json.dumps({'ok': True, 'result': result}))
    except Exception:
        sys.stdout = _real_stdout
        print(json.dumps({'ok': False, 'error': traceback.format_exc()}))
