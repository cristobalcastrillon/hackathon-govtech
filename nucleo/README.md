# CumplimientoPRO — núcleo sin interfaz

La lógica completa de CumplimientoPRO (consultas de debida diligencia LAFT/SARLAFT) sin la aplicación web:
sin Flask, plantillas, usuarios, wallet ni pagos. Se usa desde la terminal o como librería de Python.

## Instalación

```bash
cd nucleo
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[pruebas]"
playwright install --with-deps chromium firefox
cp ../.env.example .env        # y rellenar las claves (ver abajo)
python -m cumplimiento descargar          # OFAC, ONU, BID, UE (FSF) y DIAN
python -m cumplimiento descargar icij     # opcional: Offshore Leaks (~600 MB en disco)
python -m cumplimiento estado             # qué claves y listas hay
```

## Claves (`.env` en `nucleo/` o en la raíz del repo)

| Variable | Para qué | Fuentes que la necesitan |
|---|---|---|
| `OPENAI_API_KEY` | IA: leer capturas, certificados sin la frase oficial, resumen, PDFs | Inhabilidades, BDME, resumen y documentos (en Contraloría, Policía, Registraduría y Procuraduría es opcional: solo se usa si el certificado no trae la frase oficial) |
| `TWOCAPTCHA_API_KEY` | resolver reCAPTCHA / captchas de imagen | Contraloría, Policía, Inhabilidades, Registraduría, Procuraduría, BDME |
| `BDME_USUARIO`, `BDME_PASSWORD` | usuario del portal de deudores morosos | BDME |
| `COLOMBIA_PROXY` (opcional) | `http://ip:puerto` con salida en Colombia | BDME, Registraduría (si el portal bloquea la IP) |
| `BM_API_KEY` (opcional) | API del Banco Mundial (se renueva sola) | Banco Mundial |
| `INHABILIDADES_EMPRESA`, `INHABILIDADES_NIT` (opcional) | empresa consultante que pide el portal (NIT `123456789-0`) | Inhabilidades |
| `CUMPLI_DATOS` (opcional) | carpeta de datos (por defecto `nucleo/datos`) | — |

Sin una clave, las fuentes que la necesitan salen como **"No se pudo consultar"** (nunca como limpias).

## Uso en la terminal

```bash
python -m cumplimiento fuentes      # fuentes y grupos (todas, nacional, internacional, sin-captcha)

python -m cumplimiento consultar --nombre "Juan Pérez Gómez" --tipo CC --documento 12345678 \
    --fecha 01/02/2005 --fuentes nacional --json informe.json

python -m cumplimiento empresa --nombre "ACME SAS" --nit 900123456-7 \
    --representante "Ana Gómez;52123456;Gerente;15/03/2001" --fuentes nacional

python -m cumplimiento documento certificado_camara.pdf      # extrae representantes legales
python -m cumplimiento documento eeff_2025.pdf --tipo estados_financieros
```

## Uso como librería

```python
from cumplimiento import consultar, consultar_empresa, consultar_fuente

inf = consultar({"nombre": "Juan Pérez", "tipo_documento": "CC", "numero_documento": "12345678",
                 "fecha_expedicion": "01/02/2005"}, fuentes=["ofac", "onu", "policia", "procuraduria"])
for r in inf["resultados"]:
    print(r["fuente_nombre"], r["estado"], r.get("error", ""))
print(inf["nivel_riesgo"], inf["resumen"])
```

Cada resultado trae `estado`:

| estado | significado |
|---|---|
| `limpio` | se consultó y no hay coincidencias |
| `coincidencia` | aparece (listas de sanciones o fuentes consultadas por documento) |
| `coincidencia_nombre` | aparece solo por nombre: posible homónimo, verificar |
| `no_consultada` | la consulta no se completó (`error` explica por qué) |
| `omitida` | no aplica o faltan datos (`motivo`) |

`nivel_riesgo`: MUY ALTO · ALTO · MEDIO · BAJO · NO CONCLUYENTE.

## Fuentes

