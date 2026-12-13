# Prompt maestro · video de Forseti

Este archivo trae tres prompts para copiar y pegar:

| Prompt | Para qué | Dónde se pega |
|---|---|---|
| **A** | Producir el video completo: voz, capturas o clips, render | Claude Code en la VM, o cualquier agente con terminal |
| **B** | Grabar clips reales de la app con el navegador | Claude con Computer Use, Claude in Chrome o Browser Use |
| **C** | Publicar en LinkedIn y X | Cualquier chat |

**La base ya está hecha.** El video sale de capturas reales de la app con Remotion, así que **el prompt B es opcional**: sirve para cambiar alguna captura fija por un clip con clics y escritura de verdad.

---

## A · Prompt maestro de producción

```text
Eres el productor del video de demo de Forseti (repo hackathon-govtech, carpeta video/).
Reto: «Gasto de la emergencia» · Hackathon GovTech · PNUD. Jurado: impacto 30 %, solución técnica 25 %,
innovación 20 %, viabilidad 15 %, pitch 10 %. El reto pide un video de 1 a 1,5 min con «el ciclo completo
con datos: proveedor validado, rubro con tope, asignación, factura, recibido y la alerta que salta cuando
algo no cuadra». La demo debe responder: «¿Cómo poner en una misma plataforma el gasto de la emergencia de
todos los actores, con reglas que se verifican antes de asignar recursos y no solo después?».

Lee primero video/README.md, video/GUION.md y video/remotion/src/guion.ts (la fuente de verdad).

1. Instancia de demo (nunca la de producción del puerto 5055):
   python video/escenario/servidor_video.py /tmp/forseti-demo
   Arma un libro nuevo con datos reales (diagnóstico del sismo y 897 procesos de SECOP II) y una empresa
   FICTICIA, y recorre el ciclo completo. Comprueba que imprime «cadena: {'ok': True …}», con el pago con
   sobrecosto frenado y la factura repetida bloqueada. Sirve en http://127.0.0.1:5090; el rol se cambia
   con ?como=nacion|gobierno|empresa.
2. Capturas: python video/escenario/capturar.py → video/remotion/public/capturas/*.jpg.
   Ábrelas y confirma que muestran lo que dice GUION.md. Si un recorte quedó corrido porque cambió la app,
   ajusta las coordenadas de capturar.py y las de cámara y resaltados de guion.ts (son píxeles CSS de la
   captura).
3. Voz: si hay ELEVENLABS_API_KEY en el entorno (nunca la imprimas ni la guardes en el repo), genera una
   locución por escena con el texto «voz» de guion.ts.
   - Modelo eleven_multilingual_v2, voice_settings {stability 0.5, similarity_boost 0.8, style 0.15,
     use_speaker_boost true, speed 1.05}, salida mp3_44100_128.
   - Guárdalas como video/remotion/public/voz/<id>.mp3, por ejemplo 01-gancho.mp3.
   - Si no hay clave, deja los archivos para que la persona los genere a mano con GUION.md.
4. Música opcional: video/remotion/public/musica/fondo.mp3, instrumental libre de derechos.
5. Render (Remotion 4):
   cd video/remotion && npm install && npm run render
   Remotion ajusta cada escena a su locución; el MP4 queda en salida/forseti.mp4, a 1920×1080 y 30 fps.
6. Control de calidad antes de entregar:
   - duración entre 60 y 90 s;
   - voz y subtítulos en sincronía;
   - ningún resaltado tapa la cifra que señala;
   - las cifras de pantalla coinciden con GUION.md;
   - en pantalla no aparecen datos personales reales, solo correos «.demo» y la empresa marcada «(ficticia)».
   Revisa al menos un fotograma por escena con: npx remotion still src/index.ts Forseti f.png --frame=N

Reglas: no inventes cifras ni fuentes; lo simulado (DIAN, escenario demo, empresa) va marcado como tal.
No subas el MP4 ni las voces al repo si pesan más de 20 MB. No toques la app de producción.
```

---

## B · Grabar clips reales con Computer Use, Claude in Chrome o Browser Use

