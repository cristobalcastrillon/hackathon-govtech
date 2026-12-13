# Video de la demo · Forseti

Este es el video de pitch y demo del reto: **«idealmente de 1 a 1,5 minutos»** y con **«el ciclo completo con datos: proveedor validado, rubro con tope, asignación, factura, recibido y la alerta»**.

Se hace con [Remotion](https://www.remotion.dev) sobre **capturas reales de la app**. Las capturas salen de una instancia de demostración que recorre ese ciclo con datos reales de SECOP II y una empresa ficticia.

| Archivo | Qué es |
|---|---|
| [GUION.md](GUION.md) | Guion de voz por escena para ElevenLabs, qué se ve en pantalla y de dónde sale cada cifra |
| [PROMPT_MAESTRO.md](PROMPT_MAESTRO.md) | Prompts para producir el video, grabar clips con Computer Use o Browser Use, y publicar |
| `escenario/servidor_video.py` | Instancia de demo: libro nuevo, ciclo completo y páginas en `127.0.0.1:5090` |
| `escenario/generar_voz.py` | Genera las 9 locuciones con la API de ElevenLabs (`ELEVENLABS_API_KEY` en el entorno, nunca en el repo) |
| `escenario/capturar.py` | Toma las capturas a 2x con Playwright y las deja en `remotion/public/capturas/` |
| `remotion/` | El video: `src/guion.ts` (texto, cámara y resaltados), escenas y componentes |

## Cómo se hace

Desde la raíz del repositorio, con el entorno de Python de la app:

```bash
python video/escenario/servidor_video.py /tmp/forseti-demo
```

Imprime los intentos frenados y `cadena: {'ok': True, ...}`. En otra terminal:

```bash
python video/escenario/capturar.py
```

```bash
cd video/remotion && npm install && npm run render
```

El MP4 queda en `video/remotion/salida/forseti.mp4`, a 1920×1080 y 30 fps. Para editar en vivo, use `npm run estudio`.

**La voz va aparte.** `ELEVENLABS_API_KEY=… python video/escenario/generar_voz.py`, o genere a mano un MP3 por escena en ElevenLabs con el texto de [GUION.md](GUION.md) y póngalos en `remotion/public/voz/` (`01-gancho.mp3` … `09-cierre.mp3`). Cada escena se ajusta sola a lo que dura su locución. Sin voz, el video sale con subtítulos y las duraciones del guion, como borrador. La música opcional va en `remotion/public/musica/fondo.mp3`.

**En una máquina sin Chrome para Remotion** (como la VM del equipo), se puede usar el Chromium de Playwright:

```bash
npm run render -- --browser-executable ~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell
```

## Qué es real y qué no

- **Real:**
  - el diagnóstico del sismo;
  - los 897 procesos de SECOP II;
  - el proceso de la Alcaldía de Toro (CO1.REQ.11228264);
  - los precios de referencia de la Tienda Virtual del Estado;
  - todas las reglas y controles, que son el código de la app.
- **Simulado y marcado:**
  - la validación DIAN del CUFE;
  - el escenario demo de cupos;
  - la empresa «Suministros Humanitarios del Pacífico SAS **(ficticia)**», con sus datos de RUES y SECOP;
  - los usuarios `*@*.demo`.
- **No hay datos personales** en las capturas.

**Nada de esto toca la instancia de producción** (puerto 5055): la demo arma su propio libro en una carpeta temporal.
