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
db.lecturas_aforo.aggregate([
  { $match: { ts: { $gte: ISODate("2027-07-10T16:00:00Z"), $lt: ISODate("2027-07-11T06:00:00Z") } } },
  { $group: {
      _id: { zona: "$zona.zona_id", franja: { $dateTrunc: { date: "$ts", unit: "minute", binSize: 15 } } },
      nombre: { $first: "$zona.nombre" }, aforo: { $first: "$zona.aforo_max" },
      media: { $avg: "$ocupacion" }, maxima: { $max: "$ocupacion" } } },
  { $sort: { "_id.zona": 1, media: -1 } },
  { $group: {
      _id: "$_id.zona", zona: { $first: "$nombre" }, aforo_max: { $first: "$aforo" },
      franjas: { $sum: 1 }, media_jornada: { $avg: "$media" },
      franja_mas_llena: { $first: "$_id.franja" }, media_franja_mas_llena: { $first: "$media" },
      pico_del_dia: { $max: "$maxima" } } },
  { $project: { zona: 1, aforo_max: 1, franjas: 1, media_jornada: { $round: ["$media_jornada", 0] },
      franja_mas_llena: { $dateToString: { date: "$franja_mas_llena", format: "%H:%M" } },
      media_franja_mas_llena: { $round: ["$media_franja_mas_llena", 0] }, pico_del_dia: 1,
      pct_pico: { $round: [{ $multiply: [100, { $divide: ["$pico_del_dia", "$aforo_max"] }] }, 0] } } },
  { $sort: { _id: 1 } }
])

// --- 4. Pipeline 2 · P5: zonas por encima del 90 % de su aforo «ahora» -------------------------
// Última lectura de cada zona en el último minuto; en producción «ahora» es new Date().
const ahora = ISODate("2027-07-10T22:30:00Z")
db.lecturas_aforo.aggregate([
  { $match: { ts: { $gt: new Date(ahora.getTime() - 60 * 1000), $lte: ahora } } },
  { $sort: { "zona.zona_id": 1, ts: -1 } },
  { $group: { _id: "$zona.zona_id", zona: { $first: "$zona.nombre" }, aforo_max: { $first: "$zona.aforo_max" },
              ocupacion: { $first: "$ocupacion" }, lectura: { $first: "$ts" } } },
  { $set: { pct_aforo: { $round: [{ $multiply: [100, { $divide: ["$ocupacion", "$aforo_max"] }] }, 1] } } },
  { $match: { pct_aforo: { $gt: 90 } } },
  { $sort: { pct_aforo: -1 } }
])

// --- 5. Pipeline 3 · P1 (accesos): por dónde ha pasado la pulsera X, en orden -----------------
db.eventos_pulsera.aggregate([
  { $match: { pulsera_id: "MV-0004242", tipo: "entrada_zona" } },
  { $sort: { ts: 1 } },
  { $project: { _id: 0, ts: 1, zona_id: 1, lector_id: 1, tardio: 1 } }
])
