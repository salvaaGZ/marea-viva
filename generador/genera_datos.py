#!/usr/bin/env python3
"""Generador de datos sintéticos de Marea Viva (festival de música con pago cashless).

Simula UNA jornada del festival (sábado 10/07/2027, de 16:00 a 06:00) con 10 000 asistentes.
Cada asistente lleva una pulsera RFID: entra al recinto, se mueve entre zonas, recarga saldo,
compra en barras, food trucks y tiendas, y al terminar el festival pide la devolución del saldo.

Escribe en la carpeta de salida lo que llega al lago desde cada fuente:

  Fuente operativa (exportación de PostgreSQL, CSV)
    zonas.csv, puntos_venta.csv, productos.csv, asistentes.csv, pulseras.csv, stock.csv
    recargas.csv, ventas.csv, lineas_venta.csv, devoluciones.csv
  Fuentes semiestructuradas (JSON Lines)
    eventos_pulsera.jsonl   lectores de pulsera: entradas y salidas de zona y pagos
    lecturas_aforo.jsonl    sensores de aforo: una lectura por zona cada 30 s
    config_puntos_venta.jsonl  configuración de cada punto de venta (estructura distinta por tipo)
  manifiesto.json           filas de cada fichero y cuánta suciedad se ha metido, de cada tipo

Propiedades:
  1. REPRODUCIBLE: semilla fija (random.Random(semilla)); misma semilla, mismos ficheros.
  2. VEROSÍMIL: llegadas concentradas entre las 18:00 y las 22:00, desplazamientos hacia el
     escenario donde hay concierto, más ventas en barras que en tiendas, tres barras con poco
     personal que venden menos de lo que su zona permitiría.
  3. SUCIO A PROPÓSITO, y documentado en el manifiesto (duplicados, fechas en dos formatos,
     claves huérfanas, eventos tardíos, cambio de esquema en el firmware de los lectores,
     lecturas de sensor nulas o imposibles).

Solo usa la biblioteca estándar de Python 3.9 o posterior.

Uso:
    python generador/genera_datos.py                    # escala 1: 10 000 asistentes, carpeta datos/
    python generador/genera_datos.py --escala 0.1       # una décima parte, para probar
    python generador/genera_datos.py --salida otra --semilla 7
"""
import argparse
import csv
import json
import math
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

APERTURA = datetime(2027, 7, 10, 16, 0, 0)
CIERRE = datetime(2027, 7, 11, 6, 0, 0)
SEG_JORNADA = int((CIERRE - APERTURA).total_seconds())      # 14 h = 50 400 s
PASO_SENSOR = 30                                             # una lectura cada 30 s
EPOCA = datetime(1970, 1, 1)                                 # las horas son locales del festival, sin zona

# zona_id, nombre, tipo, aforo máximo (escalado a 10 000 asistentes), peso base de visita
ZONAS = [
    ("Z01", "Escenario Marea (principal)", "escenario", 7000, 10),
    ("Z02", "Escenario Faro", "escenario", 4500, 7),
    ("Z03", "Escenario Duna", "escenario", 3800, 5),
    ("Z04", "Carpa Electrónica", "escenario", 4000, 4),
    ("Z05", "Plaza de barras norte", "restauracion", 1500, 8),
    ("Z06", "Plaza de barras sur", "restauracion", 1400, 7),
    ("Z07", "Zona gastronómica", "restauracion", 1500, 7),
    ("Z08", "Acceso principal", "acceso", 1500, 1),
    ("Z09", "Tienda oficial", "merchandising", 500, 2),
    ("Z10", "Zona de descanso", "descanso", 1000, 4),
]
# Conciertos (zona, inicio, fin) en horas desde las 16:00: atraen público a su escenario.
CONCIERTOS = [
    ("Z02", 2.0, 3.0), ("Z01", 3.0, 4.25), ("Z03", 4.0, 5.0), ("Z02", 4.5, 5.5),
    ("Z01", 5.5, 7.0),                       # cabeza de cartel: 21:30-23:00
    ("Z03", 7.0, 8.0), ("Z02", 7.5, 8.5), ("Z01", 8.5, 10.0), ("Z04", 8.0, 14.0),
]
# Puntos de venta por zona: (barras, food trucks, tiendas)
PV_POR_ZONA = {"Z01": (8, 0, 0), "Z02": (6, 0, 0), "Z03": (4, 0, 0), "Z04": (4, 0, 0),
               "Z05": (7, 2, 0), "Z06": (7, 2, 0), "Z07": (0, 10, 0), "Z09": (0, 0, 8), "Z10": (0, 2, 0)}
