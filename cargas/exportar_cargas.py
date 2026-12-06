#!/usr/bin/env python3
"""Prepara los ficheros de carga para hacerla desde DBeaver (Neon) y Compass (Atlas), sin cadenas de conexión.

Lee las tablas de silver del lago y escribe en datos/carga/:
  neon/carga.sql            @include de los ficheros de cada tabla, en orden de claves ajenas
  neon/NN_<tabla>.sql       INSERT de 1 000 filas por sentencia, en el esquema de trabajo de la conexión
  mongo/puntos_venta.json   un documento por línea (Extended JSON)
  mongo/eventos_pulsera.json
  mongo/lecturas_aforo.json

Es la alternativa a cargas/cargar_neon.py y cargas/cargar_mongo.py cuando no se quiere guardar la
cadena de conexión en un .env: DBeaver y Compass usan su conexión ya guardada.
Uso:  python prototipo.py && python cargas/exportar_cargas.py
"""
import datetime as dt
import decimal
import json
from pathlib import Path

import duckdb
from deltalake import DeltaTable

RAIZ = Path(__file__).resolve().parents[1]
SALIDA = RAIZ / "datos" / "carga"
PRECIO_ENTRADA = {"abono": 95, "dia": 55, "vip": 180}
FILAS_POR_INSERT = 1000


def literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool):
        return str(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return f"'{v.isoformat(sep=' ') if isinstance(v, dt.datetime) else v.isoformat()}'"
    return "'" + str(v).replace("'", "''") + "'"


def main():
    con = duckdb.connect()
    for t in ["zonas", "puntos_venta", "productos", "pulseras", "recargas", "ventas", "lineas_venta",
              "devoluciones", "eventos_pulsera", "lecturas_aforo"]:
        ficheros = ", ".join(f"'{f}'" for f in DeltaTable(str(RAIZ / "lago" / "silver" / t)).file_uris())
        con.sql(f"CREATE VIEW {t} AS SELECT * FROM read_parquet([{ficheros}], hive_partitioning = true, union_by_name = true)")
    datos = RAIZ / "datos"
    consultas = {
        "zona": "SELECT zona_id, nombre, tipo, aforo_max FROM zonas ORDER BY 1",
        "punto_venta": "SELECT punto_venta_id, nombre, tipo, zona_id FROM puntos_venta ORDER BY 1",
        "producto": "SELECT producto_id, nombre, categoria, precio FROM productos ORDER BY 1",
        "stock_pv": f"SELECT punto_venta_id, producto_id, unidades_cierre FROM '{datos / 'stock.csv'}' ORDER BY 1, 2",
        "asistente": f"""SELECT asistente_id::INT, nombre, nullif(email, ''), fecha_nacimiento::DATE
                         FROM read_csv('{datos / 'asistentes.csv'}', all_varchar = true) ORDER BY 1""",
        "entrada": f"""SELECT asistente_id::INT, asistente_id::INT, tipo_entrada,
                              CASE tipo_entrada {' '.join(f"WHEN '{k}' THEN {v}" for k, v in PRECIO_ENTRADA.items())} END
                       FROM read_csv('{datos / 'asistentes.csv'}', all_varchar = true) ORDER BY 1""",
        "pulsera": """
            WITH mov AS (SELECT pulsera_id, importe AS m FROM recargas
                         UNION ALL SELECT pulsera_id, -importe_total FROM ventas
                         UNION ALL SELECT pulsera_id, -(importe + comision) FROM devoluciones)
            SELECT p.pulsera_id, p.asistente_id, p.fecha_activacion, round(coalesce(sum(m.m), 0), 2),
                   CASE WHEN p.pulsera_id IN (SELECT pulsera_id FROM devoluciones) THEN 'devuelta' ELSE 'activa' END
            FROM pulseras p LEFT JOIN mov m USING (pulsera_id)
            GROUP BY p.pulsera_id, p.asistente_id, p.fecha_activacion ORDER BY 1""",
        "recarga": "SELECT recarga_id, pulsera_id, fecha_hora, importe, canal FROM recargas ORDER BY 1",
        "venta": "SELECT venta_id, pulsera_id, punto_venta_id, fecha_hora, importe_total FROM ventas ORDER BY 1",
        "linea_venta": "SELECT venta_id, linea, producto_id, cantidad, precio_unitario FROM lineas_venta ORDER BY 1, 2",
        "devolucion": "SELECT devolucion_id, pulsera_id, fecha_hora, importe, comision FROM devoluciones ORDER BY 1",
    }
    neon = SALIDA / "neon"
    neon.mkdir(parents=True, exist_ok=True)
    maestro = ["TRUNCATE " + ", ".join(reversed(list(consultas))) + " CASCADE;"]
    for i, (tabla, sql) in enumerate(consultas.items(), 1):
        filas = con.execute(sql).fetchall()
        nombre = f"{i:02d}_{tabla}.sql"
        with open(neon / nombre, "w", encoding="utf-8") as f:
            for k in range(0, len(filas), FILAS_POR_INSERT):
                valores = ",\n".join("(" + ", ".join(literal(v) for v in fila) + ")" for fila in filas[k:k + FILAS_POR_INSERT])
                f.write(f"INSERT INTO {tabla} VALUES\n{valores};\n")
        maestro.append(f'@include "{neon / nombre}"')
        print(f"  {nombre:22} {len(filas):>8} filas")
    maestro.append("SELECT 'zona' AS tabla, count(*) FROM zona UNION ALL SELECT 'pulsera', count(*) FROM pulsera "
                   "UNION ALL SELECT 'recarga', count(*) FROM recarga UNION ALL SELECT 'venta', count(*) FROM venta "
                   "UNION ALL SELECT 'linea_venta', count(*) FROM linea_venta UNION ALL SELECT 'devolucion', count(*) FROM devolucion;")
    (neon / "carga.sql").write_text("\n".join(maestro) + "\n", encoding="utf-8")

    mongo = SALIDA / "mongo"
    mongo.mkdir(parents=True, exist_ok=True)
    fecha = lambda t: {"$date": t.isoformat(timespec="milliseconds") + "Z"}
    with open(mongo / "puntos_venta.json", "w", encoding="utf-8") as f:
        for linea in open(datos / "config_puntos_venta.jsonl", encoding="utf-8"):
            f.write(linea)
    n = 0
    with open(mongo / "eventos_pulsera.json", "w", encoding="utf-8") as f:
        for e in con.execute("""SELECT evento_id, pulsera_id, tipo, zona_id, lector_id, ts, punto_venta_id, importe,
                                       version_firmware, tardio FROM eventos_pulsera ORDER BY evento_id""").fetchall():
            doc = {"_id": e[0], "pulsera_id": e[1], "tipo": e[2], "zona_id": e[3], "lector_id": e[4], "ts": fecha(e[5]),
                   "firmware": e[8]}
            if e[6]:
                doc["pago"] = {"punto_venta_id": e[6], "importe": float(e[7])}
            if e[9]:
                doc["tardio"] = True
            f.write(json.dumps(doc, ensure_ascii=False) + "\n")
            n += 1
    print(f"  eventos_pulsera.json   {n:>8} documentos")
    n = 0
    with open(mongo / "lecturas_aforo.json", "w", encoding="utf-8") as f:
        for l in con.execute("""SELECT l.ts, l.zona_id, z.nombre, z.aforo_max, l.sensor_id, l.lectura_id, l.ocupacion
                                FROM lecturas_aforo l JOIN zonas z USING (zona_id) ORDER BY l.ts""").fetchall():
            f.write(json.dumps({"ts": fecha(l[0]), "zona": {"zona_id": l[1], "nombre": l[2], "aforo_max": l[3]},
                                "sensor_id": l[4], "lectura_id": l[5], "ocupacion": l[6]}, ensure_ascii=False) + "\n")
            n += 1
    print(f"  lecturas_aforo.json    {n:>8} documentos")


if __name__ == "__main__":
    main()
