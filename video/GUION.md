# Guion del video · Forseti

**Duración:** ~85 s, dentro de lo que pide el reto: «Un video con el pitch y la demo, idealmente de 1 a 1,5 minutos».

**Lo que debe mostrar**, según el reto: «el ciclo completo con datos: proveedor validado, rubro con tope, asignación, factura, recibido y la alerta que salta cuando algo no cuadra».

**Fuente de verdad:** el texto de cada escena vive en [`remotion/src/guion.ts`](remotion/src/guion.ts). Si cambia allá, cambie aquí también.

---

## Voz en ElevenLabs

1. **Modelo:** *Eleven Multilingual v2*. Es el que mejor lee español con números y siglas. Si prefiere más expresividad, *Eleven v3*.
2. **Voz:** narrador latinoamericano, cálido y seguro, de documental institucional. Debe sonar como un servicio público, no como publicidad. Sirve una voz de la biblioteca filtrada por *Spanish · Latin American · Narrative*; elija una de acento neutro o colombiano.
3. **Ajustes de la voz:**

   | Ajuste | Valor |
   |---|---|
   | Stability | 0,50 |
   | Similarity | 0,80 |
   | Style | 0,15 |
   | Speaker boost | activado |
   | Speed | 1,12 (así el video queda en ~85 s) |

4. **Con la API:** `ELEVENLABS_API_KEY=… python video/escenario/generar_voz.py` genera las 9 de una vez (`--solo 04-proveedor` para rehacer una sola; `--voz <voice_id>` o `ELEVENLABS_VOICE_ID` para cambiar de voz). La clave solo necesita permiso de *Text to Speech*. La voz por defecto es una prediseñada de narración que habla español con el modelo multilingüe; si tiene una latinoamericana en su biblioteca, úsela con `--voz`.
   - La voz escribe «Forséti» y «el Secop» para que se pronuncien bien. En pantalla siguen como «Forseti» y «SECOP».
5. **A mano, una locución por escena.** Genere cada bloque de abajo por separado, con el texto de la columna «Voz» tal cual: los números ya están escritos en palabras para que se lean bien. Descárguelos en MP3 con estos nombres exactos:

   ```
   video/remotion/public/voz/01-gancho.mp3
   video/remotion/public/voz/02-problema.mp3
   …
   video/remotion/public/voz/09-cierre.mp3
   ```

   Remotion mide cada archivo y ajusta la duración de su escena. Si una toma queda corta o larga, no hay que tocar código.
6. **Música (opcional):** una pista instrumental suave, tipo *ambient corporate* o *hopeful documentary*, de 90 s o más. Puede salir de ElevenLabs Music o de una biblioteca libre de derechos. Guárdela en `video/remotion/public/musica/fondo.mp3`. Se mezcla al 12 % con entrada y salida suaves.

**Si prefiere un solo audio:** pegue todos los textos seguidos, separando cada escena con `<break time="0.6s" />`. Después córtelo en 9 archivos con su editor, o use la API *text-to-speech with timestamps* y corte en las pausas.

---

## Escenas

