#!/usr/bin/env python3
"""Carga la parte de documentos de Marea Viva en MongoDB Atlas (base de datos marea_viva).

Colecciones:
  puntos_venta     configuración de cada punto de venta (estructura distinta por tipo), con el
                   validador $jsonSchema de mongo/validador_puntos_venta.json
  eventos_pulsera  un documento por evento de lector (entrada, salida, pago), desde silver
  lecturas_aforo   colección de series temporales: una lectura de sensor cada 30 s por zona,
                   con la zona y su aforo como metadatos

El índice { pulsera_id: 1, ts: 1 } NO se crea aquí: se crea en mongo/03_indice.js después de
medir la consulta sin él (explain antes y después).

Requisitos: haber ejecutado prototipo.py (crea lago/) y tener MONGODB_URI en .env.
Uso:  python cargas/cargar_mongo.py
"""
import json
import os
import sys
import time
from pathlib import Path

from deltalake import DeltaTable
from dotenv import load_dotenv
from pymongo import MongoClient

RAIZ = Path(__file__).resolve().parents[1]
LOTE = 5000


def main():
    load_dotenv(RAIZ / ".env")
    uri = os.environ.get("MONGODB_URI")
    if not uri:
        sys.exit("Falta MONGODB_URI en .env (cadena de conexión de Atlas). Ver .env.example")
    db = MongoClient(uri)["marea_viva"]
    for c in ["puntos_venta", "eventos_pulsera", "lecturas_aforo"]:
        db.drop_collection(c)

    t = time.time()
    validador = json.load(open(RAIZ / "mongo" / "validador_puntos_venta.json", encoding="utf-8"))
    db.create_collection("puntos_venta", validator=validador, validationLevel="strict", validationAction="error")
    docs = [json.loads(l) for l in open(RAIZ / "datos" / "config_puntos_venta.jsonl", encoding="utf-8")]
    db.puntos_venta.insert_many(docs)
    print(f"  puntos_venta     {db.puntos_venta.count_documents({}):>8} documentos  {time.time() - t:5.1f} s")

    t = time.time()
    eventos = DeltaTable(str(RAIZ / "lago" / "silver" / "eventos_pulsera")).to_pyarrow_table(
        columns=["evento_id", "pulsera_id", "tipo", "zona_id", "lector_id", "ts", "punto_venta_id", "importe",
                 "version_firmware", "tardio"])
    lote = []
    for fila in eventos.to_pylist():
        doc = {"_id": fila["evento_id"], "pulsera_id": fila["pulsera_id"], "tipo": fila["tipo"],
               "zona_id": fila["zona_id"], "lector_id": fila["lector_id"], "ts": fila["ts"],
               "firmware": fila["version_firmware"]}
        if fila["punto_venta_id"]:
            doc["pago"] = {"punto_venta_id": fila["punto_venta_id"], "importe": float(fila["importe"])}
        if fila["tardio"]:
            doc["tardio"] = True
        lote.append(doc)
        if len(lote) == LOTE:
            db.eventos_pulsera.insert_many(lote, ordered=False)
            lote = []
    if lote:
        db.eventos_pulsera.insert_many(lote, ordered=False)
    print(f"  eventos_pulsera  {db.eventos_pulsera.estimated_document_count():>8} documentos  {time.time() - t:5.1f} s")

    t = time.time()
    db.create_collection("lecturas_aforo", timeseries={"timeField": "ts", "metaField": "zona", "granularity": "seconds"})
    aforo = {z["zona_id"]: z for z in DeltaTable(str(RAIZ / "lago" / "silver" / "zonas")).to_pyarrow_table().to_pylist()}
    lecturas = DeltaTable(str(RAIZ / "lago" / "silver" / "lecturas_aforo")).to_pyarrow_table(
        columns=["lectura_id", "zona_id", "sensor_id", "ts", "ocupacion"]).to_pylist()
    docs = [{"ts": l["ts"], "zona": {"zona_id": l["zona_id"], "nombre": aforo[l["zona_id"]]["nombre"],
                                     "aforo_max": aforo[l["zona_id"]]["aforo_max"]},
             "sensor_id": l["sensor_id"], "lectura_id": l["lectura_id"], "ocupacion": l["ocupacion"]} for l in lecturas]
    for i in range(0, len(docs), LOTE):
        db.lecturas_aforo.insert_many(docs[i:i + LOTE], ordered=False)
    print(f"  lecturas_aforo   {db.lecturas_aforo.count_documents({}):>8} documentos  {time.time() - t:5.1f} s")
    print("Carga terminada.")


if __name__ == "__main__":
    main()