# Barras con poco personal: atienden menos de lo que su zona permitiría (lo que busca P4).
BARRAS_LENTAS = {"PV03": 0.30, "PV19": 0.30, "PV28": 0.35}

PRODUCTOS = [
    # producto_id, nombre, categoría, precio, se vende en
    ("P01", "Cerveza 33 cl", "cerveza", 4.50, "barra"),
    ("P02", "Cerveza 50 cl", "cerveza", 6.50, "barra"),
    ("P03", "Cerveza sin alcohol", "cerveza", 4.00, "barra"),
    ("P04", "Refresco", "refresco", 3.50, "barra food_truck"),
    ("P05", "Agua 50 cl", "agua", 2.50, "barra food_truck"),
    ("P06", "Copa combinada", "copa", 9.00, "barra"),
    ("P07", "Vino blanco", "copa", 5.00, "barra"),
    ("P08", "Hamburguesa", "comida", 11.00, "food_truck"),
    ("P09", "Pizza (porción)", "comida", 6.00, "food_truck"),
    ("P10", "Bocadillo vegetal", "comida", 7.50, "food_truck"),
    ("P11", "Tacos (3 uds.)", "comida", 9.50, "food_truck"),
    ("P12", "Pulpo á feira", "comida", 12.00, "food_truck"),
    ("P13", "Camiseta oficial", "merch", 25.00, "tienda"),
    ("P14", "Sudadera oficial", "merch", 45.00, "tienda"),
    ("P15", "Gorra", "merch", 18.00, "tienda"),
    ("P16", "Vaso reutilizable", "merch", 3.00, "tienda barra"),
]
PESO_PRODUCTO = {"P01": 30, "P02": 18, "P03": 4, "P04": 14, "P05": 12, "P06": 10, "P07": 4,
                 "P08": 10, "P09": 12, "P10": 5, "P11": 8, "P12": 4,
                 "P13": 10, "P14": 4, "P15": 6, "P16": 6}
NOMBRES = ["Ana", "Luis", "Marta", "Pablo", "Lucía", "Javier", "Sara", "Diego", "Elena", "Hugo",
           "Carmen", "Iván", "Nerea", "Óscar", "Paula", "Raúl", "Noa", "Adrián", "Irene", "Bruno",
           "Uxía", "Brais", "Antía", "Xoán", "Iria", "Martín", "Alba", "Iago"]
APELLIDOS = ["García", "Fernández", "López", "Martínez", "Rodríguez", "Pérez", "Vázquez", "Rey",
             "Castro", "Otero", "Iglesias", "Seoane", "Varela", "Pardo", "Lorenzo", "Barreiro"]


def iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


