-- =============================================================================================
-- Marea Viva · Consultas sobre el modelo operativo (PostgreSQL, Neon)
-- =============================================================================================
SET search_path TO marea_viva;

-- ---------------------------------------------------------------------------------------------
-- Consulta 1 · P1 (detalle): movimientos de saldo de una pulsera en orden cronológico, con el
-- saldo acumulado tras cada uno y el saldo final (reclamaciones y devoluciones).
-- CTE + UNION ALL de las tres tablas de movimientos + LEFT JOIN al punto de venta
-- + función de ventana SUM() OVER (ORDER BY ...) para el saldo acumulado.
-- (Los accesos a zonas no están aquí: son eventos de los lectores y se consultan en MongoDB.)
-- ---------------------------------------------------------------------------------------------
WITH movimientos AS (
    SELECT r.fecha_hora, 'recarga ' || r.canal AS movimiento, NULL AS punto_venta, r.importe
    FROM recarga r
    WHERE r.pulsera_id = 'MV-0004242'
    UNION ALL
    SELECT v.fecha_hora, 'compra', pv.nombre, -v.importe_total
    FROM venta v
    LEFT JOIN punto_venta pv ON pv.punto_venta_id = v.punto_venta_id
    WHERE v.pulsera_id = 'MV-0004242'
    UNION ALL
    SELECT d.fecha_hora, 'devolución', NULL, -(d.importe + d.comision)
    FROM devolucion d
    WHERE d.pulsera_id = 'MV-0004242'
)
SELECT m.fecha_hora,
       m.movimiento,
       m.punto_venta,
       m.importe,
       sum(m.importe) OVER (ORDER BY m.fecha_hora ROWS UNBOUNDED PRECEDING) AS saldo_acumulado,
       p.saldo AS saldo_en_pulsera
FROM movimientos m
CROSS JOIN (SELECT saldo FROM pulsera WHERE pulsera_id = 'MV-0004242') p
ORDER BY m.fecha_hora;

-- ---------------------------------------------------------------------------------------------
-- Consulta 2 · P2 (resumen): ventas totales y ticket medio por punto de venta, categoría,
-- jornada y franja horaria, con el puesto de cada punto de venta dentro de su categoría y franja.
-- INNER JOIN de cuatro tablas + agregación + CTE + función de ventana RANK().
-- ---------------------------------------------------------------------------------------------
WITH lineas AS (
    SELECT v.venta_id,
           v.punto_venta_id,
           pv.tipo AS tipo_pv,
           p.categoria,
           (v.fecha_hora - INTERVAL '6 hours')::DATE AS jornada,
           CASE WHEN extract(hour FROM v.fecha_hora) BETWEEN 16 AND 19 THEN '1 tarde (16-20)'
                WHEN extract(hour FROM v.fecha_hora) BETWEEN 20 AND 23 THEN '2 noche (20-24)'
                WHEN extract(hour FROM v.fecha_hora) BETWEEN 0 AND 2  THEN '3 madrugada (0-3)'
                ELSE '4 cierre (3-6)' END AS franja,
           l.cantidad * l.precio_unitario AS importe
    FROM venta v
    INNER JOIN linea_venta l  ON l.venta_id = v.venta_id
    INNER JOIN producto p     ON p.producto_id = l.producto_id
    INNER JOIN punto_venta pv ON pv.punto_venta_id = v.punto_venta_id
),
resumen AS (
    SELECT jornada, franja, punto_venta_id, tipo_pv, categoria,
           count(DISTINCT venta_id) AS ventas,
           sum(importe) AS importe,
           round(sum(importe) / count(DISTINCT venta_id), 2) AS ticket_medio
    FROM lineas
    GROUP BY jornada, franja, punto_venta_id, tipo_pv, categoria
)
SELECT jornada, franja, punto_venta_id, tipo_pv, categoria, ventas, importe, ticket_medio,
       rank() OVER (PARTITION BY jornada, franja, categoria ORDER BY importe DESC) AS puesto_en_categoria
FROM resumen
ORDER BY jornada, franja, categoria, puesto_en_categoria;

-- ---------------------------------------------------------------------------------------------
-- Compra atómica (registrar_venta): una que cabe en el saldo y otra que no.
-- ---------------------------------------------------------------------------------------------
-- SELECT pulsera_id, saldo FROM pulsera WHERE pulsera_id = 'MV-0000007';
-- SELECT registrar_venta('MV-0000007', 'PV01', '[{"producto_id": "P01", "cantidad": 2}]');
-- SELECT registrar_venta('MV-0000007', 'PV01', '[{"producto_id": "P06", "cantidad": 20}]');
--   -> ERROR: new row for relation "pulsera" violates check constraint "pulsera_saldo_check"
