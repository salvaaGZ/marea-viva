// =============================================================================================
// Marea Viva · Índice { pulsera_id: 1, ts: 1 } en eventos_pulsera, justificado con explain
// La pregunta P1 (reclamaciones) busca todos los eventos de UNA pulsera en orden de tiempo.
// =============================================================================================

// Antes: sin índice, MongoDB recorre la colección entera (COLLSCAN) y ordena en memoria.
db.eventos_pulsera.dropIndexes()
const antes = db.eventos_pulsera.find({ pulsera_id: "MV-0004242" }).sort({ ts: 1 }).explain("executionStats")
;({ plan: antes.queryPlanner.winningPlan.stage ?? antes.queryPlanner.winningPlan.queryPlan.stage,
    devueltos: antes.executionStats.nReturned,
    documentos_examinados: antes.executionStats.totalDocsExamined,
    claves_examinadas: antes.executionStats.totalKeysExamined,
    ms: antes.executionStats.executionTimeMillis })

// El índice compuesto: igualdad en pulsera_id y, dentro de ella, orden por ts (regla ESR).
db.eventos_pulsera.createIndex({ pulsera_id: 1, ts: 1 }, { name: "ix_pulsera_ts" })

// Después: IXSCAN, solo se leen los documentos de esa pulsera y ya salen ordenados.
const despues = db.eventos_pulsera.find({ pulsera_id: "MV-0004242" }).sort({ ts: 1 }).explain("executionStats")
;({ plan: JSON.stringify(despues.queryPlanner.winningPlan).match(/"stage":"(\w+)"/g).join(" > "),
    devueltos: despues.executionStats.nReturned,
    documentos_examinados: despues.executionStats.totalDocsExamined,
    claves_examinadas: despues.executionStats.totalKeysExamined,
    ms: despues.executionStats.executionTimeMillis })
