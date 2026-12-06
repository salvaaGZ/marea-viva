-- =============================================================================================
-- Marea Viva · Compra atómica con registrar_venta (saldo y stock en una sola transacción)
-- =============================================================================================
-- Saldo de la pulsera antes de comprar
SELECT pulsera_id, estado, saldo FROM pulsera WHERE pulsera_id = 'MV-0000003';

-- 1) Dos cervezas de 4,50 €: cabe en el saldo, se registra la venta y se descuentan saldo y stock
SELECT registrar_venta('MV-0000003', 'PV01', '[{"producto_id": "P01", "cantidad": 2}]') AS venta_id;
SELECT pulsera_id, saldo FROM pulsera WHERE pulsera_id = 'MV-0000003';

-- 2) Veinte copas de 9 €: no cabe en el saldo, salta CHECK (saldo >= 0) y no queda nada a medias
SELECT registrar_venta('MV-0000003', 'PV01', '[{"producto_id": "P06", "cantidad": 20}]') AS venta_id;
