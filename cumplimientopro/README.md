# CumplimientoPRO

Plataforma SaaS de **debida diligencia, antecedentes y cumplimiento LAFT/AML** para empresas colombianas.
Consulta en tiempo real, directamente en fuentes oficiales, a clientes, proveedores y contrapartes para tomar decisiones transparentes en selección de proveedores, negociación con clientes, estudios de crédito y cumplimiento legal.

> 📖 **¿Vas a usar la plataforma?** Lee la **[Guía de uso completa](docs/GUIA-DE-USO.md)** — cubre desde instalación hasta administración avanzada.

---

## ✨ Funcionalidades

- 🔍 **Consultas en tiempo real** a Contraloría, Procuraduría, Policía Nacional, Inhabilidades, RUES, Rama Judicial (BDME), DIAN, Registraduría y Fiscalía.
- 🌎 **Listas internacionales:** OFAC/SDN, ONU, UE, UK HMT, Interpol, FBI, ICIJ Offshore Leaks, Banco Mundial debarred, CIA World Leaders/PEPs, Adverse Media.
- 🤖 **Análisis con IA** (Google Gemini 2.5 Flash) — resumen ejecutivo y semáforo de riesgo.
- 📄 **Extracción automática** de representantes legales desde certificados de Cámara de Comercio (PDF).
- 📊 **Análisis financiero** automatizado de estados financieros.
- 💳 **Wallet + Wompi** — gestión de planes, créditos adicionales y pasarela de pagos.
- 📑 **Reportes descargables** con evidencia y capturas de pantalla.

---

## 🚀 Setup local

### 1. Requisitos
- Docker + Docker Compose
- Una API key de [Google AI Studio](https://aistudio.google.com/app/apikey) (Gemini)
- Una API key de [2Captcha](https://2captcha.com/) (resolución automática de captchas)
- (Opcional) Una API key del Banco Mundial

### 2. Clonar y configurar

```bash
git clone git@github.com:dacal1103/CumplimientoPro.git
cd CumplimientoPro
cp .env.example .env
# editar .env con tus credenciales reales
```

### 3. Levantar la app

```bash
docker compose up -d --build
```

La app queda disponible en `http://localhost:5050`.

### 4. Crear el primer usuario admin

```bash
docker exec -it cumplimiento-pro python web/scripts/crear_admin.py
```

---

## 🗂️ Estructura del repo

```
.
├── docker-compose.yml         # Orquestación de contenedores
├── Dockerfile                 # Imagen Python + Playwright
├── .env.example               # Plantilla de variables de entorno
├── src/                       # Bots de scraping (uno por fuente)
│   ├── contraloria_bot.py
│   ├── procuraduria_bot.py
│   ├── policia_bot.py
│   ├── inhabilidades_policia_bot.py
│   ├── registraduria_bot.py
│   ├── rama_judicial_bot.py
│   ├── buscar_bdme.py
│   ├── buscar_icij.py
│   ├── buscar_bm.py
│   ├── buscar_nsopw.py
│   └── captcha_utils.py
└── web/                       # Flask app
    ├── app.py                 # Rutas y endpoints
    ├── extractor.py           # Extracción de PDFs con Gemini
    ├── buscadores.py          # Orquestación de bots
    ├── db.py                  # SQLite
    ├── templates/             # Jinja2 (landing, index, admin, wallet, etc.)
    └── static/                # CSS/JS
```

---

## 🔐 Seguridad

- Las API keys **NUNCA** se commitean. Viven en `.env` (ignorado por git).
- El archivo `.env.example` documenta qué variables existen sin exponer valores.
- Si una key se filtra accidentalmente, Google/2Captcha/etc. revocan acceso automáticamente. Rota las claves en cada proveedor.

---

## 📜 Licencia

Propietario. Todos los derechos reservados © 2026 CumplimientoPRO.