| id | Fuente | Cómo se consulta | Requiere |
|---|---|---|---|
| ofac, onu, bid, fsf, dian | Listas de sanciones / DIAN | archivo descargado, índice local | nombre (y documento/NIT opcional) |
| bm | Banco Mundial (inhabilitados) | API JSON | nombre |
| pep | PEP Colombia (SIGEP, datos.gov.co) | API Socrata | nombre (documento opcional) |
| cia | Líderes mundiales (CIA) | JSON del sitio | nombre |
| icij | Offshore Leaks | CSV descargados | nombre |
| rama_judicial | Procesos judiciales | API pública | nombre |
| interpol | Noticias rojas / amarillas | API vía navegador | nombre |
| nsopw | Registro de ofensores sexuales EE. UU. | API vía navegador | nombre |
| contraloria | Antecedentes fiscales | navegador + reCAPTCHA + IA | tipo y número de documento |
| policia | Antecedentes judiciales | navegador + reCAPTCHA + IA | tipo y número de documento |
| inhabilidades | Inhabilidades Ley 1918 | navegador + reCAPTCHA + IA | documento + fecha de expedición |
| registraduria | Vigencia de la cédula | navegador (Firefox) + captcha + IA | cédula + fecha de expedición |
| procuraduria | Antecedentes disciplinarios | navegador + reCAPTCHA Enterprise (o la pregunta antigua, con IA) | tipo y número de documento |
| bdme | Deudores morosos del Estado | navegador + login + reCAPTCHA + IA | tipo y número de documento |

## Pruebas

```bash
python -m pytest                    # pruebas unitarias (sin red), segundos
python -m pytest -m live -v         # consultas reales a cada fuente (lentas)
```

Las pruebas en vivo de los portales por documento usan los datos de una persona real que
consiente la consulta, en variables de entorno: `CUMPLI_PRUEBA_NOMBRE`, `CUMPLI_PRUEBA_CEDULA`,
`CUMPLI_PRUEBA_FECHA_EXP` (DD/MM/AAAA). Sin ellas o sin las claves, esas pruebas se omiten
indicando qué falta.

Resultado de la última corrida en vivo (12-dic-2026, sin claves): **39 pruebas OK, 6 omitidas**
(consultas completas de los 6 portales con captcha) y 1 falla conocida: NSOPW no puede dar
"limpio" mientras los registros de Delaware, Massachusetts y Carolina del Sur sigan caídos del
lado de NSOPW (responden 507); con un nombre sin hallazgos sale "No se pudo consultar".

Limitación conocida de Rama Judicial: busca el nombre como frase, así que agregar un nombre de
más puede dar 0 resultados ("Jose Rodolfo Hernandez Suarez" → 0, "Rodolfo Hernandez Suarez" → 745).

## Estructura

```
cumplimiento/
  __main__.py        línea de comandos
  motor.py           orquestación: validación, caché, tiempos máximos, aislamiento, empresa + representantes
  resultado.py       estados, hallazgos y nivel de riesgo
  resumen.py         resumen ejecutivo (IA solo si hay coincidencias)
  fuentes/           una fuente por módulo, todas con consultar(datos) -> dict  (contrato en fuentes/base.py)
  descargas/         descarga y validación de listas (ofac, onu, bid, fsf, dian)
  documentos/        extracción de cédula, Cámara de Comercio y estados financieros
  captcha.py         2Captcha unificado
  navegador.py       Playwright y evidencias (capturas/PDF en datos/evidencias)
  llm.py             cliente OpenAI
  nombres.py         coincidencia de nombres por palabras
  veredicto.py       VEREDICTO: LIMPIO | HALLAZGO | INDETERMINADO
  texto.py           normalización de documento, fecha y datos
  ejecutor.py        corre una fuente en un subproceso aislado
```

Qué quedó fuera respecto a la aplicación web: login/registro, empresas y usuarios, wallet,
planes y pagos Wompi, SSO con el ERP, panel de administración, reportes HTML y plantillas/CSS/JS.