```text
Vas a grabar clips de pantalla de la app Forseti para un video de 85 s. La app corre en
http://127.0.0.1:5090 (instancia de demostración con datos de prueba: no es producción, puedes hacer clic
en todo). Nunca escribas datos personales reales: usa solo lo que ya está en pantalla o lo que te doy aquí.

Preparación
- Navegador en modo oscuro, ventana de 1600×900 (o 1920×1080 con zoom al 100 %), sin extensiones ni
  marcadores visibles. Oculta el cursor del sistema si la grabadora lo permite; si no, muévelo despacio.
- Grabadora: la de Computer Use o Browser Use, o OBS / QuickTime. 30 fps, MP4 H.264, solo la ventana del
  navegador.
- Cada clip dura 6–12 s, empieza 1 s antes de la acción y termina 1 s después de que aparece el
  resultado. Movimientos lentos y deliberados: pausa de 0,8 s antes de cada clic y desplazamiento suave
  (unos 300 px por segundo).

Clips (nombre del archivo → qué hacer)
1. clip-03-topes.mp4 — Abre /estado?como=nacion. Espera a que carguen las cifras. Desplázate despacio hasta
   «2 · Prioridades del presupuesto» y pasa el cursor por el rubro 1. Luego abre «Topes por rubro» y
   muestra la tabla «Rubros: tope vigente y propuesta del motor difuso».
2. clip-04-match.mp4 — Abre /macheo?como=empresa. Muestra «Validación de su empresa» (RUES, capacidad
   financiera, SECOP II, listas) y baja hasta el proyecto con su anillo de Match. Haz clic en «Por qué hace
   Match» y espera a que se abra el detalle.
3. clip-05-contrato.mp4 — Abre /ejecucion?como=gobierno. En «Contratos», clic en «Abrir» de C-0001. Recorre
   las pestañas Resumen → Cronograma con 1,5 s en cada una.
4. clip-06-factura.mp4 — En el contrato C-0001, pestaña «Facturas». En «Facturas validadas» elige la
   factura FE-1002.xml y desplázate hasta la revisión R-0002: se ve «Sobrecosto: bloqueado», el control
   «Precio frente a la Tienda Virtual: Bloquea» y la fila de la carpa con su gráfico de control. Detente
   2 s sobre la fila de la carpa ($9.000.000 frente a $3.177.668).
5. clip-06b-repetida.mp4 — Abre /ejecucion?como=nacion y baja hasta «Integridad del libro» →
   «Intentos bloqueados». Detente en la fila «Factura ya presentada».
6. clip-07-recibido.mp4 — Contrato C-0001, pestaña «Recibido»: muestra las cifras (aprobado 60 %,
   recibido 30 %) y baja hasta «Constancias en el libro».
7. clip-08-libro.mp4 — Abre /libro: se ve «Cadena íntegra». Baja hasta la tabla de rubros frente a SECOP II.
8. (Opcional) clip-verificar.mp4 — Antes de grabar, en el contrato C-0001, pestaña «Documentos»,
   descarga FE-1001.xml. Luego, en /ejecucion, sección «Verificar una factura», elige ese archivo en
   «Archivo de la factura» y pulsa «Verificar en el libro»: la huella se calcula en el navegador (el
   archivo no se sube) y la respuesta dice en qué contrato está y cuánto se pagó con ella.

Al terminar
- Guarda los MP4 en video/remotion/public/clips/.
- En video/remotion/src/guion.ts, en la toma que corresponda, agrega clip: "clip-06-factura.mp4"
  (el resto de la toma se ignora).
- Si un clip no muestra lo descrito (otro dato, un error, la página vacía), no lo uses: anótalo y avísame.
```

**Por qué hay dos caminos.** Las capturas fijas con cámara y resaltados (lo que ya renderiza Remotion) se leen mejor en pantalla chica y no dependen de que una grabación salga perfecta. Los clips reales prueban que la app funciona de verdad. La mejor mezcla es clips en la escena 6 (la factura) y capturas fijas en el resto.

---

## C · Publicación en LinkedIn y X

```text
Escribe dos publicaciones en español para presentar Forseti, nuestra solución al reto «Gasto de la
emergencia» de la Hackathon GovTech del PNUD. Adjuntaremos el video de 85 s.
Hechos (no agregues otros):
- Escenario: el sismo del 10 de agosto de 2026; $58,29 billones de necesidad; 84 % de los contratos del
  sismo fueron directos.
- Forseti revisa el gasto ANTES de pagar.
- Un motor de lógica difusa pone topes por rubro.
- Debida diligencia del proveedor: listas restrictivas, RUES, SECOP II y capacidad financiera.
- Cada factura se valida contra la DIAN (simulada en el prototipo), el contrato y los precios que el Estado
  ya pagó en la Tienda Virtual (llevados a valor presente con el IPC).
- Solo se paga lo menor entre lo aprobado y lo recibido.
- Todo queda en un libro encadenado con SHA-256, sin datos personales.
- Datos reales: SECOP II (897 procesos del sismo), RUES y Tienda Virtual del Estado.
- Repositorio: github.com/cristobalcastrillon/hackathon-govtech
LinkedIn: 120–180 palabras. Gancho en la primera línea, problema → solución → qué la hace distinta →
invitación a ver el video. Tono sobrio, de servicio público, sin emojis de más (máx. 2).
Hashtags: #GovTech #PNUD #DatosAbiertos #Transparencia #ColombiaCompraEficiente.
X: máximo 270 caracteres, con el enlace al repo y 2 hashtags.
```
