# Diagramas y arquitectura

Los tres diagramas están hechos en draw.io. Los `.drawio` se abren y editan en https://app.diagrams.net o en la aplicación de escritorio; los `.png` y `.svg` son sus exportaciones.

| Fichero | Qué muestra |
|---|---|
| `er_chen` | Modelo entidad-relación de la parte operativa en notación de Chen: asistente, entrada, pulsera, recarga, venta, producto, punto de venta, zona y devolución, con sus cardinalidades |
| `modelo_logico` | Modelo relacional: las once tablas de PostgreSQL con claves primarias, ajenas y únicas. Las N:M se resuelven en `linea_venta` y `stock_pv` |
| `arquitectura` | Recorrido completo: operativo → ingesta → lago (bronze, silver, gold) → consumo |

## La arquitectura, pieza a pieza

- **Operativo.** PostgreSQL (Neon) guarda lo que mueve dinero; MongoDB (Atlas), la configuración, los eventos y las lecturas. Atienden la compra y la alerta de aforo, y no se les carga con análisis.
- **Ingesta.** Las tablas llegan por CDC de PostgreSQL, los eventos y las lecturas por una cola de eventos y la configuración con una exportación diaria. Todo va en micro-lotes de 15 minutos, porque P2 y P4 deciden refuerzos por franja de 15 minutos.
- **Lago.** Está en Amazon S3, en una región de la UE (los datos de asistentes son personales: RGPD).
  - **Bronze:** los ficheros tal como llegan, en `bronze/<fuente>/fecha_carga=…/`, para poder reprocesarlos.
  - **Silver:** tablas Delta con el esquema declarado, reglas de calidad y `MERGE` por clave. Las filas rechazadas van a `silver/_rechazos` con su motivo. Solo `eventos_pulsera` se particiona, por jornada (≈ 14 MB por partición con el volumen real).
  - **Puerta de calidad:** seis comprobaciones. Si una falla, gold no se regenera.
  - **Gold:** una tabla Parquet por pregunta (P2, P3 y P4).
- **Procesamiento.** DuckDB con deltalake en una sola máquina de 8 vCPU y 32 GB: una edición son 1,7 GB y cabe en memoria.
- **Consumo.** El cuadro de mando lee gold (P2, P3, P4) y atención al asistente consulta P1. La alerta de aforo (P5) va directa de Atlas, sin pasar por el lago.
- **Orquestación y catálogo.** Una tarea programada lanza `prototipo.py` cada 15 minutos durante el festival. Como solo hay un motor, el catálogo es el propio `_delta_log` de Delta y una convención de rutas.
