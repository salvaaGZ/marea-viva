# Supuestos de volumen y decisiones de diseño

Resumen de las secciones 1 y 6 de la memoria: de dónde salen las cifras del caso y qué se decidió con ellas.

## Supuesto de volumen (negocio real)

Parámetros: 3 días de festival, 25 000 asistentes al día, 40 eventos de pulsera por asistente y día, 8 compras por asistente y día (1,5 líneas de media) y 10 zonas con un sensor que lee cada 30 s durante 14 horas (16:00 a 06:00).

| Fuente | Registros al día | Tamaño | GB al día |
|---|---|---|---|
| Eventos de pulsera | 25 000 × 40 = 1 000 000 | ≈ 500 B | ≈ 0,50 |
| Lecturas de aforo | 10 × 2/min × 60 × 14 ≈ 16 800 | ≈ 300 B | ≈ 0,005 |
| Ventas (cabecera) | 25 000 × 8 = 200 000 | ≈ 150 B | ≈ 0,03 |
| Líneas de venta | 200 000 × 1,5 = 300 000 | ≈ 100 B | ≈ 0,03 |
| Recargas, devoluciones, maestros | < 100 000 | — | < 0,01 |
| **Total** | **≈ 1,6 millones** | | **≈ 0,6 GB al día, ≈ 1,7 GB por edición** |

Comprobación con el prototipo: 378 541 eventos ocupan 60,9 MB en JSON Lines (161 B por evento) y 5,16 MB en Parquet (14 B por evento), unas once veces menos.

## ¿Es Big Data?

- **Ventana:** no. El lago se construye en menos de un segundo con una jornada a escala 0,4.
- **Memoria:** no. Diez ediciones son unos 17 GB y caben en una máquina de 32 GB.
- **Forma:** solo en parte. Son tres formas conocidas y hay un cambio de firmware.
- **Velocidad:** solo en el pico, unos 200 eventos por segundo al acabar el concierto principal.

Conclusión: cabe en una máquina. Se diseña con capas y formato de tabla para que pueda crecer × 10 sin rehacerse.

## Decisiones (puntuación de 1 a 5, media ponderada)

| Decisión | Elegida | Descartada | Habría ganado si… |
|---|---|---|---|
| Bases operativas | PostgreSQL + MongoDB (4,40) | Todo en PostgreSQL con JSONB (4,10) | El equipo fuera muy pequeño o no hubiera formas variables |
| Formato de silver | Delta Lake (4,60) | Apache Iceberg (4,00) | Hubiera varios motores y un catálogo común |
| Lotes o flujo | Micro-lotes de 15 min + P5 en Atlas (4,40) | Kafka + Spark (2,85) | El pico llegara a 2 000 eventos/s o hubiera alertas que cruzan flujos |
| Motor del lago | DuckDB en una máquina | Spark | Hubiera que reprocesar cientos de GB de histórico (× 10) |
