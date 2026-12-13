// Guion del video: lo que dice la voz, lo que se lee en pantalla y qué captura se muestra.
// Es la fuente de verdad: si cambia, actualice también ../GUION.md.
// Las coordenadas de cámara y resaltados están en píxeles CSS de cada captura (la imagen está a 2x).

export type Tono = "verde" | "rojo" | "ambar" | "azul";

export type Resalte = {
  desde: number; // fracción de la toma (0..1) en que aparece
  hasta?: number;
  x: number;
  y: number;
  w: number;
  h: number;
  etiqueta?: string;
  tono?: Tono;
};

export type Camara = { t: number; y: number; zoom?: number; x?: number };

export type Toma = {
  archivo: string;
  ancho: number; // ancho CSS de la captura
  alto: number;
  desde: number; // fracción de la escena
  hasta: number;
  camara: Camara[];
  resaltes?: Resalte[];
  url: string; // lo que se ve en la barra del navegador
  // Opcional: un clip grabado de la app (public/clips/…mp4, 1600 px de ancho) en lugar de la captura fija.
  // Con clip no hay cámara ni resaltados: el clip ya muestra el recorrido.
  clip?: string;
};

export type Escena = {
  id: string;
  tipo: "gancho" | "problema" | "pantalla" | "cierre";
  paso?: number; // índice en PASOS: qué parte del ciclo del reto se muestra
  kicker?: string;
  titulo: string;
  voz: string; // texto para ElevenLabs (números en palabras)
  subtitulo: string; // lo que se lee en pantalla
  segundos: number; // duración si todavía no hay voz grabada
  tomas?: Toma[];
};

// El ciclo que pide el reto: «proveedor validado, rubro con tope, asignación, factura, recibido y la alerta»
export const PASOS = ["Rubro con tope", "Proveedor validado", "Asignación", "Factura y alerta", "Recibido", "Libro mayor"];

