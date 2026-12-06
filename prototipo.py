#!/usr/bin/env python3
"""Prototipo del lago de datos de Marea Viva: bronze -> silver -> gold -> las cinco preguntas.

Construye el lago desde cero en la carpeta lago/ a partir de los ficheros que deja el generador
en datos/ y responde a las cinco preguntas de negocio con DuckDB.

    python prototipo.py                     # genera los datos si no están, borra el lago y lo construye
    python prototipo.py --reintento         # además, repite la carga de silver de ventas (idempotencia)
    python prototipo.py --paso bronze       # solo hasta un paso (bronze, silver, calidad, gold, preguntas)

Capas:
  bronze  los ficheros tal como llegan de cada fuente, sin transformar, en
          lago/bronze/<fuente>/fecha_carga=AAAA-MM-DD/ (CSV y JSON Lines)
  silver  tablas Delta Lake (Parquet + registro de transacciones), con esquema declarado,
          reglas de calidad y MERGE por clave; las filas rechazadas van a lago/silver/_rechazos
          con su motivo. La tabla más grande (eventos_pulsera) se particiona por jornada.
  gold    tablas Parquet, una por pregunta que lo necesita, regeneradas enteras desde silver.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import duckdb
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake

RAIZ = Path(__file__).resolve().parent
DATOS = RAIZ / "datos"
LAGO = RAIZ / "lago"
FECHA_CARGA = "2027-07-26"          # la exportación se recoge cuando ya están las devoluciones
PULSERA_P1 = "MV-0004242"           # pulsera de la reclamación de ejemplo (P1)
AHORA_P5 = "2027-07-10 22:30:00"    # «ahora» para P5: en pleno concierto del cabeza de cartel

con = duckdb.connect()
REGISTRO = []                       # (paso, tabla, filas, segundos, detalle)

# --------------------------------------------------------------------------------------------
# utilidades
# --------------------------------------------------------------------------------------------

def registrar(paso, tabla, filas, inicio, detalle=""):
    seg = time.time() - inicio
    REGISTRO.append((paso, tabla, filas, seg, detalle))
    print(f"  {paso:7} {tabla:26} {f'{filas:,}'.replace(',', '.'):>9} filas {seg:6.2f} s  {detalle}")


def bronze(fuente):
    return LAGO / "bronze" / fuente / f"fecha_carga={FECHA_CARGA}"


def silver(tabla):
    return str(LAGO / "silver" / tabla)


def ver(tabla):
    """Crea en DuckDB una vista sobre la versión actual de la tabla Delta de silver (se lee sin copiarla):
    el registro de transacciones de Delta dice qué ficheros Parquet están vivos y DuckDB los lee."""
    ficheros = ", ".join(f"'{f}'" for f in DeltaTable(silver(tabla)).file_uris())
    con.sql(f"CREATE OR REPLACE VIEW {tabla} AS SELECT * FROM read_parquet([{ficheros}], hive_partitioning = true, union_by_name = true)")


def merge(tabla, lote: pa.Table, clave, particion=None):
    """MERGE idempotente por clave en la tabla Delta: inserta lo nuevo, actualiza lo que ya está."""
    ruta = silver(tabla)
    if not os.path.exists(ruta):
        write_deltalake(ruta, lote, mode="overwrite", partition_by=particion)
        return f"+{lote.num_rows} ~0"
    pred = " AND ".join(f"t.{c} = s.{c}" for c in clave)
    m = (DeltaTable(ruta).merge(source=lote, predicate=pred, source_alias="s", target_alias="t")
         .when_matched_update_all().when_not_matched_insert_all().execute())
    return f"+{m['num_target_rows_inserted']} ~{m['num_target_rows_updated']}"


def rechazar(tabla, sql_rechazadas):
    """Guarda las filas que no cumplen una regla, con su motivo, y devuelve cuántas por motivo."""
    destino = LAGO / "silver" / "_rechazos"
    destino.mkdir(parents=True, exist_ok=True)
    con.sql(f"COPY ({sql_rechazadas}) TO '{destino / (tabla + '.parquet')}' (FORMAT parquet)")
    return dict(con.sql(f"SELECT motivo, count(*) FROM '{destino / (tabla + '.parquet')}' GROUP BY 1 ORDER BY 1").fetchall())


# --------------------------------------------------------------------------------------------
# 1. bronze: los ficheros tal como llegan
# --------------------------------------------------------------------------------------------
FUENTES = {
    # fuente: (fichero, origen, mecanismo de ingesta)
    "zonas": ("zonas.csv", "PostgreSQL", "exportación nocturna"),
    "puntos_venta": ("puntos_venta.csv", "PostgreSQL", "exportación nocturna"),
    "productos": ("productos.csv", "PostgreSQL", "exportación nocturna"),
    "asistentes": ("asistentes.csv", "PostgreSQL", "exportación nocturna"),
    "pulseras": ("pulseras.csv", "PostgreSQL", "exportación nocturna"),
    "recargas": ("recargas.csv", "PostgreSQL", "CDC (simulado con exportación)"),
    "ventas": ("ventas.csv", "PostgreSQL", "CDC (simulado con exportación)"),
    "lineas_venta": ("lineas_venta.csv", "PostgreSQL", "CDC (simulado con exportación)"),
    "devoluciones": ("devoluciones.csv", "PostgreSQL", "CDC (simulado con exportación)"),
    "eventos_pulsera": ("eventos_pulsera.jsonl", "lectores RFID", "cola de eventos"),
    "lecturas_aforo": ("lecturas_aforo.jsonl", "sensores de aforo", "cola de eventos"),
    "config_puntos_venta": ("config_puntos_venta.jsonl", "MongoDB", "exportación nocturna"),
}


def paso_bronze():
    print("\n[1/5] BRONZE: copia de los ficheros de cada fuente, sin transformar")
    for fuente, (fichero, _, _) in FUENTES.items():
        t = time.time()
        destino = bronze(fuente)
        destino.mkdir(parents=True, exist_ok=True)
        shutil.copy2(DATOS / fichero, destino / fichero)
        filas = sum(1 for _ in open(destino / fichero, encoding="utf-8")) - (1 if fichero.endswith(".csv") else 0)
        registrar("bronze", fuente, filas, t, f"{os.path.getsize(destino / fichero) / 1e6:5.1f} MB")


# --------------------------------------------------------------------------------------------
# 2. silver: esquema declarado, reglas de calidad y MERGE por clave
# --------------------------------------------------------------------------------------------

def leer_csv(fuente, tipos):
    fichero = bronze(fuente) / FUENTES[fuente][0]
    cols = ", ".join(f"'{c}': '{t}'" for c, t in tipos.items())
    return f"read_csv('{fichero}', header = true, columns = {{{cols}}})"


def silver_maestros():
    for tabla, tipos, clave in [
        ("zonas", {"zona_id": "VARCHAR", "nombre": "VARCHAR", "tipo": "VARCHAR", "aforo_max": "INTEGER"}, ["zona_id"]),
        ("puntos_venta", {"punto_venta_id": "VARCHAR", "nombre": "VARCHAR", "tipo": "VARCHAR", "zona_id": "VARCHAR"}, ["punto_venta_id"]),
        ("productos", {"producto_id": "VARCHAR", "nombre": "VARCHAR", "categoria": "VARCHAR", "precio": "DECIMAL(8,2)"}, ["producto_id"]),
        ("pulseras", {"pulsera_id": "VARCHAR", "asistente_id": "INTEGER", "fecha_activacion": "TIMESTAMP"}, ["pulsera_id"]),
    ]:
        t = time.time()
        lote = con.sql(f"SELECT DISTINCT * FROM {leer_csv(tabla, tipos)}").to_arrow_table()
        registrar("silver", tabla, lote.num_rows, t, merge(tabla, lote, clave))
        ver(tabla)


def silver_recargas():
    t = time.time()
    origen = leer_csv("recargas", {"recarga_id": "BIGINT", "pulsera_id": "VARCHAR", "fecha_hora": "TIMESTAMP",
                                    "importe": "DECIMAL(8,2)", "canal": "VARCHAR"})
    con.sql(f"""CREATE OR REPLACE TEMP TABLE r AS
        SELECT o.*, (p.pulsera_id IS NULL) AS huerfana,
               row_number() OVER (PARTITION BY recarga_id ORDER BY fecha_hora) AS copia
        FROM {origen} o LEFT JOIN pulseras p USING (pulsera_id)""")
    motivos = rechazar("recargas", """
        SELECT * EXCLUDE (huerfana, copia), CASE WHEN huerfana THEN 'pulsera_no_registrada' ELSE 'duplicada' END AS motivo
        FROM r WHERE huerfana OR copia > 1""")
    lote = con.sql("""SELECT recarga_id, pulsera_id, fecha_hora, importe, canal
                      FROM r WHERE NOT huerfana AND copia = 1 AND importe > 0 ORDER BY recarga_id""").to_arrow_table()
    registrar("silver", "recargas", lote.num_rows, t, f"{merge('recargas', lote, ['recarga_id'])} rechazadas {motivos}")
    ver("recargas")


def silver_ventas():
    t = time.time()
    # el esquema se aplica aquí: la fecha llega como texto en dos formatos (ISO y europeo de los TPV antiguos)
    origen = leer_csv("ventas", {"venta_id": "BIGINT", "pulsera_id": "VARCHAR", "punto_venta_id": "VARCHAR",
                                  "fecha_hora": "VARCHAR", "importe_total": "DECIMAL(10,2)"})
    con.sql(f"""CREATE OR REPLACE TEMP TABLE v AS
        SELECT venta_id, pulsera_id, punto_venta_id,
               coalesce(try_strptime(fecha_hora, '%Y-%m-%d %H:%M:%S'), try_strptime(fecha_hora, '%d/%m/%Y %H:%M:%S')) AS fecha_hora,
               fecha_hora AS fecha_texto, importe_total,
               try_strptime(fecha_hora, '%Y-%m-%d %H:%M:%S') IS NULL AS fecha_europea,
               row_number() OVER (PARTITION BY venta_id) AS copia
        FROM {origen}""")
    motivos = rechazar("ventas", """
        SELECT * EXCLUDE (copia, fecha_europea), CASE WHEN copia > 1 THEN 'duplicada' ELSE 'fecha_ilegible' END AS motivo
        FROM v WHERE copia > 1 OR fecha_hora IS NULL""")
    convertidas = con.execute("SELECT count(*) FROM v WHERE copia = 1 AND fecha_europea AND fecha_hora IS NOT NULL").fetchall()[0][0]
    lote = con.sql("""
        SELECT venta_id, pulsera_id, punto_venta_id, fecha_hora, importe_total,
               CAST(fecha_hora - INTERVAL 6 HOUR AS DATE) AS jornada,
               time_bucket(INTERVAL 15 MINUTE, fecha_hora) AS franja_15
        FROM v WHERE copia = 1 AND fecha_hora IS NOT NULL ORDER BY venta_id""").to_arrow_table()
    registrar("silver", "ventas", lote.num_rows, t,
              f"{merge('ventas', lote, ['venta_id'])} rechazadas {motivos}, fechas europeas convertidas {convertidas}")
    ver("ventas")


def silver_lineas():
    t = time.time()
    origen = leer_csv("lineas_venta", {"venta_id": "BIGINT", "linea": "INTEGER", "producto_id": "VARCHAR",
                                        "cantidad": "INTEGER", "precio_unitario": "DECIMAL(8,2)"})
    con.sql(f"""CREATE OR REPLACE TEMP TABLE l AS
        SELECT o.*, p.producto_id IS NULL AS sin_producto, v.venta_id IS NULL AS sin_venta,
               row_number() OVER (PARTITION BY o.venta_id, o.linea) AS copia
        FROM {origen} o LEFT JOIN productos p USING (producto_id) LEFT JOIN ventas v ON v.venta_id = o.venta_id""")
    motivos = rechazar("lineas_venta", """
        SELECT * EXCLUDE (sin_producto, sin_venta, copia),
               CASE WHEN sin_producto THEN 'producto_no_existe' WHEN sin_venta THEN 'venta_no_existe' ELSE 'duplicada' END AS motivo
        FROM l WHERE sin_producto OR sin_venta OR copia > 1""")
    lote = con.sql("""SELECT venta_id, linea, producto_id, cantidad, precio_unitario,
                             CAST(cantidad * precio_unitario AS DECIMAL(10,2)) AS importe
                      FROM l WHERE NOT sin_producto AND NOT sin_venta AND copia = 1
                      AND cantidad > 0 ORDER BY venta_id, linea""").to_arrow_table()
    registrar("silver", "lineas_venta", lote.num_rows, t, f"{merge('lineas_venta', lote, ['venta_id', 'linea'])} rechazadas {motivos}")
    ver("lineas_venta")


def silver_devoluciones():
    t = time.time()
    origen = leer_csv("devoluciones", {"devolucion_id": "BIGINT", "pulsera_id": "VARCHAR", "fecha_hora": "TIMESTAMP",
                                        "importe": "DECIMAL(8,2)", "comision": "DECIMAL(8,2)"})
    lote = con.sql(f"SELECT DISTINCT * FROM {origen} WHERE pulsera_id IN (SELECT pulsera_id FROM pulseras) ORDER BY devolucion_id").to_arrow_table()
    registrar("silver", "devoluciones", lote.num_rows, t, merge("devoluciones", lote, ["devolucion_id"]))
    ver("devoluciones")


def silver_eventos():
    t = time.time()
    fichero = bronze("eventos_pulsera") / "eventos_pulsera.jsonl"
    # Dos versiones del firmware de los lectores: la 2 cambia los nombres y manda la hora en milisegundos.
    columnas = {"evento_id": "VARCHAR", "pulsera_id": "VARCHAR", "tipo": "VARCHAR", "zona_id": "VARCHAR",
                "lector_id": "VARCHAR", "ts": "VARCHAR", "fw": "INTEGER", "punto_venta_id": "VARCHAR",
                "importe": "DECIMAL(8,2)", "ts_llegada": "VARCHAR",
                "id": "VARCHAR", "pulsera": "VARCHAR", "evento": "VARCHAR", "zona": "VARCHAR", "lector": "VARCHAR",
                "t_ms": "BIGINT"}
    cols = ", ".join(f"'{c}': '{tp}'" for c, tp in columnas.items())
    con.sql(f"""CREATE OR REPLACE TEMP TABLE e AS
        WITH u AS (
            SELECT coalesce(evento_id, id) AS evento_id, coalesce(pulsera_id, pulsera) AS pulsera_id,
                   coalesce(tipo, evento) AS tipo, coalesce(zona_id, zona) AS zona_id, coalesce(lector_id, lector) AS lector_id,
                   coalesce(CAST(ts AS TIMESTAMP), make_timestamp(t_ms * 1000)) AS ts,
                   CAST(ts_llegada AS TIMESTAMP) AS ts_llegada, punto_venta_id, importe, fw AS version_firmware
            FROM read_json('{fichero}', format = 'newline_delimited', columns = {{{cols}}}))
        SELECT u.*, p.pulsera_id IS NULL AS huerfana, row_number() OVER (PARTITION BY evento_id ORDER BY ts_llegada NULLS FIRST) AS copia
        FROM u LEFT JOIN pulseras p USING (pulsera_id)""")
    motivos = rechazar("eventos_pulsera", """
        SELECT * EXCLUDE (huerfana, copia), CASE WHEN copia > 1 THEN 'duplicado' ELSE 'pulsera_no_registrada' END AS motivo
        FROM e WHERE copia > 1 OR huerfana""")
    lote = con.sql("""
        SELECT evento_id, pulsera_id, tipo, zona_id, lector_id, ts, punto_venta_id, importe, version_firmware,
               ts_llegada IS NOT NULL AS tardio,
               coalesce(date_diff('second', ts, ts_llegada), 0) AS retraso_s,
               CAST(CAST(ts - INTERVAL 6 HOUR AS DATE) AS VARCHAR) AS jornada
        FROM e WHERE copia = 1 AND NOT huerfana ORDER BY pulsera_id, ts""").to_arrow_table()
    tardios = con.execute("SELECT count(*) FROM e WHERE copia = 1 AND NOT huerfana AND ts_llegada IS NOT NULL").fetchall()[0][0]
    registrar("silver", "eventos_pulsera", lote.num_rows, t,
              f"{merge('eventos_pulsera', lote, ['evento_id'], particion=['jornada'])} rechazados {motivos}, "
              f"tardíos marcados {tardios}")
    ver("eventos_pulsera")


def silver_lecturas():
    t = time.time()
    fichero = bronze("lecturas_aforo") / "lecturas_aforo.jsonl"
    con.sql(f"""CREATE OR REPLACE TEMP TABLE s AS
        SELECT o.lectura_id, o.sensor_id, o.zona_id, CAST(o.ts AS TIMESTAMP) AS ts, o.ocupacion, o.bateria, z.aforo_max,
               row_number() OVER (PARTITION BY o.lectura_id) AS copia
        FROM read_json('{fichero}', format = 'newline_delimited',
                       columns = {{'lectura_id': 'VARCHAR', 'sensor_id': 'VARCHAR', 'zona_id': 'VARCHAR',
                                   'ts': 'VARCHAR', 'ocupacion': 'INTEGER', 'bateria': 'DOUBLE'}}) o
        LEFT JOIN zonas z USING (zona_id)""")
    motivos = rechazar("lecturas_aforo", """
        SELECT * EXCLUDE (copia), CASE WHEN copia > 1 THEN 'duplicada' WHEN ocupacion IS NULL THEN 'lectura_nula'
                                       ELSE 'fuera_de_rango' END AS motivo
        FROM s WHERE copia > 1 OR ocupacion IS NULL OR ocupacion < 0 OR ocupacion > 2 * aforo_max""")
    lote = con.sql("""
        SELECT lectura_id, sensor_id, zona_id, ts, ocupacion, bateria,
               CAST(ts - INTERVAL 6 HOUR AS DATE) AS jornada, time_bucket(INTERVAL 15 MINUTE, ts) AS franja_15
        FROM s WHERE copia = 1 AND ocupacion BETWEEN 0 AND 2 * aforo_max ORDER BY zona_id, ts""").to_arrow_table()
    registrar("silver", "lecturas_aforo", lote.num_rows, t, f"{merge('lecturas_aforo', lote, ['lectura_id'])} rechazadas {motivos}")
    ver("lecturas_aforo")


def paso_silver():
    print("\n[2/5] SILVER: esquema, reglas de calidad y MERGE por clave (Delta Lake)")
    silver_maestros()
    silver_recargas()
    silver_ventas()
    silver_lineas()
    silver_devoluciones()
    silver_eventos()
    silver_lecturas()


# --------------------------------------------------------------------------------------------
# 3. puerta de calidad: si algo falla, gold no se regenera
# --------------------------------------------------------------------------------------------

def paso_calidad():
    print("\n[3/5] CALIDAD: comprobaciones sobre silver antes de regenerar gold")
    t = time.time()
    comprobaciones = {
        "ventas con clave repetida": "SELECT count(*) - count(DISTINCT venta_id) FROM ventas",
        "eventos con clave repetida": "SELECT count(*) - count(DISTINCT evento_id) FROM eventos_pulsera",
        "ventas sin fecha": "SELECT count(*) FROM ventas WHERE fecha_hora IS NULL",
        "lecturas fuera de rango": "SELECT count(*) FROM lecturas_aforo l JOIN zonas z USING (zona_id) WHERE ocupacion > 2 * aforo_max",
        "ventas de un punto de venta desconocido":
            "SELECT count(*) FROM ventas v LEFT JOIN puntos_venta p USING (punto_venta_id) WHERE p.punto_venta_id IS NULL",
        "pulseras con saldo negativo": """
            WITH mov AS (SELECT pulsera_id, importe AS m FROM recargas
                         UNION ALL SELECT pulsera_id, -importe_total FROM ventas
                         UNION ALL SELECT pulsera_id, -(importe + comision) FROM devoluciones)
            SELECT count(*) FROM (SELECT pulsera_id FROM mov GROUP BY 1 HAVING sum(m) < -0.005)""",
    }
    fallos = {}
    for nombre, sql in comprobaciones.items():
        n = con.execute(sql).fetchall()[0][0]
        print(f"    {nombre:42} {n:>6}  {'OK' if n == 0 else 'FALLA'}")
        if n:
            fallos[nombre] = n
    cuadre = con.execute("""SELECT count(*) FROM (SELECT v.venta_id, any_value(v.importe_total) t, sum(l.importe) s
                        FROM ventas v JOIN lineas_venta l USING (venta_id) GROUP BY 1) WHERE abs(t - s) > 0.005""").fetchall()[0][0]
    print(f"    {'ventas cuyo total no cuadra con sus líneas':42} {cuadre:>6}  AVISO (líneas rechazadas por producto inexistente)")
    registrar("calidad", "puerta de calidad", len(comprobaciones), t, "OK" if not fallos else f"FALLA {fallos}")
    if fallos:
        raise SystemExit(f"Puerta de calidad cerrada: {fallos}. Gold no se regenera.")


# --------------------------------------------------------------------------------------------
# 4. gold: una tabla por pregunta que la necesita
# --------------------------------------------------------------------------------------------

def paso_gold():
    print("\n[4/5] GOLD: tablas por pregunta, regeneradas enteras desde silver (Parquet)")
    oro = LAGO / "gold"
    oro.mkdir(parents=True, exist_ok=True)

    t = time.time()   # P2: ventas por punto de venta, categoría, jornada y franja de 15 minutos
    con.sql(f"""COPY (
        SELECT v.jornada, v.franja_15, v.punto_venta_id, pv.tipo AS tipo_punto_venta, pv.zona_id, p.categoria,
               count(DISTINCT v.venta_id) AS ventas, sum(l.cantidad) AS unidades, sum(l.importe) AS importe
        FROM ventas v JOIN lineas_venta l USING (venta_id) JOIN productos p USING (producto_id)
        JOIN puntos_venta pv USING (punto_venta_id)
        GROUP BY ALL ORDER BY ALL) TO '{oro / 'ventas_pv_categoria_franja.parquet'}' (FORMAT parquet)""")
    registrar("gold", "ventas_pv_categoria_franja", con.execute(f"SELECT count(*) FROM '{oro / 'ventas_pv_categoria_franja.parquet'}'").fetchall()[0][0], t, "P2")

    t = time.time()   # P3: afluencia por zona en franjas de 15 minutos
    con.sql(f"""COPY (
        SELECT l.jornada, l.zona_id, z.nombre AS zona, l.franja_15, count(*) AS lecturas,
               round(avg(l.ocupacion), 1) AS ocupacion_media, max(l.ocupacion) AS ocupacion_max, z.aforo_max,
               round(100 * avg(l.ocupacion) / z.aforo_max, 1) AS pct_aforo_medio
        FROM lecturas_aforo l JOIN zonas z USING (zona_id)
        GROUP BY l.jornada, l.zona_id, z.nombre, l.franja_15, z.aforo_max
        ORDER BY l.zona_id, l.franja_15) TO '{oro / 'afluencia_zona_15min.parquet'}' (FORMAT parquet)""")
    registrar("gold", "afluencia_zona_15min", con.execute(f"SELECT count(*) FROM '{oro / 'afluencia_zona_15min.parquet'}'").fetchall()[0][0], t, "P3 y P4")

    t = time.time()   # P4: cruce de ventas (operativa) y afluencia (sensores) por barra y franja
    con.sql(f"""COPY (
        WITH ventas_barra AS (
            SELECT v.jornada, v.franja_15, v.punto_venta_id, pv.zona_id, count(*) AS ventas, sum(v.importe_total) AS importe
            FROM ventas v JOIN puntos_venta pv USING (punto_venta_id)
            WHERE pv.tipo = 'barra' GROUP BY ALL),
        barras AS (SELECT punto_venta_id, zona_id FROM puntos_venta WHERE tipo = 'barra'),
        rejilla AS (   -- todas las barras en todas las franjas, aunque no hayan vendido nada
            SELECT a.jornada, a.franja_15, b.punto_venta_id, b.zona_id, a.ocupacion_media
            FROM '{oro / 'afluencia_zona_15min.parquet'}' a JOIN barras b USING (zona_id)),
        cruce AS (
            SELECT r.*, coalesce(vb.ventas, 0) AS ventas, coalesce(vb.importe, 0) AS importe,
                   round(coalesce(vb.importe, 0) / nullif(r.ocupacion_media, 0), 3) AS euros_por_asistente
            FROM rejilla r LEFT JOIN ventas_barra vb USING (jornada, franja_15, punto_venta_id))
        SELECT c.*,
               -- afluencia alta: hora punta de la zona, por encima de su propio percentil 75 en la jornada
               quantile_cont(ocupacion_media, 0.75) OVER (PARTITION BY jornada, zona_id) AS p75_afluencia_zona,
               -- referencia: la media de las barras de la misma zona y franja (mismo público, mismo momento)
               avg(euros_por_asistente) OVER (PARTITION BY jornada, franja_15, zona_id) AS media_euros_asistente_zona
        FROM cruce c ORDER BY jornada, franja_15, punto_venta_id
        ) TO '{oro / 'rendimiento_barras_15min.parquet'}' (FORMAT parquet)""")
    registrar("gold", "rendimiento_barras_15min", con.execute(f"SELECT count(*) FROM '{oro / 'rendimiento_barras_15min.parquet'}'").fetchall()[0][0], t, "P4")


# --------------------------------------------------------------------------------------------
# 5. las cinco preguntas
# --------------------------------------------------------------------------------------------

SOLO = None                         # --pregunta P3: muestra solo esa pregunta


def titulo(texto):
    print("\n" + "─" * 100 + f"\n{texto}\n" + "─" * 100)


def toca(p):
    return SOLO is None or SOLO == p


def paso_preguntas():
    print("\n[5/5] PREGUNTAS")
    oro = LAGO / "gold"
    for n, f in enumerate([pregunta_1, pregunta_2, pregunta_3, pregunta_4, pregunta_5], 1):
        if toca(f"P{n}"):
            f(oro)



def pregunta_1(oro):
    titulo(f"P1 (detalle) · Recargas, compras y accesos de la pulsera {PULSERA_P1}, en orden, y saldo final")
    t = time.time()
    p1 = con.sql(f"""
        WITH mov AS (
            SELECT fecha_hora AS momento, 'recarga (' || canal || ')' AS movimiento, NULL AS lugar, importe AS importe FROM recargas WHERE pulsera_id = '{PULSERA_P1}'
            UNION ALL
            SELECT v.fecha_hora, 'compra', pv.nombre, -v.importe_total FROM ventas v JOIN puntos_venta pv USING (punto_venta_id) WHERE v.pulsera_id = '{PULSERA_P1}'
            UNION ALL
            SELECT e.ts, 'acceso', z.nombre, 0 FROM eventos_pulsera e JOIN zonas z USING (zona_id)
            WHERE e.pulsera_id = '{PULSERA_P1}' AND e.tipo = 'entrada_zona' AND e.jornada = '2027-07-10'
            UNION ALL
            SELECT fecha_hora, 'devolución de saldo', NULL, -(importe + comision) FROM devoluciones WHERE pulsera_id = '{PULSERA_P1}')
        SELECT strftime(momento, '%d/%m %H:%M:%S') AS momento, movimiento, lugar, importe,
               sum(importe) OVER (ORDER BY momento ROWS UNBOUNDED PRECEDING) AS saldo
        FROM mov ORDER BY mov.momento""")
    p1.show(max_rows=60, max_width=120)
    print(f"  {len(p1.fetchall())} movimientos · saldo final: "
          f"{p1.fetchall()[-1][4]} €  ({(time.time() - t) * 1000:.0f} ms)")



def pregunta_2(oro):
    titulo("P2 (resumen) · Ventas totales y ticket medio por punto de venta, categoría, jornada y franja horaria")
    t = time.time()
    p2 = con.sql(f"""
        SELECT jornada, punto_venta_id, tipo_punto_venta, categoria,
               CASE WHEN hour(franja_15) BETWEEN 16 AND 19 THEN '1 tarde (16-20)' WHEN hour(franja_15) BETWEEN 20 AND 23 THEN '2 noche (20-24)'
                    WHEN hour(franja_15) BETWEEN 0 AND 2 THEN '3 madrugada (0-3)' ELSE '4 cierre (3-6)' END AS franja_horaria,
               sum(ventas) AS ventas, round(sum(importe), 2) AS importe, round(sum(importe) / sum(ventas), 2) AS ticket_medio
        FROM '{oro / 'ventas_pv_categoria_franja.parquet'}' GROUP BY ALL ORDER BY importe DESC""")
    p2.limit(12).show(max_width=140)
    n, total = con.execute(f"SELECT count(*), round(sum(importe), 2) FROM ({p2.sql_query()})").fetchall()[0]
    print(f"  {n} combinaciones · facturación total {total} € "
          f"· ticket medio global {con.execute('SELECT round(avg(importe_total), 2) FROM ventas').fetchall()[0][0]} €  ({(time.time() - t) * 1000:.0f} ms)")



def pregunta_3(oro):
    titulo("P3 (resumen) · Afluencia media por zona en franjas de 15 minutos y pico máximo del día")
    t = time.time()
    p3 = con.sql(f"""
        SELECT zona_id, zona, aforo_max, round(avg(ocupacion_media)) AS media_jornada,
               max(ocupacion_max) AS pico_max, arg_max(strftime(franja_15, '%H:%M'), ocupacion_max) AS franja_pico,
               round(100 * max(ocupacion_max) / aforo_max) AS pct_pico
        FROM '{oro / 'afluencia_zona_15min.parquet'}' WHERE jornada = '2027-07-10'
        GROUP BY zona_id, zona, aforo_max ORDER BY zona_id""")
    p3.show(max_width=140)
    print("  Ejemplo de la serie de 15 minutos (escenario principal, 21:00-23:30):")
    con.sql(f"""SELECT strftime(franja_15, '%H:%M') AS franja, ocupacion_media, ocupacion_max, pct_aforo_medio
                FROM '{oro / 'afluencia_zona_15min.parquet'}' WHERE zona_id = 'Z01'
                AND franja_15 BETWEEN '2027-07-10 21:00' AND '2027-07-10 23:30' ORDER BY franja_15""").show(max_width=100)
    print(f"  ({(time.time() - t) * 1000:.0f} ms)")



def pregunta_4(oro):
    titulo("P4 (cruce) · Barras en hora punta de su zona (afluencia > p75) con ventas por asistente < 60 % de la media de su zona")
    t = time.time()
    p4 = con.sql(f"""
        SELECT punto_venta_id, zona_id, count(*) AS franjas_marcadas,
               round(avg(euros_por_asistente), 3) AS euros_asistente_barra,
               round(avg(media_euros_asistente_zona), 3) AS euros_asistente_zona,
               round(100 * avg(euros_por_asistente) / avg(media_euros_asistente_zona)) AS pct_de_la_media,
               round(avg(ocupacion_media)) AS afluencia_media_zona
        FROM '{oro / 'rendimiento_barras_15min.parquet'}'
        WHERE ocupacion_media > p75_afluencia_zona AND euros_por_asistente < 0.6 * media_euros_asistente_zona
        GROUP BY punto_venta_id, zona_id HAVING count(*) >= 5 ORDER BY franjas_marcadas DESC, punto_venta_id""")
    p4.show(max_width=140)
    print(f"  {len(p4.fetchall())} barras marcadas en 5 franjas de 15 minutos (más de una hora) o más  ({(time.time() - t) * 1000:.0f} ms)")



def pregunta_5(oro):
    titulo(f"P5 (segundos) · Zonas por encima del 90 % de su aforo en este momento ({AHORA_P5})")
    t = time.time()
    p5 = con.sql(f"""
        WITH ultima AS (
            SELECT zona_id, arg_max(ocupacion, ts) AS ocupacion, max(ts) AS lectura
            FROM lecturas_aforo WHERE ts BETWEEN TIMESTAMP '{AHORA_P5}' - INTERVAL 60 SECOND AND TIMESTAMP '{AHORA_P5}'
            GROUP BY zona_id)
        SELECT u.zona_id, z.nombre, u.ocupacion, z.aforo_max, round(100 * u.ocupacion / z.aforo_max, 1) AS pct_aforo,
               strftime(u.lectura, '%H:%M:%S') AS ultima_lectura
        FROM ultima u JOIN zonas z USING (zona_id)
        WHERE u.ocupacion > 0.9 * z.aforo_max ORDER BY pct_aforo DESC""")
    p5.show(max_width=140)
    print(f"  {len(p5.fetchall())} zona(s) en alerta · respuesta en {(time.time() - t) * 1000:.0f} ms")


# --------------------------------------------------------------------------------------------

def demo_reintento():
    print("\n[reintento] El orquestador repite la carga de silver de ventas con el mismo lote de bronze:")
    antes = con.execute("SELECT count(*) FROM ventas").fetchall()[0][0]
    silver_ventas()
    print(f"  ventas en silver antes: {antes} · después: {con.execute('SELECT count(*) FROM ventas').fetchall()[0][0]} "
          "(MERGE por venta_id: actualiza, no duplica)")


def resumen_lago():
    print("\nEstructura del lago:")
    for raiz, carpetas, ficheros in sorted(os.walk(LAGO)):
        if "_delta_log" in raiz:
            continue
        datos = [f for f in ficheros if not f.startswith(".")]
        if datos:
            mb = sum(os.path.getsize(os.path.join(raiz, f)) for f in datos) / 1e6
            print(f"  {os.path.relpath(raiz, RAIZ):70} {len(datos):3} fichero(s) {mb:7.2f} MB")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--paso", choices=["bronze", "silver", "calidad", "gold", "preguntas"], default="preguntas")
    ap.add_argument("--reintento", action="store_true", help="repite la carga de silver de ventas (idempotencia)")
    ap.add_argument("--pregunta", choices=["P1", "P2", "P3", "P4", "P5"],
                    help="responde solo a esa pregunta sobre el lago ya construido")
    a = ap.parse_args()
    if a.pregunta:                          # consulta el lago existente, sin reconstruirlo
        global SOLO
        SOLO = a.pregunta
        for t in ["zonas", "puntos_venta", "productos", "pulseras", "recargas", "ventas", "lineas_venta",
                  "devoluciones", "eventos_pulsera", "lecturas_aforo"]:
            ver(t)
        paso_preguntas()
        return
    inicio = time.time()
    if not (DATOS / "manifiesto.json").exists():
        print("No hay datos: se ejecuta el generador (semilla 2027)")
        subprocess.run([sys.executable, str(RAIZ / "generador" / "genera_datos.py"), "--salida", str(DATOS)],
                       check=True, stdout=subprocess.DEVNULL)
    print(f"Datos de entrada: {json.load(open(DATOS / 'manifiesto.json'))['total_filas']:,} filas".replace(",", "."))
    if LAGO.exists():
        shutil.rmtree(LAGO)                 # el prototipo se construye siempre desde un lago vacío
    print(f"Lago vacío en {LAGO.relative_to(RAIZ)}/")
    orden = ["bronze", "silver", "calidad", "gold", "preguntas"]
    pasos = {"bronze": paso_bronze, "silver": paso_silver, "calidad": paso_calidad, "gold": paso_gold,
             "preguntas": paso_preguntas}
    for p in orden[: orden.index(a.paso) + 1]:
        pasos[p]()
    if a.reintento:
        demo_reintento()
    resumen_lago()
    print(f"\nTiempo total: {time.time() - inicio:.1f} s")


if __name__ == "__main__":
    main()
