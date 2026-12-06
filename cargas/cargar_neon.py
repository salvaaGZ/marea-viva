#!/usr/bin/env python3
"""Carga el modelo operativo en PostgreSQL (Neon) desde las tablas de silver del lago.

En producción el operativo es el origen y el lago se alimenta de él; en el prototipo el orden
se invierte para poder poblar Neon con datos coherentes: se cargan las filas que han pasado las
reglas de silver (sin duplicados ni claves huérfanas), y las restricciones del DDL comprueban
el resto (saldo >= 0, stock >= 0, una devolución por pulsera...).

Requisitos: haber ejecutado prototipo.py (crea lago/) y tener DATABASE_URL en el fichero .env.
Uso:  python cargas/cargar_neon.py            # crea el esquema si no existe y carga
      python cargas/cargar_neon.py --ddl      # vuelve a crear el esquema desde sql/01_ddl.sql
"""
import argparse
import io
import os
import sys
import time
from pathlib import Path

import duckdb
import psycopg
from deltalake import DeltaTable
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[1]
PRECIO_ENTRADA = {"abono": 95, "dia": 55, "vip": 180}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ddl", action="store_true", help="recrea las tablas con sql/01_ddl.sql")
    a = ap.parse_args()
    load_dotenv(RAIZ / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("Falta DATABASE_URL en .env (cadena de conexión de Neon). Ver .env.example")

    con = duckdb.connect()
    for t in ["zonas", "puntos_venta", "productos", "pulseras", "recargas", "ventas", "lineas_venta", "devoluciones"]:
        con.register(t, DeltaTable(str(RAIZ / "lago" / "silver" / t)).to_pyarrow_dataset())
    datos = RAIZ / "datos"

    consultas = {
        "zona": "SELECT zona_id, nombre, tipo, aforo_max FROM zonas ORDER BY 1",
        "punto_venta": "SELECT punto_venta_id, nombre, tipo, zona_id FROM puntos_venta ORDER BY 1",
        "producto": "SELECT producto_id, nombre, categoria, precio FROM productos ORDER BY 1",
        "stock_pv": f"SELECT punto_venta_id, producto_id, unidades_cierre FROM '{datos / 'stock.csv'}' ORDER BY 1, 2",
        "asistente": f"""SELECT asistente_id, nombre, nullif(email, ''), fecha_nacimiento
                         FROM read_csv('{datos / 'asistentes.csv'}', all_varchar = true) ORDER BY asistente_id::INT""",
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

    with psycopg.connect(url, autocommit=False) as pg:
        with pg.cursor() as cur:
            if os.getenv("NEON_ESQUEMA"):                       # si no, el esquema por defecto del usuario
                cur.execute(f"SET search_path TO {os.environ['NEON_ESQUEMA']}")
            existe = cur.execute("SELECT to_regclass('zona') IS NOT NULL").fetchone()[0]
            if a.ddl or not existe:
                print("Creando las tablas desde sql/01_ddl.sql")
                cur.execute((RAIZ / "sql" / "01_ddl.sql").read_text(encoding="utf-8"))
            cur.execute("TRUNCATE " + ", ".join(reversed(list(consultas))) + " CASCADE")
            for tabla, sql in consultas.items():
                t = time.time()
                buf = io.StringIO()
                filas = con.execute(sql).fetchall()
                with cur.copy(f"COPY {tabla} FROM STDIN") as cp:
                    for f in filas:
                        cp.write_row(f)
                print(f"  {tabla:12} {len(filas):>8} filas  {time.time() - t:5.1f} s")
        pg.commit()
    print("Carga terminada.")


if __name__ == "__main__":
    main()
