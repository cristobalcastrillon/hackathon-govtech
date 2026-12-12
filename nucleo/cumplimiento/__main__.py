"""
Línea de comandos.

    python -m cumplimiento fuentes
    python -m cumplimiento estado
    python -m cumplimiento descargar [ofac onu bid fsf dian icij]
    python -m cumplimiento consultar --nombre "Juan Pérez" --tipo CC --documento 12345678 \\
                                     --fecha 01/02/2005 --fuentes nacional --json informe.json
    python -m cumplimiento empresa --nombre "ACME SAS" --nit 900123456 \\
                                   --representante "Ana Gómez;52123456;Gerente;15/03/2001"
    python -m cumplimiento documento certificado_camara.pdf [--tipo estados_financieros]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import config
from .fuentes import FUENTES, INTERNACIONAL, NACIONAL, SIN_CAPTCHA, TODAS

GRUPOS = {"todas": TODAS, "nacional": NACIONAL, "internacional": INTERNACIONAL, "sin-captcha": SIN_CAPTCHA}
ICONO = {"limpio": "✅", "coincidencia": "🔴", "coincidencia_nombre": "🟡", "no_consultada": "⚠️ ", "omitida": "➖"}


def _fuentes(valor: str) -> list:
    ids = []
    for parte in (valor or "nacional").split(","):
        parte = parte.strip().lower()
        if not parte:
            continue
        ids += GRUPOS.get(parte, [parte])
    desconocidas = [i for i in ids if i not in FUENTES]
    if desconocidas:
        raise SystemExit(f"Fuente(s) desconocida(s): {', '.join(desconocidas)}. Usa: python -m cumplimiento fuentes")
    return list(dict.fromkeys(ids))


def _progreso(ev: dict) -> None:
    if ev["evento"] == "inicio":
        print(f"  … {FUENTES[ev['fuente']].nombre}" + (f" [{ev['sujeto']}]" if ev.get("sujeto") else ""),
              file=sys.stderr, flush=True)


def _linea(r: dict) -> str:
    extra = ""
    if r["estado"] == "no_consultada":
        extra = f" — {r.get('error', '')}"
    elif r["estado"] == "omitida":
        extra = f" — {r.get('motivo', '')}"
    elif r.get("encontrados"):
        extra = f" — {r['encontrados']} registro(s)"
        primero = (r.get("registros") or [{}])[0]
        if isinstance(primero, dict):
            desc = primero.get("nombre") or primero.get("analisis") or ""
            if desc:
                extra += f": {str(desc)[:90]}"
    elif r.get("detalle"):
        extra = f" — {str(r['detalle'])[:90]}"
    cache = " (caché)" if r.get("en_cache") else ""
    return f"  {ICONO.get(r['estado'], '?')} {r['fuente_nombre']:<38} {r['estado_texto']}{cache}{extra}"


def _imprimir_informe(inf: dict) -> None:
    print()
    if inf["tipo"] == "empresa":
        if inf["empresa_resultados"]:
            print(f"🏢 {inf['datos'].get('nombre')} (NIT {inf['datos'].get('nit') or 'N/D'})")
            for r in inf["empresa_resultados"]:
                print(_linea(r))
        for rep in inf["representantes"]:
            print(f"\n👤 {rep['nombre']} ({rep['cargo']}) — doc. {rep['cedula'] or 'N/D'}")
            for r in rep["resultados"]:
                print(_linea(r))
    else:
        d = inf["datos"]
        doc = f" — {d.get('tipo_documento', '')} {d.get('numero_documento', '')}" if d.get("numero_documento") else ""
        print(f"👤 {d.get('nombre', '')}{doc}")
        for r in inf["resultados"]:
            print(_linea(r))
    print(f"\nNivel de riesgo: {inf['nivel_riesgo']}   ·   " +
          ", ".join(f"{k}: {v}" for k, v in sorted(inf["conteo"].items())))
    if inf.get("resumen"):
        print("\n" + inf["resumen"])


def _guardar_json(inf: dict, ruta: str | None) -> None:
    if ruta:
        Path(ruta).write_text(json.dumps(inf, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\nInforme guardado en {ruta}")


def cmd_fuentes(_args) -> int:
    for f in FUENTES.values():
        if f.oculta:
            continue
        req = ", ".join(f.requiere)
        marcas = " ".join(x for x, s in (("captcha", f.captcha), ("navegador", f.navegador), ("empresa", f.empresa)) if s)
        print(f"  {f.id:<14} {f.nombre:<38} requiere: {req:<45} {marcas}")
    for g, ids in GRUPOS.items():
        print(f"\n  {g}: {', '.join(ids)}")
    return 0


def cmd_estado(_args) -> int:
    from . import captcha, llm
    print("Claves:")
    for nombre, ok in (("OPENAI_API_KEY (IA)", llm.disponible()), ("TWOCAPTCHA_API_KEY", captcha.disponible()),
                       ("BDME_USUARIO/BDME_PASSWORD", bool(config.clave("BDME_USUARIO") and config.clave("BDME_PASSWORD"))),
                       ("COLOMBIA_PROXY (opcional)", bool(config.clave("COLOMBIA_PROXY")))):
        print(f"  {'✅' if ok else '❌'} {nombre}")
    print(f"\nListas descargadas en {config.listas_dir()}:")
    from datetime import datetime
    for lid in ("ofac", "onu", "bid", "fsf", "dian", "icij"):
        d = config.dir_lista(lid)
        archivos = [f for f in d.rglob("*") if f.is_file()] if d.exists() else []
        if archivos:
            mt = datetime.fromtimestamp(max(f.stat().st_mtime for f in archivos)).strftime("%Y-%m-%d %H:%M")
            print(f"  ✅ {lid:<5} {len(archivos)} archivo(s), actualizada {mt}")
        else:
            print(f"  ❌ {lid:<5} no descargada (python -m cumplimiento descargar {lid})")
    return 0


def cmd_descargar(args) -> int:
    from .descargas import descargar
    res = descargar(args.listas or None)
    for lid, ok in res.items():
        print(f"  {'✅' if ok else '❌'} {lid}")
    return 0 if all(res.values()) else 1


def cmd_consultar(args) -> int:
    from .motor import consultar
    datos = {"nombre": args.nombre, "tipo_documento": args.tipo, "numero_documento": args.documento,
             "fecha_expedicion": args.fecha, "nit": args.nit}
    inf = consultar({k: v for k, v in datos.items() if v}, fuentes=_fuentes(args.fuentes),
                    usar_cache=not args.sin_cache, hilos=args.hilos,
                    on_progreso=None if args.silencioso else _progreso, con_resumen=not args.sin_resumen)
    _imprimir_informe(inf)
    _guardar_json(inf, args.json)
    return 0


def _representante(texto: str) -> dict:
    partes = [p.strip() for p in texto.split(";")]
    claves = ("nombre", "cedula", "cargo", "fecha_expedicion", "tipo_documento")
    return {k: v for k, v in zip(claves, partes) if v}


def cmd_empresa(args) -> int:
    from .motor import consultar_empresa
    reps = [_representante(r) for r in args.representante or []]
    if args.representantes_json:
        reps += json.loads(Path(args.representantes_json).read_text(encoding="utf-8"))
    inf = consultar_empresa({"nombre": args.nombre, "nit": args.nit or ""}, reps, fuentes=_fuentes(args.fuentes),
                            usar_cache=not args.sin_cache, hilos=args.hilos,
                            on_progreso=None if args.silencioso else _progreso, con_resumen=not args.sin_resumen)
    _imprimir_informe(inf)
    _guardar_json(inf, args.json)
    return 0


def cmd_documento(args) -> int:
    from .documentos import extraer_documento
    ruta = Path(args.archivo)
    datos = extraer_documento(ruta.read_bytes(), ruta.name, tipo_forzado=args.tipo)
    print(json.dumps(datos, ensure_ascii=False, indent=2, default=str))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cumplimiento", description="CumplimientoPRO sin interfaz")
    ap.add_argument("-v", "--verbose", action="store_true", help="mostrar el registro detallado")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("fuentes", help="lista las fuentes y grupos disponibles").set_defaults(fn=cmd_fuentes)
    sub.add_parser("estado", help="claves configuradas y listas descargadas").set_defaults(fn=cmd_estado)

    p = sub.add_parser("descargar", help="descarga/actualiza las listas locales")
    p.add_argument("listas", nargs="*", help="ofac onu bid fsf dian icij (por defecto todas menos icij)")
    p.set_defaults(fn=cmd_descargar)

    def comunes(p):
        p.add_argument("--fuentes", default="nacional",
                       help="ids separados por coma o grupo: todas, nacional, internacional, sin-captcha")
        p.add_argument("--json", help="guardar el informe completo en este archivo")
        p.add_argument("--sin-cache", action="store_true")
        p.add_argument("--sin-resumen", action="store_true", help="no generar el resumen con IA")
        p.add_argument("--hilos", type=int, default=4, help="fuentes sin navegador en paralelo")
        p.add_argument("--silencioso", action="store_true")

    p = sub.add_parser("consultar", help="consulta una persona")
    p.add_argument("--nombre", default="")
    p.add_argument("--tipo", default="CC", help="CC, CE, TI, PA, PEP, PPT, NIT")
    p.add_argument("--documento", default="")
    p.add_argument("--fecha", default="", help="fecha de expedición DD/MM/AAAA")
    p.add_argument("--nit", default="")
    comunes(p)
    p.set_defaults(fn=cmd_consultar)

    p = sub.add_parser("empresa", help="consulta una empresa y sus representantes legales")
    p.add_argument("--nombre", required=True)
    p.add_argument("--nit", default="")
    p.add_argument("--representante", action="append",
                   help='"Nombre;cédula;cargo;fecha_expedicion;tipo" (se puede repetir)')
    p.add_argument("--representantes-json", help="archivo JSON con la lista de representantes")
    comunes(p)
    p.set_defaults(fn=cmd_empresa)

    p = sub.add_parser("documento", help="extrae datos de una cédula, Cámara de Comercio o estados financieros")
    p.add_argument("archivo")
    p.add_argument("--tipo", default=None, help="forzar tipo: cedula, camara_comercio, estados_financieros")
    p.set_defaults(fn=cmd_documento)

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="  [%(name)s] %(message)s", stream=sys.stderr)
    try:
        return args.fn(args)
    except (ValueError, KeyError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