def generar(salida: Path, escala: float, semilla: int) -> dict:
    rnd = random.Random(semilla)
    sucio = Counter()
    salida.mkdir(parents=True, exist_ok=True)
    n_asist = max(200, int(10000 * escala))
    factor_aforo = n_asist / 10000

    # --- Maestros ---------------------------------------------------------------------------
    zonas = [{"zona_id": z, "nombre": n, "tipo": t, "aforo_max": max(20, int(a * factor_aforo))}
             for z, n, t, a, _ in ZONAS]
    aforo = {z["zona_id"]: z["aforo_max"] for z in zonas}

    puntos, pv_de_zona, n = [], {}, 0
    for z, (b, f, t) in PV_POR_ZONA.items():
        for tipo, cuantos in (("barra", b), ("food_truck", f), ("tienda", t)):
            for _ in range(cuantos):
                n += 1
                pv = f"PV{n:02d}"
                etiqueta = {"barra": "Barra", "food_truck": "Food truck", "tienda": "Tienda"}[tipo]
                puntos.append({"punto_venta_id": pv, "nombre": f"{etiqueta} {pv[2:]}", "tipo": tipo,
                               "zona_id": z})
                pv_de_zona.setdefault(z, []).append(pv)
    tipo_pv = {p["punto_venta_id"]: p["tipo"] for p in puntos}
    productos = [{"producto_id": p, "nombre": nm, "categoria": c, "precio": pr}
                 for p, nm, c, pr, _ in PRODUCTOS]
    precio = {p: pr for p, _, _, pr, _ in PRODUCTOS}
    catalogo = {tp: [p for p, _, _, _, donde in PRODUCTOS if tp in donde.split()]
                for tp in ("barra", "food_truck", "tienda")}

    asistentes, pulseras = [], []
    for i in range(1, n_asist + 1):
        tipo_entrada = rnd.choices(["abono", "dia", "vip"], [55, 40, 5])[0]
        nac = datetime(1960, 1, 1) + timedelta(days=int(rnd.triangular(0, 17000, 14000)))
        email = f"asistente{i}@correo.example"
        if rnd.random() < 0.02:                 # nulo que dice la verdad: entrada de taquilla sin correo
            email = ""
            sucio["asistente_sin_email"] += 1
        asistentes.append({"asistente_id": i, "nombre": f"{rnd.choice(NOMBRES)} {rnd.choice(APELLIDOS)}",
                           "email": email, "fecha_nacimiento": nac.date().isoformat(),
                           "tipo_entrada": tipo_entrada})
        activ = APERTURA - timedelta(days=rnd.randint(0, 1), minutes=rnd.randint(0, 600))
        pulseras.append({"pulsera_id": f"MV-{i:07d}", "asistente_id": i,
                         "fecha_activacion": activ.strftime("%Y-%m-%d %H:%M:%S")})


    # --- Configuración de los puntos de venta (documentos con estructura distinta) ---------
    configs = []
    for p in puntos:
        doc = {"_id": p["punto_venta_id"], "nombre": p["nombre"], "tipo": p["tipo"], "zona_id": p["zona_id"],
               "terminales": rnd.randint(1, 4), "personal_turno": rnd.randint(2, 6),
               "productos": [{"producto_id": x, "precio": precio[x]} for x in catalogo[p["tipo"]]],
               "version": 1}
        if p["punto_venta_id"] in BARRAS_LENTAS:
            doc["personal_turno"] = 1
            doc["terminales"] = 1
        if p["tipo"] == "barra":
            doc["grifos"] = [{"grifo": g + 1, "producto_id": rnd.choice(["P01", "P02", "P03"]),
                              "barril_litros": rnd.choice([30, 50])} for g in range(rnd.randint(2, 6))]
            doc["neveras"] = rnd.randint(1, 3)
        elif p["tipo"] == "food_truck":
            doc["menu"] = [{"producto_id": x, "alergenos": rnd.sample(
                ["gluten", "lactosa", "huevo", "soja", "moluscos", "frutos secos", "mostaza"], rnd.randint(0, 3))}
                for x in catalogo["food_truck"] if precio[x] > 5]
            doc["licencia_sanitaria"] = f"RS-{rnd.randint(10000, 99999)}"
            doc["toma_electrica_kw"] = rnd.choice([16, 32])
        else:
            doc["tallas"] = {x: ["S", "M", "L", "XL"] for x in ("P13", "P14")}
            doc["tallas"]["P15"] = ["única"]
            doc["acepta_tarjeta_bancaria"] = True
        if rnd.random() < 0.1:                  # cambio de esquema: la versión 2 añade horario
            doc["version"] = 2
            doc["horario"] = {"apertura": "16:00", "cierre": rnd.choice(["02:00", "04:00", "06:00"])}
            sucio["config_version_2"] += 1
        configs.append(doc)

    # --- Simulación de la jornada de cada asistente -----------------------------------------
    def concierto_en(z, h):
        return any(cz == z and a <= h < b for cz, a, b in CONCIERTOS)

    def siguiente_zona(h, actual):
        pesos = []
        for z, _, tipo, _, base in ZONAS:
            w = base
            if concierto_en(z, h):
                w *= 3 if z == "Z01" else 2.5
            elif tipo == "escenario":
                w *= 0.4
            if z == "Z08":
                w = 0.2
            if z == actual:
                w = 0
            if h > 9.5 and z == "Z04":           # de madrugada, la carpa electrónica manda
                w *= 4
            pesos.append(w)
        return rnd.choices([z[0] for z in ZONAS], pesos)[0]

    slots = SEG_JORNADA // PASO_SENSOR
    ocupacion = {z: [0] * (slots + 1) for z in aforo}
    eventos, recargas, ventas, lineas, devoluciones = [], [], [], [], []
    lectores = {z: [f"L-{z[1:]}{k}" for k in range(1, 5)] for z in aforo}
    LECTORES_V2 = {"Z05", "Z06", "Z07"}         # firmware nuevo: otra forma de la marca de tiempo
    n_ev = n_venta = n_rec = 0
    saldos = {}

    def evento(pulsera, tipo, zona, t, pv=None, importe=None):
        nonlocal n_ev
        n_ev += 1
        lector = rnd.choice(lectores[zona])
        if zona in LECTORES_V2:
            ev = {"id": f"E{n_ev:08d}", "pulsera": pulsera, "evento": tipo, "zona": zona,
                  "lector": lector, "t_ms": int((t - EPOCA).total_seconds() * 1000), "fw": 2}
            sucio["evento_firmware_v2"] += 1
        else:
            ev = {"evento_id": f"E{n_ev:08d}", "pulsera_id": pulsera, "tipo": tipo, "zona_id": zona,
                  "lector_id": lector, "ts": iso(t), "fw": 1}
        if pv:
            ev["punto_venta_id"] = pv
            ev["importe"] = importe
        eventos.append((t, ev))

    for a, pul in zip(asistentes, pulseras):
        pid = pul["pulsera_id"]
        saldo = 0.0
        if rnd.random() < 0.45:                 # recarga online antes del festival
            n_rec += 1
            imp = rnd.choice([20, 30, 50, 50, 100])
            t = APERTURA - timedelta(days=rnd.randint(1, 20), minutes=rnd.randint(0, 1440))
            recargas.append({"recarga_id": n_rec, "pulsera_id": pid, "fecha_hora": t, "importe": imp,
                             "canal": "online"})
            saldo += imp
        llegada = APERTURA + timedelta(hours=rnd.triangular(0, 7, 3.2))
        horas_dentro = rnd.triangular(3, 12, 8)
        salida_rec = min(CIERRE - timedelta(minutes=8), llegada + timedelta(hours=horas_dentro))
        # estancias: (zona, inicio, fin)
        estancias, t, zona = [], llegada, "Z08"
        while t < salida_rec:
            h = (t - APERTURA).total_seconds() / 3600
            if zona == "Z08" and not estancias:
                dur = timedelta(minutes=rnd.uniform(3, 12))
            elif concierto_en(zona, h) and ZONAS[int(zona[1:]) - 1][2] == "escenario":
                fin_c = min(b for cz, a2, b in CONCIERTOS if cz == zona and a2 <= h < b)
                dur = timedelta(hours=max(0.1, fin_c - h)) + timedelta(minutes=rnd.uniform(0, 10))
                dur = min(dur, timedelta(minutes=rnd.uniform(40, 110)))
            else:
                dur = timedelta(minutes=rnd.lognormvariate(math.log(22), 0.55))
            fin = min(salida_rec, t + dur)
            estancias.append((zona, t, fin))
            t = fin
            zona = siguiente_zona((t - APERTURA).total_seconds() / 3600, zona)
        estancias.append(("Z08", salida_rec, salida_rec + timedelta(minutes=rnd.uniform(2, 6))))
        for z, ini, fin in estancias:
            evento(pid, "entrada_zona", z, ini)
            evento(pid, "salida_zona", z, fin)
            s0 = max(0, int((ini - APERTURA).total_seconds() // PASO_SENSOR))
            s1 = min(slots, int((fin - APERTURA).total_seconds() // PASO_SENSOR))
            ocupacion[z][s0] += 1
            if s1 + 1 <= slots:
                ocupacion[z][s1 + 1] -= 1

        # compras: unas 8 por asistente, en estancias de zonas con puntos de venta
        con_pv = [(z, i, f) for z, i, f in estancias if z in pv_de_zona and (f - i).total_seconds() > 60]
        n_compras = min(len(con_pv) * 3, max(0, int(rnd.gauss(8, 3))))
        momentos = []
        for _ in range(n_compras):
            z, ini, fin = rnd.choice(con_pv)
            pvs = pv_de_zona[z]
            pesos = [BARRAS_LENTAS.get(p, 1.0) * (0.35 if tipo_pv[p] == "tienda" else 1.0) for p in pvs]
            pv = rnd.choices(pvs, pesos)[0]
            momentos.append((ini + (fin - ini) * rnd.random(), z, pv))
        for tc, z, pv in sorted(momentos):
            n_lin = rnd.choices([1, 2, 3], [60, 30, 10])[0]
            cat = catalogo[tipo_pv[pv]]
            elegidos = rnd.sample(cat, min(n_lin, len(cat))) if n_lin > 1 else \
                rnd.choices(cat, [PESO_PRODUCTO[x] for x in cat])
            filas = [(x, rnd.choices([1, 2, 3, 4], [80, 15, 4, 1])[0] if tipo_pv[pv] != "tienda" else 1)
                     for x in elegidos]
            total = round(sum(precio[x] * c for x, c in filas), 2)
            if saldo < total:                   # recarga en taquilla o desde la app, justo antes
                imp = 20
                while saldo + imp < total:
                    imp += 10
                imp = rnd.choice([imp, imp + 10, imp + 30])
                n_rec += 1
                tr = tc - timedelta(minutes=rnd.uniform(1, 15))
                recargas.append({"recarga_id": n_rec, "pulsera_id": pid, "fecha_hora": tr, "importe": imp,
                                 "canal": rnd.choices(["app", "taquilla"], [65, 35])[0]})
                saldo += imp
            saldo = round(saldo - total, 2)
            n_venta += 1
            ventas.append({"venta_id": n_venta, "pulsera_id": pid, "punto_venta_id": pv,
                           "fecha_hora": tc, "importe_total": total})
            for k, (x, c) in enumerate(filas, 1):
                lineas.append({"venta_id": n_venta, "linea": k, "producto_id": x, "cantidad": c,
                               "precio_unitario": precio[x]})
            evento(pid, "pago", z, tc, pv, total)
        saldos[pid] = saldo

    # --- Stock al cierre: lo que queda en cada punto de venta (nunca negativo) -------------------
    vendido = Counter()
    for ln in lineas:
        vendido[(ventas[ln["venta_id"] - 1]["punto_venta_id"], ln["producto_id"])] += ln["cantidad"]
    stock = [{"punto_venta_id": pv, "producto_id": p, "unidades_inicio": vendido[(pv, p)] + rnd.randint(40, 400),
              "unidades_cierre": 0} for pv in tipo_pv for p in catalogo[tipo_pv[pv]]]
    for s_ in stock:
        s_["unidades_cierre"] = s_["unidades_inicio"] - vendido[(s_["punto_venta_id"], s_["producto_id"])]

    # --- Devoluciones de saldo, del 12 al 25 de julio --------------------------------------------
    n_dev = 0
    for pid, s in saldos.items():
        if s > 0 and rnd.random() < 0.65:
            n_dev += 1
            t = CIERRE + timedelta(days=rnd.randint(1, 14), minutes=rnd.randint(0, 1440))
            devoluciones.append({"devolucion_id": n_dev, "pulsera_id": pid, "fecha_hora": t,
                                 "importe": round(s - (1.0 if s > 1 else 0), 2), "comision": 1.0 if s > 1 else 0})

    # --- Lecturas de los sensores de aforo ------------------------------------------------------
    lecturas, n_lec = [], 0
    for z in aforo:
        acum = 0
        for s in range(slots):
            acum += ocupacion[z][s]
            t = APERTURA + timedelta(seconds=s * PASO_SENSOR, milliseconds=rnd.randint(0, 900))
            medido = max(0, round(acum * rnd.gauss(1.0, 0.03)))
            n_lec += 1
            lec = {"lectura_id": f"S{n_lec:07d}", "sensor_id": f"SA-{z}", "zona_id": z, "ts": iso(t),
                   "ocupacion": medido, "bateria": round(100 - s / slots * rnd.uniform(20, 40), 1)}
            r = rnd.random()
            if r < 0.005:                       # el sensor no pudo contar: nulo
                lec["ocupacion"] = None
                sucio["lectura_nula"] += 1
            elif r < 0.007:                     # lectura imposible (reinicio del sensor)
                lec["ocupacion"] = rnd.choice([-1, 65535])
                sucio["lectura_imposible"] += 1
            lecturas.append(lec)
            if rnd.random() < 0.004:            # reenvío de la misma lectura
                lecturas.append(dict(lec))
                sucio["lectura_duplicada"] += 1

    # --- Suciedad de las exportaciones operativas --------------------------------------------
    def fmt(t, europeo=False):
        return t.strftime("%d/%m/%Y %H:%M:%S") if europeo else t.strftime("%Y-%m-%d %H:%M:%S")

    ventas_csv = []
    for v in ventas:
        fila = dict(v)
        europeo = tipo_pv[v["punto_venta_id"]] == "food_truck" and rnd.random() < 0.15
        if europeo:                             # TPV antiguo de los food trucks: fecha europea
            sucio["venta_fecha_europea"] += 1
        fila["fecha_hora"] = fmt(v["fecha_hora"], europeo)
        ventas_csv.append(fila)
        if rnd.random() < 0.006:                # el TPV sin conexión reenvía la venta
            ventas_csv.append(dict(fila))
            sucio["venta_duplicada"] += 1
    recargas_csv = []
    for r in recargas:
        fila = dict(r, fecha_hora=fmt(r["fecha_hora"]))
        recargas_csv.append(fila)
        if rnd.random() < 0.002:                # recarga de prueba en taquilla con una pulsera que no existe
            n_rec += 1
            recargas_csv.append(dict(fila, recarga_id=n_rec, pulsera_id=f"MV-9{rnd.randint(0, 999999):06d}",
                                     canal="taquilla"))
            sucio["recarga_pulsera_huerfana"] += 1
    lineas_csv = []
    for ln in lineas:
        fila = dict(ln)
        if rnd.random() < 0.001:                # producto dado de baja en el maestro
            fila["producto_id"] = "P99"
            sucio["linea_producto_huerfano"] += 1
        lineas_csv.append(fila)
    devol_csv = [dict(d, fecha_hora=fmt(d["fecha_hora"])) for d in devoluciones]

    # eventos: duplicados, tardíos, pulseras huérfanas y orden de llegada
    eventos_salida = []
    for t, ev in eventos:
        llegada = t
        if rnd.random() < 0.03:                 # el lector perdió la conexión: llega horas después
            llegada = t + timedelta(minutes=rnd.randint(20, 240))
            ev["ts_llegada"] = iso(llegada)
            sucio["evento_tardio"] += 1
        if rnd.random() < 0.003:                # pulsera de personal o de pruebas, no está en el maestro
            clave = "pulsera" if "pulsera" in ev else "pulsera_id"
            ev[clave] = f"STAFF-{rnd.randint(1, 400):04d}"
            sucio["evento_pulsera_huerfana"] += 1
        eventos_salida.append((llegada, ev))
        if rnd.random() < 0.01:                 # el lector reenvía el evento
            eventos_salida.append((llegada + timedelta(seconds=rnd.randint(1, 30)), dict(ev)))
            sucio["evento_duplicado"] += 1
    eventos_salida.sort(key=lambda x: x[0])     # llegan en orden de llegada, no de evento

    # --- Escritura ----------------------------------------------------------------------------
    def escribir_csv(nombre, filas):
        with open(salida / nombre, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(filas[0].keys()))
            w.writeheader()
            w.writerows(filas)

    def escribir_jsonl(nombre, docs):
        with open(salida / nombre, "w", encoding="utf-8") as f:
            for d in docs:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")

    escribir_csv("zonas.csv", zonas)
    escribir_csv("puntos_venta.csv", puntos)
    escribir_csv("productos.csv", productos)
    escribir_csv("asistentes.csv", asistentes)
    escribir_csv("pulseras.csv", pulseras)
    escribir_csv("stock.csv", stock)
    escribir_csv("recargas.csv", recargas_csv)
    escribir_csv("ventas.csv", ventas_csv)
    escribir_csv("lineas_venta.csv", lineas_csv)
    escribir_csv("devoluciones.csv", devol_csv)
    escribir_jsonl("eventos_pulsera.jsonl", [e for _, e in eventos_salida])
    escribir_jsonl("lecturas_aforo.jsonl", lecturas)
    escribir_jsonl("config_puntos_venta.jsonl", configs)

    filas = {"zonas.csv": len(zonas), "puntos_venta.csv": len(puntos), "productos.csv": len(productos),
             "asistentes.csv": len(asistentes), "pulseras.csv": len(pulseras), "stock.csv": len(stock),
             "recargas.csv": len(recargas_csv), "ventas.csv": len(ventas_csv),
             "lineas_venta.csv": len(lineas_csv), "devoluciones.csv": len(devol_csv),
             "eventos_pulsera.jsonl": len(eventos_salida), "lecturas_aforo.jsonl": len(lecturas),
             "config_puntos_venta.jsonl": len(configs)}
    manifiesto = {"semilla": semilla, "escala": escala, "jornada": APERTURA.date().isoformat(),
                  "filas": filas, "total_filas": sum(filas.values()),
                  "suciedad": dict(sorted(sucio.items()))}
    with open(salida / "manifiesto.json", "w", encoding="utf-8") as f:
        json.dump(manifiesto, f, ensure_ascii=False, indent=2)
    return manifiesto


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--salida", default="datos", help="carpeta de salida (se crea si no existe)")
    p.add_argument("--escala", type=float, default=1.0, help="1 = 10 000 asistentes (unas 650 000 filas)")
    p.add_argument("--semilla", type=int, default=2027, help="semilla del generador (misma semilla, mismos datos)")
    a = p.parse_args()
    m = generar(Path(a.salida), a.escala, a.semilla)
    print(json.dumps(m, ensure_ascii=False, indent=2))
