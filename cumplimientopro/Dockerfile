# ── CumplimientoPRO — Dockerfile de produccion ──────────────────
FROM python:3.11-slim

# Dependencias del sistema para Playwright (Chromium)
RUN apt-get update && apt-get install -y --no-install-recommends \
    wget curl gnupg ca-certificates \
    libnss3 libnspr4 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 \
    libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 \
    libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2 \
    libxshmfence1 libx11-xcb1 libxfixes3 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencias Python
COPY web/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir playwright

# Instalar Chromium + Firefox para Playwright (bots de scraping)
# Firefox necesario para Registraduría (su WAF bloquea Chromium headless)
RUN playwright install chromium && playwright install-deps chromium \
    && playwright install firefox && playwright install-deps firefox

# Codigo fuente
COPY src/ /app/src/
COPY web/ /app/web/

# Bases de datos de listas restrictivas
COPY ["Bases BID/", "/app/Bases BID/"]
COPY ["Bases Banco Mundial/", "/app/Bases Banco Mundial/"]
COPY ["Bases DIAN/", "/app/Bases DIAN/"]
COPY ["Bases Europol/", "/app/Bases Europol/"]
COPY ["Bases FSF/", "/app/Bases FSF/"]
COPY ["Bases ONU/", "/app/Bases ONU/"]
COPY ["bases OFAC/", "/app/bases OFAC/"]

# Directorios necesarios
RUN mkdir -p /app/web/uploads /app/web/static/screenshots

# Variables de entorno (los secrets se inyectan vía docker-compose env_file, NUNCA aquí)
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# NOTA: pendiente migrar a USER non-root cuando ajustemos paths de Playwright
# (los browsers viven en /root/.cache/ms-playwright). Por ahora, root.

EXPOSE 5050
WORKDIR /app/web

# Gunicorn: 1 worker + 4 threads (t3.small = 2 vCPU, 1.9GB RAM — 1 worker evita OOM con ICIJ 700MB)
CMD ["gunicorn", "--bind", "0.0.0.0:5050", "--workers", "1", "--threads", "4", \
     "--timeout", "300", "--keep-alive", "5", "--access-logfile", "-", \
     "--error-logfile", "-", "app:app"]
