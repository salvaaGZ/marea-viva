# Modelo de documentos (MongoDB Atlas)

Base de datos `marea_viva` en Atlas. Aquí va lo que cambia de forma o llega en ráfagas; lo que mueve dinero está en PostgreSQL (`sql/`).

## Colecciones

| Colección | Documentos | Por qué en MongoDB |
|---|---|---|
| `puntos_venta` | 60 | Cada tipo tiene otra estructura: las barras, grifos y neveras; los food trucks, menú con alérgenos; la tienda, tallas |
| `eventos_pulsera` | 373 619 | Llegan en ráfagas, no se modifican y el firmware 2 cambió los nombres de los campos |
| `lecturas_aforo` | 16 678 | Serie temporal: una lectura por zona cada 30 s (colección *time series*, `timeField: ts`, `metaField: zona`) |

## Embebido o referencia

- **Embebidos** los productos con su precio, los grifos y el menú en el punto de venta: siempre se leen juntos, son pocos y no crecen.
- **Referencia** a `zona_id` y `producto_id`: esos maestros viven en PostgreSQL.
- **Un documento por evento**, con `pulsera_id`: embeberlos en la pulsera haría crecer el documento sin límite (40 por asistente y día).
- La zona, con su aforo, va **embebida** como metadato de cada lectura: P5 compara con el aforo sin `$lookup`.

## Ficheros

- `validador_puntos_venta.json`: `$jsonSchema` con los campos comunes y un `oneOf` por tipo. Una barra sin grifos ni neveras se rechaza con *Document failed validation*.
- `consultas.js`: prueba del validador y pipelines de P3 (afluencia por zona en franjas de 15 min), P5 (zonas por encima del 90 %) y los accesos de P1.
- `indice.js`: índice `{ pulsera_id: 1, ts: 1 }` con su `explain` antes y después.

## Resultados medidos en Atlas

| | Plan | Documentos examinados | Tiempo |
|---|---|---|---|
| P1 sin índice | SORT > COLLSCAN | 373 619 | 407 ms |
| P1 con `ix_pulsera_ts` | FETCH > IXSCAN | 41 | 2 ms |

- **P3:** el escenario principal llega a 7 210 personas (103 % de su aforo) y el escenario Duna, al 120 %.
- **P5:** a las 22:30 solo el escenario principal supera el 90 %, con 6 912 de 7 000 personas (98,7 %).

## Cómo ejecutarlo

Cargar las colecciones con `python cargas/cargar_mongo.py` (necesita `MONGODB_URI` en `.env`) o importar en Compass los ficheros que deja `python cargas/exportar_cargas.py` en `datos/carga/mongo/`. Después, en mongosh conectado a Atlas: `load("mongo/consultas.js")` y `load("mongo/indice.js")`.
