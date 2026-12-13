"""Rutas del macheo proveedor → proyecto (se montan en el blueprint de cupos).

La app entrega tres funciones, porque las postulaciones viven en su propia base:
    proveedor_actual()   la postulación del usuario que entró ({nit, razon_social,
                         objeto_social, ciudad, estado, job_id}) o None
    consulta_de(job_id)  la consulta de listas de esa postulación ({status, resultados})
    postulaciones()      todas las postulaciones (sin contactos ni representantes)

La consulta de listas trae nombres y cédulas de representantes: solo la lee
`macheo.debida_diligencia`, que devuelve listas, estados y un hash. Nada de eso sale por
la API ni entra al libro.

Variables de entorno (opcionales):
    CUPOS_AFINIDAD       tabla CIIU→UNSPSC (por defecto data/demo/afinidad_ciiu_unspsc.json)
    MACHEO_CACHE_HORAS   cuánto se reusan los datos abiertos de un NIT (por defecto 12)
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

try:
    from . import inicio_web
except ImportError:
    import inicio_web
from flask import jsonify

from backend.services import macheo as mc
from backend.services import proveedores_secop as ps
from backend.services.cupos_libro import GOBIERNO, NACION, PROVEEDOR, ErrorCupo

RAIZ_REPO = Path(__file__).resolve().parents[2]
# Lo único de RUES que sale por la API: con Croma, RUES también trae representantes legales
# (nombres y documentos), que no se muestran ni se guardan aquí.
CAMPOS_RUES_PUBLICOS = (
    "estado_matricula",
    "ultimo_ano_renovado",
    "fecha_matricula",
    "inscrito_proponente",
    "ciiu",
    "camara_comercio",
    "organizacion_juridica",
    "fuente",
)


def rues_publico(rues: dict | None) -> dict | None:
    return {k: rues.get(k) for k in CAMPOS_RUES_PUBLICOS if k in rues} if isinstance(rues, dict) else None


def financiero_libro(fin: dict) -> dict:
    """Lo que queda en el libro de la capacidad financiera: indicadores, tope y el hash de las cifras."""
    return {
        "verificado": fin["verificado"],
        "apto": fin["apto"],
        "ano": fin.get("ano"),
        "endeudamiento": fin.get("endeudamiento"),
        "rentabilidad_patrimonio": fin.get("rentabilidad_patrimonio"),
        "capacidad": fin["capacidad"],
        "segmento": (fin.get("segmento") or {}).get("id"),
        "hash": fin.get("hash"),
    }


class Servicio:
    def __init__(self, obtener, datos_abiertos=None, ruta_afinidad: Path | None = None):
        self.obtener = obtener
        self.datos_abiertos = datos_abiertos or ps.datos_proveedor
        self.ruta_afinidad = Path(
            ruta_afinidad
            or os.environ.get("CUPOS_AFINIDAD")
            or RAIZ_REPO / "data" / "demo" / "afinidad_ciiu_unspsc.json"
        )
        self.ttl = float(os.environ.get("MACHEO_CACHE_HORAS") or 12) * 3600
        self._abiertos: dict[str, tuple[float, dict]] = {}
        self._modelo: tuple[str | None, mc.Modelo | None] = (None, None)
        self._afinidad: mc.Afinidad | None = None
        self._candado = threading.Lock()

    def afinidad(self) -> mc.Afinidad:
        with self._candado:
            if self._afinidad is None:
                try:
                    self._afinidad = mc.Afinidad(json.loads(self.ruta_afinidad.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    self._afinidad = mc.Afinidad(None)
            return self._afinidad

    def modelo(self) -> mc.Modelo:
        proyectos = list(self.obtener().estado()["proyectos"].values())
        firma = hashlib.sha256(
            json.dumps(
                sorted(
                    (
                        p["proyecto_id"],
                        p.get("rubro_id"),
                        bool(p.get("abierto")),
                        p.get("unspsc"),
                        p.get("precio_base"),
                        p.get("descripcion"),
                        p.get("tipo_contrato"),
                        p.get("municipio_nombre"),
                        p.get("ciudad"),
                        p.get("departamento"),
                        p.get("entidad"),
                        p.get("referencia"),
                        p.get("url"),
                    )
                    for p in proyectos
                ),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        afinidad = self.afinidad()
        with self._candado:
            if self._modelo[0] != firma:
                self._modelo = (firma, mc.Modelo([dict(p) for p in proyectos], afinidad))
            return self._modelo[1]

    def abiertos(self, nit: str, forzar: bool = False) -> dict:
        ahora = time.time()
        with self._candado:
            guardado = self._abiertos.get(nit)
        if guardado and not forzar and ahora - guardado[0] < self.ttl and not guardado[1].get("errores"):
            return guardado[1]
        datos = self.datos_abiertos(nit)
        with self._candado:
            if len(self._abiertos) >= 500:
                expirados = [k for k, (ts, _) in self._abiertos.items() if ahora - ts >= self.ttl]
                for k in expirados:
                    del self._abiertos[k]
                if len(self._abiertos) >= 500:
                    mas_viejo = min(self._abiertos, key=lambda k: self._abiertos[k][0])
                    del self._abiertos[mas_viejo]
            self._abiertos[nit] = (time.time(), datos)
        return datos

    def evaluar(self, post: dict, consulta: dict | None, usuario: str = "sistema", forzar: bool = False) -> dict:
        """Debida diligencia + perfil. Si la consulta de listas terminó, queda en el libro (solo si cambió)."""
        abiertos = self.abiertos(post["nit"], forzar)
        dd = mc.debida_diligencia(consulta)
        puerta = mc.compuertas(dd, abiertos)
        perfil = mc.perfil(post, abiertos, dd)
        libro = self.obtener()
        if dd["estado"] == "TERMINADA":
            libro.evaluar_proveedor(
                {
                    "nit": post["nit"],
                    "razon_social": post.get("razon_social") or post["nit"],
                    "semaforo": puerta["semaforo"],
                    "riesgo": puerta["riesgo"],
                    "hallazgos": puerta["hallazgos"],
                    "ciiu": perfil["ciiu"],
                    "inscrito_proponente": perfil["inscrito_proponente"],
                    "contratos_secop": perfil["experiencia"]["contratos"],
                    "capacidad": perfil["capacidad"],
                    "evidence_hash": dd.get("evidence_hash"),
                    "version_reglas": mc.VERSION_REGLAS,
                    "financiero": financiero_libro(perfil["financiero"]),
                },
                usuario,
            )
        return {
            "abiertos": abiertos,
            "diligencia": dd,
            "puerta": puerta,
            "perfil": perfil,
            "libro": libro.proveedor(post["nit"]),
        }

    def informe(self, post: dict, consulta: dict | None, usuario: str = "sistema", forzar: bool = False) -> dict:
        ev = self.evaluar(post, consulta, usuario, forzar)
        modelo = self.modelo()
        # Con la evaluación del libro: si no está habilitado allí, no se recomienda.
        puerta = ev["puerta"]
        rec = mc.recomendar(ev["perfil"], puerta, modelo)
        postulado = set((ev["libro"] or {}).get("postulaciones") or [])
        for fila in rec["recomendados"] + rec["fuera_de_alcance"]:
            fila["postulado"] = fila["proyecto_id"] in postulado
        abiertos, perfil = ev["abiertos"], ev["perfil"]
        nombres = modelo.afinidad
        return {
            "proveedor": {k: post.get(k) for k in ("nit", "razon_social", "objeto_social", "ciudad", "estado")},
            "diligencia": ev["diligencia"],
            "puerta": puerta,
            "perfil": {
                **{k: v for k, v in perfil.items() if k != "texto"},
                "familias": [
                    {"familia": f, "nombre": nombres.nombre(f), "contratos": n}
                    for f, n in list(perfil["experiencia"]["familias"].items())[:8]
                ],
            },
            "datos_abiertos": {
                "consultado": abiertos.get("consultado"),
                "errores": abiertos.get("errores"),
                "rues": rues_publico(abiertos.get("rues")),
                "registro_secop": abiertos.get("registro_secop"),
                "sanciones": abiertos.get("sanciones") or [],
            },
            "libro": ev["libro"],
            **rec,
            "parametros": {**mc.PARAMETROS, "version_reglas": mc.VERSION_REGLAS},
            "afinidad_fuente": modelo.afinidad.fuente,
        }

    def lista(self, post: dict, consulta: dict | None) -> dict:
        """Lo que ve la empresa en su postulación: su validación y, si quedó habilitada, todos los procesos."""
        ev = self.evaluar(post, consulta)
        modelo = self.modelo()
        dd, puerta, perfil = ev["diligencia"], ev["puerta"], ev["perfil"]
        validado = dd["estado"] == "TERMINADA" and puerta["habilitado"]
        estado = "VALIDADO" if validado else "BLOQUEADO" if puerta["semaforo"] == mc.HARD else "PENDIENTE"
        libro = ev["libro"] or {}
        datos = mc.listado(
            perfil,
            puerta if validado else {**puerta, "habilitado": False},
            modelo,
            set(libro.get("postulaciones") or []),
        )
        rues = ev["abiertos"].get("rues")
        exp = perfil["experiencia"]
        return {
            "estado": estado,
            "validacion": {
                **{k: puerta[k] for k in ("semaforo", "riesgo", "requiere_aval", "hallazgos")},
                "camara": {
                    **{
                        k: rues.get(k)
                        for k in ("estado_matricula", "ultimo_ano_renovado", "fecha_matricula", "inscrito_proponente")
                    },
                    "ciiu": perfil["ciiu"],
                    "ciiu_secciones": perfil["ciiu_secciones"],
                }
                if rues
                else None,
                "camara_error": "rues" in (ev["abiertos"].get("errores") or {}),
                "financiero": perfil["financiero"],
                "secop": {
                    "contratos": exp["contratos"],
                    "mayor_contrato": exp["mayor_contrato"],
                    "capacidad": perfil["capacidad"],
                    "empresa_nueva": perfil["empresa_nueva"],
                },
                "libro": {"seq": libro["evaluado"]["seq"], "evidence_hash": libro.get("evidence_hash")}
                if libro.get("evaluado")
                else None,
            },
            **datos,
            "umbral": mc.PARAMETROS["umbral_recomendacion"],
            "pesos": mc.PARAMETROS["pesos"],
            "reglas_financieras": mc.PARAMETROS["financiero"],
            "version_reglas": mc.VERSION_REGLAS,
        }

    def porque(self, post: dict, consulta: dict | None, proyecto_id: str) -> dict:
        """El porqué de un proceso para esta empresa: cada similitud en palabras y lo que le impide tomarlo."""
        ev = self.evaluar(post, consulta)
        modelo = self.modelo()
        i = modelo.indice.get(proyecto_id)
        if i is None:
            raise ErrorCupo("NOT_FOUND", f"Proyecto desconocido: {proyecto_id}")
        p, perfil = modelo.proyectos[i], ev["perfil"]
        r = mc.puntuar(perfil, p, modelo, modelo.vector_texto(perfil["texto"]) if perfil["texto"] else None)
        return {"proyecto_id": proyecto_id, **r, "motivos": mc.reglas_proyecto(perfil, p)}


def agregar_rutas(
    bp,
    login_required,
    obtener,
    yo,
    exigir,
    cuerpo,
    usuario_actual,
    es_admin,
    proveedor_actual,
    consulta_de,
    postulaciones,
    servicio: Servicio,
):
    def postulacion_de(nit: str) -> dict:
        for p in postulaciones():
            if p.get("nit") == nit:
                return p
        raise ErrorCupo("NOT_FOUND", f"No hay postulación con NIT {nit}")

    def solo_nacion() -> None:
        quien = yo()
        if not (quien["admin"] or quien["grupo"] == NACION):
            exigir("evaluar_proveedor")

    @bp.route("/macheo")
    @login_required
    def pagina_macheo():
        return inicio_web.pagina("macheo.html", "macheo", yo)

    @bp.route("/api/macheo/yo")
    @login_required
    def macheo_yo():
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("NOT_FOUND", "Esta cuenta no tiene una postulación de proveedor")
        return jsonify(servicio.informe(post, consulta_de(post.get("job_id"))))

    @bp.route("/api/macheo/yo/proyectos")
    @login_required
    def macheo_yo_proyectos():
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("NOT_FOUND", "Esta cuenta no tiene una postulación de proveedor")
        return jsonify(servicio.lista(post, consulta_de(post.get("job_id"))))

    @bp.route("/api/macheo/yo/proyecto/<proyecto_id>")
    @login_required
    def macheo_yo_proyecto(proyecto_id):
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("NOT_FOUND", "Esta cuenta no tiene una postulación de proveedor")
        return jsonify(servicio.porque(post, consulta_de(post.get("job_id")), proyecto_id))

    @bp.route("/api/macheo/postular", methods=["POST"])
    @login_required
    def macheo_postular():
        exigir("postular")
        post = proveedor_actual()
        if not post:
            raise ErrorCupo("FORBIDDEN", "Solo una empresa con postulación puede postularse a proyectos")
        datos = cuerpo()
        ev = servicio.evaluar(post, consulta_de(post.get("job_id")))
        if not ev["puerta"]["habilitado"]:
            raise ErrorCupo("HARD_BLOCK", "Aún no pasa la debida diligencia", {"hallazgos": ev["puerta"]["hallazgos"]})
        modelo = servicio.modelo()
        i = modelo.indice.get(str(datos.get("proyecto_id") or ""))
        if i is None:
            raise ErrorCupo("NOT_FOUND", f"Proyecto desconocido: {datos.get('proyecto_id')}")
        p = modelo.proyectos[i]
        motivos = mc.reglas_proyecto(ev["perfil"], p)
        if motivos:
            raise ErrorCupo(
                "VALIDATION", "No puede postularse a este proyecto: " + motivos[0]["mensaje"], {"motivos": motivos}
            )
        v = modelo.vector_texto(ev["perfil"]["texto"]) if ev["perfil"]["texto"] else None
        r = mc.puntuar(ev["perfil"], p, modelo, v)
        vista = obtener().postular(
            {
                "nit": post["nit"],
                "proyecto_id": p["proyecto_id"],
                "puntaje": r["puntaje"],
                "componentes": {k: c["s"] for k, c in r["componentes"].items() if c},
                "version_reglas": mc.VERSION_REGLAS,
            },
            usuario_actual(),
        )
        return jsonify({"puntaje": r["puntaje"], "proyecto_id": p["proyecto_id"], "version": vista["version"]})

    @bp.route("/api/macheo/proveedores")
    @login_required
    def macheo_proveedores():
        solo_nacion()
        en_libro = obtener().estado()["proveedores"]
        filas = []
        for p in postulaciones():
            reg = en_libro.get(p.get("nit")) or {}
            filas.append(
                {
                    **{k: p.get(k) for k in ("nit", "razon_social", "ciudad", "estado", "enviada")},
                    **{k: reg.get(k) for k in ("semaforo", "riesgo", "habilitado", "evaluado", "evidence_hash")},
                    "postulaciones": len(reg.get("postulaciones") or []),
                    "hallazgos": reg.get("hallazgos") or [],
                }
            )
        return jsonify({"proveedores": filas, "parametros": {**mc.PARAMETROS, "version_reglas": mc.VERSION_REGLAS}})

    @bp.route("/api/macheo/proveedor/<nit>")
    @login_required
    def macheo_proveedor(nit):
        solo_nacion()
        post = postulacion_de(nit)
        return jsonify(servicio.informe(post, consulta_de(post.get("job_id"))))

    @bp.route("/api/macheo/proveedor/<nit>/evaluar", methods=["POST"])
    @login_required
    def macheo_reevaluar(nit):
        exigir("evaluar_proveedor")
        post = postulacion_de(nit)
        return jsonify(servicio.informe(post, consulta_de(post.get("job_id")), usuario_actual(), forzar=True))

    @bp.route("/api/macheo/proyecto/<proyecto_id>")
    @login_required
    def macheo_proyecto(proyecto_id):
        quien = yo()
        if not (quien["admin"] or quien["grupo"] in (NACION, GOBIERNO)):
            raise ErrorCupo("FORBIDDEN", "Los candidatos de un proyecto los ven el Gobierno y la Nación")
        modelo = servicio.modelo()
        i = modelo.indice.get(proyecto_id)
        if i is None:
            raise ErrorCupo("NOT_FOUND", f"Proyecto desconocido: {proyecto_id}")
        estado = obtener().estado()
        en_libro = estado["proveedores"]
        perfiles = []
        for post in postulaciones()[:50]:
            reg = en_libro.get(post.get("nit"))
            if not reg or not reg["habilitado"]:
                continue
            ev = servicio.evaluar(post, consulta_de(post.get("job_id")))
            perfiles.append((ev["perfil"], ev["puerta"]))
        p = modelo.proyectos[i]
        return jsonify(
            {
                "proyecto_id": proyecto_id,
                "candidatos": mc.candidatos(p, perfiles, modelo)[:20],
                "postulantes": estado["proyectos"].get(proyecto_id, {}).get("postulantes") or [],
                "umbral": mc.PARAMETROS["umbral_recomendacion"],
            }
        )

    return {"grupo_proveedor": PROVEEDOR}
