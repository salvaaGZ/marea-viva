// =============================================================================================
// Marea Viva · Índice { pulsera_id: 1, ts: 1 } en eventos_pulsera, justificado con explain
// La pregunta P1 (reclamaciones) busca todos los eventos de UNA pulsera en orden de tiempo.
// Medido en Atlas (373 619 eventos): antes SORT > COLLSCAN, 373 619 documentos examinados, 407 ms;
// después FETCH > IXSCAN, 41 claves y 41 documentos, 2 ms.
// =============================================================================================
var etapas = e => JSON.stringify(e.queryPlanner.winningPlan).match(/"stage":"\w+"/g).join(" > ")
var pick = s => ({ devueltos: s.nReturned, docs: s.totalDocsExamined, claves: s.totalKeysExamined, ms: s.executionTimeMillis })
var resumen = e => ({ plan: etapas(e), ...pick(e.executionStats) })
var q = { pulsera_id: "MV-0004242" }   // P1: eventos de una pulsera, en orden de tiempo

// Antes: solo el índice de _id; MongoDB recorre la colección entera y ordena en memoria.
db.eventos_pulsera.getIndexes().map(i => i.name)
resumen(db.eventos_pulsera.find(q).sort({ ts: 1 }).explain("executionStats"))   // antes

// Índice compuesto: igualdad en pulsera_id y, dentro de ella, orden por ts (regla ESR).
db.eventos_pulsera.createIndex({ pulsera_id: 1, ts: 1 }, { name: "ix_pulsera_ts" })

// Después: IXSCAN, solo se leen los documentos de esa pulsera y ya salen ordenados (sin SORT).
resumen(db.eventos_pulsera.find(q).sort({ ts: 1 }).explain("executionStats"))   // después
