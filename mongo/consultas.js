// =============================================================================================
// Marea Viva · Modelo de documentos (MongoDB Atlas, base de datos marea_viva)
// Se ejecuta por partes en mongosh:  mongosh "$MONGODB_URI/marea_viva"
// =============================================================================================

// --- 1. El validador rechaza un documento incorrecto ------------------------------------------
// Una barra sin grifos ni neveras y con 0 terminales: incumple el oneOf por tipo y el mínimo.
db.puntos_venta.insertOne({
  _id: "PV99", nombre: "Barra de prueba", tipo: "barra", zona_id: "Z01",
  terminales: 0, personal_turno: 2, productos: [{ producto_id: "P01", precio: 4.5 }], version: 1
})

// --- 2. Documentos de ejemplo, uno por tipo de punto de venta ----------------------------------
db.puntos_venta.find({ _id: { $in: ["PV01", "PV30", "PV51"] } })

// --- 3. Pipeline 1 · P3: afluencia media por zona en franjas de 15 minutos y pico del día -----
// Cada etapa se guarda en una variable para que el pipeline se lea entero en la shell.
var desde = ISODate("2027-07-10T16:00:00Z"), hasta = ISODate("2027-07-11T06:00:00Z")
var m = { $match: { ts: { $gte: desde, $lt: hasta } } }
var franja = { $dateTrunc: { date: "$ts", unit: "minute", binSize: 15 } }
var acc1 = { nombre: { $first: "$zona.nombre" }, aforo: { $first: "$zona.aforo_max" } }
var acc2 = { media: { $avg: "$ocupacion" }, maxima: { $max: "$ocupacion" } }
var g1 = { $group: { _id: { zona: "$zona.zona_id", franja: franja }, ...acc1, ...acc2 } }
var s = { $sort: { "_id.zona": 1, media: -1 } }
var acc3 = { zona: { $first: "$nombre" }, aforo_max: { $first: "$aforo" }, franjas: { $sum: 1 } }
var acc4 = { media_jornada: { $avg: "$media" }, franja_mas_llena: { $first: "$_id.franja" } }
var g2 = { $group: { _id: "$_id.zona", ...acc3, ...acc4, pico_del_dia: { $max: "$maxima" } } }
var pct = { $round: [{ $multiply: [100, { $divide: ["$pico_del_dia", "$aforo_max"] }] }, 0] }
var hora = { $dateToString: { date: "$franja_mas_llena", format: "%H:%M" } }
var p1 = { zona: 1, aforo_max: 1, franjas: 1, media_jornada: { $round: ["$media_jornada", 0] } }
var p = { $project: { ...p1, franja_mas_llena: hora, pico_del_dia: 1, pct_pico: pct } }
var fila = d => [d._id, d.zona, d.aforo_max, d.media_jornada, d.franja_mas_llena, d.pico_del_dia, d.pct_pico + " %"].join(" | ")
db.lecturas_aforo.aggregate([m, g1, s, g2, p, { $sort: { _id: 1 } }]).forEach(d => print(fila(d)))

// --- 4. Pipeline 2 · P5: zonas por encima del 90 % de su aforo «ahora» -------------------------
// Última lectura de cada zona en el último minuto.
var ahora = ISODate("2027-07-10T22:30:00Z")   // en producción: new Date()
var ultimo_min = { $match: { ts: { $gt: new Date(ahora.getTime() - 60 * 1000), $lte: ahora } } }
var orden = { $sort: { "zona.zona_id": 1, ts: -1 } }
var acc = { zona: { $first: "$zona.nombre" }, aforo_max: { $first: "$zona.aforo_max" } }
var ultima = { $group: { _id: "$zona.zona_id", ...acc, ocupacion: { $first: "$ocupacion" }, lectura: { $first: "$ts" } } }
var pct5 = { $round: [{ $multiply: [100, { $divide: ["$ocupacion", "$aforo_max"] }] }, 1] }
var alerta = [{ $set: { pct_aforo: pct5 } }, { $match: { pct_aforo: { $gt: 90 } } }, { $sort: { pct_aforo: -1 } }]
db.lecturas_aforo.aggregate([ultimo_min, orden, ultima, ...alerta])

// --- 5. Pipeline 3 · P1 (accesos): por dónde ha pasado la pulsera X, en orden -----------------
db.eventos_pulsera.aggregate([
  { $match: { pulsera_id: "MV-0004242", tipo: "entrada_zona" } },
  { $sort: { ts: 1 } },
  { $project: { _id: 0, ts: 1, zona_id: 1, lector_id: 1, tardio: 1 } }
])
