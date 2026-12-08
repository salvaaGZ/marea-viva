# Marea Viva · Solución de datos para un festival con pago cashless

Proyecto final (AE03) de *Base de Datos y Big Data* (UIE, curso 2026-27), grupo 1.

Marea Viva es un festival de música de tres días con 25 000 asistentes al día. Cada asistente paga y entra en las zonas con una pulsera RFID. La solución guarda las operaciones con saldo en **PostgreSQL**, la configuración de los puntos de venta y los eventos en **MongoDB**, y analiza todo en un **lago de datos bronze / silver / gold** procesado con **DuckDB** y **Delta Lake**.

## Requisitos

- Python 3.10 o posterior (probado con 3.12)
- Paquetes de `requirements.txt`: `duckdb`, `deltalake` y `pyarrow` para el prototipo; `psycopg`, `pymongo` y `python-dotenv` solo para las cargas a Neon y Atlas.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Ejecutar el prototipo (un solo comando, desde un lago vacío)

```bash
python prototipo.py
```

El script hace todo esto:

1. Si no existe la carpeta `datos/`, la crea con el generador: `python generador/genera_datos.py`, semilla 2027, unas 645 000 filas y 67 MB.
2. Borra `lago/` y lo construye desde cero:
   - **bronze**: los ficheros tal como llegan de cada fuente.
   - **silver**: tablas Delta con su esquema, reglas de calidad y MERGE por clave.
   - **calidad**: una puerta que detiene la ejecución si alguna comprobación falla.
   - **gold**: tres tablas Parquet.
3. Responde a las cinco preguntas de negocio.

Opciones:

- `python prototipo.py --reintento`: además, repite la carga de silver de ventas para demostrar que el MERGE es idempotente.
- `python prototipo.py --paso silver`: ejecuta solo hasta ese paso.
- `python generador/genera_datos.py --escala 0.1`: genera una décima parte de los datos.

## Las cinco preguntas

| | Tipo | Pregunta |
|---|---|---|
| P1 | Detalle | ¿Qué recargas, compras y accesos ha hecho la pulsera X, en orden, y cuál es su saldo final? |
| P2 | Resumen | ¿Cuáles son las ventas totales y el ticket medio por punto de venta, categoría, jornada y franja horaria? |
| P3 | Resumen | ¿Cuál es la afluencia media por zona en franjas de 15 minutos, y el pico máximo de cada día? |
| P4 | Cruce | ¿Qué barras, en la hora punta de su zona, venden por asistente menos del 60 % que las demás barras de la zona? |
| P5 | Segundos | ¿Qué zonas superan en este momento el 90 % de su aforo máximo? |

## Modelos operativo y de documentos (Neon y Atlas)

Las cadenas de conexión se guardan en un fichero `.env` (ver `.env.example`). Ese fichero no se sube al repositorio.

```bash
cp .env.example .env              # y rellenar DATABASE_URL y MONGODB_URI
python prototipo.py               # las cargas leen las tablas de silver
python cargas/cargar_neon.py      # crea las tablas (sql/01_ddl.sql) en tu esquema de Neon y las carga
python cargas/cargar_mongo.py     # colecciones puntos_venta (con validador), eventos_pulsera y lecturas_aforo
```

- `sql/01_ddl.sql`: tablas, claves, restricciones y la función `registrar_venta`, que hace la compra atómica (descuenta saldo y stock en una sola transacción).
- `sql/02_consultas.sql`: consultas de P1 y P2.
- `mongo/consultas.js`: prueba del validador y pipelines de P3, P5 y P1 (accesos).
- `mongo/indice.js`: índice `{ pulsera_id: 1, ts: 1 }` con su `explain` antes y después.

## Estructura del repositorio

```
generador/genera_datos.py     generador sintético reproducible y sucio a propósito
prototipo.py                  lago bronze -> silver -> gold y las cinco preguntas
cargas/                       carga de Neon (PostgreSQL) y Atlas (MongoDB) desde silver
sql/                          DDL y consultas del modelo relacional
mongo/                        validador, pipelines e índice del modelo de documentos
docs/                         diagramas E-R, relacional y de arquitectura en draw.io (.drawio editable + PNG y SVG)
```

## Documentación

- [`docs/supuestos_y_decisiones.md`](docs/supuestos_y_decisiones.md): supuestos de volumen y resumen de las decisiones de diseño.
- [`docs/README.md`](docs/README.md): explicación de los diagramas y de la arquitectura.
- [`mongo/README.md`](mongo/README.md): colecciones, decisiones de modelado y resultados medidos en Atlas.
- [`docs/demo_prototipo.md`](docs/demo_prototipo.md): guía de la demostración y prueba desde un clon limpio.

Los datos (`datos/`) y el lago (`lago/`) no se suben: se regeneran con los comandos de arriba.