export const ESCENAS: Escena[] = [
  {
    id: "01-gancho",
    tipo: "gancho",
    titulo: "Cada peso de la emergencia, donde se necesita",
    voz: "Diez de agosto de dos mil veintiséis. Un sismo golpea el Pacífico y el Eje Cafetero. La reconstrucción necesita cincuenta y ocho billones de pesos.",
    subtitulo: "10 de agosto de 2026. Un sismo golpea el Pacífico y el Eje Cafetero. La reconstrucción necesita $58,29 billones.",
    segundos: 8.5,
  },
  {
    id: "02-problema",
    tipo: "problema",
    titulo: "Hoy el control llega tarde",
    voz: "Pero cada entidad reporta por su lado, y el control llega cuando la plata ya salió. Forséti lo hace al revés: revisa antes de pagar.",
    subtitulo: "Pero cada entidad reporta por su lado, y el control llega cuando la plata ya salió. Forseti lo hace al revés: revisa antes de pagar.",
    segundos: 8.5,
  },
  {
    id: "03-topes",
    tipo: "pantalla",
    paso: 0,
    kicker: "Nación · Tablero del Estado",
    titulo: "Un solo registro, topes por rubro",
    voz: "Todos los aportes llegan a un solo registro, y un motor de lógica difusa reparte el presupuesto entre seis rubros según la urgencia. Ningún contrato pasa el tope de su rubro.",
    subtitulo: "Todos los aportes llegan a un solo registro, y un motor de lógica difusa reparte el presupuesto entre seis rubros según la urgencia. Ningún contrato pasa el tope de su rubro.",
    segundos: 11,
    tomas: [
      {
        archivo: "02_estado.jpg", ancho: 1320, alto: 1010, desde: 0, hasta: 0.55, url: "/nacion · Tablero del Estado",
        camara: [{ t: 0, y: 0, zoom: 1 }, { t: 0.45, y: 160, zoom: 1.08 }, { t: 1, y: 420, zoom: 1.12 }],
        resaltes: [
          { desde: 0.08, hasta: 0.5, x: 20, y: 220, w: 1280, h: 232, etiqueta: "$16,30 billones de 4 aportantes, en un solo libro", tono: "verde" },
          { desde: 0.55, x: 20, y: 545, w: 1280, h: 400, etiqueta: "Prioridad difusa: urgencia × lo que falta", tono: "ambar" },
        ],
      },
      {
        archivo: "03_cupos.jpg", ancho: 1312, alto: 592, desde: 0.55, hasta: 1, url: "/nacion/cupos · Topes por rubro",
        camara: [{ t: 0, y: 0, zoom: 1.05 }, { t: 1, y: 20, zoom: 1.16, x: 140 }],
        resaltes: [{ desde: 0.25, x: 687, y: 164, w: 327, h: 400, etiqueta: "Tope vigente, disponible y estado por rubro", tono: "verde" }],
      },
    ],
  },
  {
    id: "04-proveedor",
    tipo: "pantalla",
    paso: 1,
    kicker: "Proveedores · Proyectos con Match",
    titulo: "Proveedor validado antes de contratar",
    voz: "Cada empresa pasa por listas restrictivas, Cámara de Comercio, el Secop, y la capacidad financiera, y solo ve los procesos reales del sismo que le encajan.",
    subtitulo: "Cada empresa pasa por listas restrictivas, Cámara de Comercio, SECOP y capacidad financiera, y solo ve los procesos reales del sismo que le encajan.",
    segundos: 10,
    tomas: [
      {
        archivo: "04_match.jpg", ancho: 1320, alto: 870, desde: 0, hasta: 1, url: "/proveedores/macheo · Proyectos con Match",
        camara: [{ t: 0, y: 0, zoom: 1 }, { t: 0.5, y: 60, zoom: 1.04 }, { t: 1, y: 300, zoom: 1.1 }],
        resaltes: [
          { desde: 0.06, hasta: 0.55, x: 20, y: 110, w: 1280, h: 516, etiqueta: "RUES · capacidad financiera · SECOP II · listas restrictivas", tono: "verde" },
          { desde: 0.58, x: 324, y: 677, w: 976, h: 193, etiqueta: "Proceso real de SECOP II · Match 62/100, explicado", tono: "azul" },
        ],
      },
    ],
  },
  {
    id: "05-asignacion",
    tipo: "pantalla",
    paso: 2,
    kicker: "Gobierno territorial · Contratos y PMO",
    titulo: "Asignación dentro del cupo",
    voz: "La Alcaldía de Toro adjudica, y el cupo del rubro se reserva en ese instante. La empresa reporta su avance, y la Nación lo audita.",
    subtitulo: "La Alcaldía de Toro adjudica, y el cupo del rubro se reserva en ese instante. La empresa reporta su avance, y la Nación lo audita.",
    segundos: 9,
    tomas: [
      {
        archivo: "05_ejecucion.jpg", ancho: 1320, alto: 700, desde: 0, hasta: 0.5, url: "/gobierno/ejecucion · Contratos y PMO",
        camara: [{ t: 0, y: 60, zoom: 1.02 }, { t: 1, y: 140, zoom: 1.12 }],
        resaltes: [{ desde: 0.15, x: 40, y: 593, w: 1240, h: 50, etiqueta: "C-0001 · $100 M reservados del rubro Vivienda y Albergues", tono: "verde" }],
      },
      {
        archivo: "07_cronograma.jpg", ancho: 1280, alto: 450, desde: 0.5, hasta: 1, url: "/ejecucion#C-0001/cronograma",
        camara: [{ t: 0, y: 0, zoom: 1.05 }, { t: 1, y: 30, zoom: 1.15, x: 40 }],
        resaltes: [{ desde: 0.2, x: 20, y: 280, w: 1240, h: 140, etiqueta: "Hitos 20/40/40 · avance auditado por la Nación", tono: "azul" }],
      },
    ],
  },
  {
    id: "06-factura",
    tipo: "pantalla",
    paso: 3,
    kicker: "Contrato C-0001 · Facturas",
    titulo: "Cada factura, validada antes de pagar",
    voz: "Cada factura se valida contra la DIAN, el contrato y lo que el Estado ya pagó en la Tienda Virtual. Esta cobra carpas a casi el triple: salta la alerta y el pago se detiene. Y si la vuelven a presentar, queda bloqueada.",
    subtitulo: "Cada factura se valida contra la DIAN, el contrato y lo que el Estado ya pagó en la Tienda Virtual. Esta cobra carpas a casi el triple: salta la alerta y el pago se detiene. Y si la vuelven a presentar, queda bloqueada.",
    segundos: 15,
    tomas: [
      {
        archivo: "06_facturas.jpg", ancho: 1312, alto: 1855, desde: 0, hasta: 0.78, url: "/ejecucion#C-0001/facturas",
        camara: [{ t: 0, y: 360, zoom: 1 }, { t: 0.3, y: 380, zoom: 1.04 }, { t: 0.55, y: 560, zoom: 1.1 }, { t: 1, y: 640, zoom: 1.16, x: 30 }],
        resaltes: [
          { desde: 0.04, hasta: 0.36, x: 53, y: 470, w: 1238, h: 380, etiqueta: "DIAN simulada · RUES · contrato · avance · recibido", tono: "verde" },
          { desde: 0.36, x: 53, y: 644, w: 1238, h: 32, etiqueta: "Bloquea: precio frente a la Tienda Virtual del Estado", tono: "rojo" },
          { desde: 0.55, x: 53, y: 888, w: 1238, h: 52, etiqueta: "Carpa a $9.000.000 · mediana del Estado $3.177.668", tono: "rojo" },
        ],
      },
      {
        archivo: "11_integridad.jpg", ancho: 1312, alto: 964, desde: 0.78, hasta: 1, url: "/ejecucion · Integridad del libro",
        camara: [{ t: 0, y: 380, zoom: 1.05 }, { t: 1, y: 620, zoom: 1.12 }],
        resaltes: [{ desde: 0.15, x: 52, y: 734, w: 1240, h: 65, etiqueta: "FE-1001 otra vez: FACTURA_REPETIDA, bloqueada y en el libro", tono: "rojo" }],
      },
    ],
  },
  {
    id: "07-recibido",
    tipo: "pantalla",
    paso: 4,
    kicker: "Recibido y conciliación",
    titulo: "Se paga solo lo que se recibió",
    voz: "Solo se paga lo menor entre lo aprobado y lo recibido, y el recibido no lo firma quien adjudicó. Todo cuadra por rubro, por contrato y por factura.",
    subtitulo: "Solo se paga lo menor entre lo aprobado y lo recibido, y el recibido no lo firma quien adjudicó. Todo cuadra por rubro, por contrato y por factura.",
    segundos: 10,
    tomas: [
      {
        archivo: "09_recibido.jpg", ancho: 1280, alto: 640, desde: 0, hasta: 0.55, url: "/ejecucion#C-0001/recibido",
        camara: [{ t: 0, y: 100, zoom: 1.05 }, { t: 1, y: 200, zoom: 1.14 }],
        resaltes: [
          { desde: 0.1, hasta: 0.6, x: 20, y: 236, w: 1240, h: 108, etiqueta: "Aprobado 60 % · recibido 30 % → se paga hasta lo recibido", tono: "ambar" },
          { desde: 0.6, x: 20, y: 532, w: 1240, h: 56, etiqueta: "Firmó la Nación, no la alcaldía que adjudicó · ubicación a ~1 km", tono: "verde" },
        ],
      },
      {
        archivo: "10_conciliacion.jpg", ancho: 1312, alto: 889, desde: 0.55, hasta: 1, url: "/ejecucion · Conciliación",
        camara: [{ t: 0, y: 140, zoom: 1.04 }, { t: 1, y: 200, zoom: 1.12 }],
        resaltes: [{ desde: 0.15, x: 52, y: 278, w: 1240, h: 30, etiqueta: "Tope → asignado → contratado → facturado → recibido → pagado", tono: "verde" }],
      },
    ],
  },
  {
    id: "08-libro",
    tipo: "pantalla",
    paso: 5,
    kicker: "Libro mayor",
    titulo: "Nada se borra",
    voz: "Cada decisión queda en un libro encadenado con SHA doscientos cincuenta y seis, sin datos personales, que cualquiera puede verificar.",
    subtitulo: "Cada decisión queda en un libro encadenado con SHA-256, sin datos personales, que cualquiera puede verificar.",
    segundos: 8,
    tomas: [
      {
        archivo: "12_libro.jpg", ancho: 1320, alto: 820, desde: 0, hasta: 1, url: "/libro · Actividad",
        camara: [{ t: 0, y: 0, zoom: 1.02 }, { t: 1, y: 90, zoom: 1.12 }],
        resaltes: [
          { desde: 0.12, x: 40, y: 148, w: 210, h: 48, etiqueta: "Cadena íntegra: cada evento enlaza el anterior", tono: "verde" },
          { desde: 0.45, x: 40, y: 205, w: 1240, h: 140, etiqueta: "Prioridades, topes, proveedores, reservas, recibidos y giros", tono: "azul" },
        ],
      },
    ],
  },
  {
    id: "09-cierre",
    tipo: "cierre",
    titulo: "Forseti",
    voz: "Forséti. Cada peso de la emergencia, donde se necesita.",
    subtitulo: "Forseti. Cada peso de la emergencia, donde se necesita.",
    segundos: 6,
  },
];

export const FPS = 30;
export const PAUSA_TRAS_VOZ = 0.35; // segundos de aire después de cada locución