| # | Tiempo aprox. | Voz (texto para ElevenLabs) | En pantalla (capturas reales de la app) |
|---|---|---|---|
| 1 | 0:00–0:08 | Diez de agosto de dos mil veintiséis. Un sismo golpea el Pacífico y el Eje Cafetero. La reconstrucción necesita cincuenta y ocho billones de pesos. | Fecha y magnitud (7,4 Mw) sobre el mapa de la portada. El contador sube hasta **$58,29 billones**. Aparecen tres cifras del reto: 16 departamentos, 84 % de contratación directa, +$1 billón privado por fuera de los registros. |
| 2 | 0:08–0:16 | Pero cada entidad reporta por su lado, y el control llega cuando la plata ya salió. Forséti lo hace al revés: revisa antes de pagar. | Dos líneas de tiempo. **Hoy:** asignar → contratar → pagar → auditar, y se tacha. **Con Forseti:** topes → asignar → validar → pagar. Cierra con «Revisar **antes** de pagar». |
| 3 | 0:16–0:27 | Todos los aportes llegan a un solo registro, y un motor de lógica difusa reparte el presupuesto entre seis rubros según la urgencia. Ningún contrato pasa el tope de su rubro. | **Paso 1: Rubro con tope.** Tablero del Estado ($16,30 billones de 4 aportantes, prioridades difusas). Luego Topes por rubro, con la columna del tope vigente resaltada. |
| 4 | 0:27–0:37 | Cada empresa pasa por listas restrictivas, Cámara de Comercio, el Secop, y la capacidad financiera, y solo ve los procesos reales del sismo que le encajan. | **Paso 2: Proveedor validado.** Proyectos con Match de la empresa (ficticia): RUES, capacidad financiera, SECOP II y listas. Después, un proceso real de SECOP II con Match 62/100. |
| 5 | 0:37–0:46 | La Alcaldía de Toro adjudica, y el cupo del rubro se reserva en ese instante. La empresa reporta su avance, y la Nación lo audita. | **Paso 3: Asignación.** Contrato C-0001 por $100 M, sobre el proceso real CO1.REQ.11228264 de la Alcaldía de Toro. Cronograma con hitos 20/40/40 auditados. |
| 6 | 0:46–1:01 | Cada factura se valida contra la DIAN, el contrato y lo que el Estado ya pagó en la Tienda Virtual. Esta cobra carpas a casi el triple: salta la alerta y el pago se detiene. Y si la vuelven a presentar, queda bloqueada. | **Paso 4: Factura y alerta.** Los controles de la factura FE-1002. Se resalta en rojo «Precio frente a la Tienda Virtual: bloquea» y la carpa a $9.000.000 frente a una mediana de $3.177.668 (2,8 veces). Luego Integridad del libro: FE-1001 presentada otra vez, **FACTURA_REPETIDA**, bloqueada y registrada. |
| 7 | 1:01–1:11 | Solo se paga lo menor entre lo aprobado y lo recibido, y el recibido no lo firma quien adjudicó. Todo cuadra por rubro, por contrato y por factura. | **Paso 5: Recibido.** Constancia de recibido: aprobado 60 %, recibido 30 %, pagado 26,2 %. La firmó la Nación, no la alcaldía, con la ubicación redondeada a ~1 km. Luego la conciliación por rubro, de tope a pagado. |
| 8 | 1:11–1:19 | Cada decisión queda en un libro encadenado con SHA doscientos cincuenta y seis, sin datos personales, que cualquiera puede verificar. | **Paso 6: Libro mayor.** Pantalla de Actividad con la cadena íntegra y los eventos por tipo (prioridades, topes, proveedores, reservas, recibidos y giros). |
| 9 | 1:19–1:25 | Forséti. Cada peso de la emergencia, donde se necesita. | Logo animado y lema. Debajo: datos reales (SECOP II, RUES, Tienda Virtual del Estado, IPC del Banco Mundial), lo simulado (DIAN; la empresa es ficticia) y el enlace del repositorio. |

---

## Cifras que se dicen o se muestran, y de dónde salen

| Cifra | Fuente |
|---|---|
| $58,29 billones de necesidad · 16 departamentos · 84 % de contratos directos · +$1 billón privado | Página del reto «Gasto de la emergencia», Hackathon GovTech. La de $58,29 billones también está en `data/diagnostico_actual_sismo_2026.json`. |
| 7,4 Mw, epicentro en San José del Palmar (Chocó) | `data/diagnostico_actual_sismo_2026.json` (también lo muestra «Topes por rubro»). |
| $16,30 billones, 6 rubros, prioridades | El libro con el diagnóstico y el escenario demo (`data/demo/cupos_escenario_demo.json`, marcado `simulado`). |
| Proceso CO1.REQ.11228264 (Toro, $100 M) | SECOP II real (`data/demo/secop_procesos_sismo.json`, dataset `p6dx-8zbt`). |
| Carpa a $9.000.000 frente a una mediana de $3.177.668 | La factura de prueba con sobrecosto de la DIAN simulada, comparada con las órdenes reales de la Tienda Virtual (`data/demo/precios_referencia_tvec.json`). |
| La empresa «Suministros Humanitarios del Pacífico SAS» | **Ficticia**, como dice su nombre en pantalla. Sus datos de RUES y SECOP son inventados para la demo (`video/escenario/servidor_video.py`). |
