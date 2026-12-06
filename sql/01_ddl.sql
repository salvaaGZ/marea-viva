-- =============================================================================================
-- Marea Viva · Modelo operativo relacional (PostgreSQL 16, Neon)
-- Parte transaccional: asistentes y entradas, pulseras con su saldo, recargas, ventas con sus
-- líneas, stock por punto de venta y devoluciones. Tercera forma normal salvo pulsera.saldo,
-- que se guarda a propósito (ver memoria, sección 2.2).
-- =============================================================================================
-- Se crea en el esquema de trabajo de la conexión. En el Neon del curso cada alumno solo puede
-- escribir en su esquema personal (no tiene permiso CREATE en la base de datos), así que las tablas
-- van ahí. Con permisos, antes de ejecutarlo: CREATE SCHEMA marea_viva; SET search_path TO marea_viva;
DROP FUNCTION IF EXISTS registrar_venta(VARCHAR, VARCHAR, JSONB);
DROP TABLE IF EXISTS devolucion, linea_venta, venta, recarga, pulsera, entrada, asistente, stock_pv,
                     producto, punto_venta, zona CASCADE;

CREATE TABLE zona (
    zona_id      VARCHAR(4)   PRIMARY KEY,
    nombre       VARCHAR(60)  NOT NULL UNIQUE,
    tipo         VARCHAR(15)  NOT NULL
                 CHECK (tipo IN ('escenario', 'restauracion', 'acceso', 'merchandising', 'descanso')),
    aforo_max    INTEGER      NOT NULL CHECK (aforo_max > 0)          -- lo fija el plan de seguridad
);

CREATE TABLE punto_venta (
    punto_venta_id VARCHAR(5)  PRIMARY KEY,
    nombre         VARCHAR(60) NOT NULL,
    tipo           VARCHAR(10) NOT NULL CHECK (tipo IN ('barra', 'food_truck', 'tienda')),
    zona_id        VARCHAR(4)  NOT NULL REFERENCES zona (zona_id)
);

CREATE TABLE producto (
    producto_id  VARCHAR(4)   PRIMARY KEY,
    nombre       VARCHAR(60)  NOT NULL UNIQUE,
    categoria    VARCHAR(10)  NOT NULL
                 CHECK (categoria IN ('cerveza', 'refresco', 'agua', 'copa', 'comida', 'merch')),
    precio       NUMERIC(8,2) NOT NULL CHECK (precio > 0)
);

-- Stock de cada producto en cada punto de venta: nunca puede quedar por debajo de cero.
CREATE TABLE stock_pv (
    punto_venta_id VARCHAR(5) NOT NULL REFERENCES punto_venta (punto_venta_id),
    producto_id    VARCHAR(4) NOT NULL REFERENCES producto (producto_id),
    unidades       INTEGER    NOT NULL CHECK (unidades >= 0),
    PRIMARY KEY (punto_venta_id, producto_id)
);

CREATE TABLE asistente (
    asistente_id     INTEGER      PRIMARY KEY,
    nombre           VARCHAR(80)  NOT NULL,
    email            VARCHAR(120) UNIQUE,                               -- nulo: entrada de taquilla sin correo
    fecha_nacimiento DATE         NOT NULL CHECK (fecha_nacimiento <= DATE '2011-07-10')   -- +16 años
);

CREATE TABLE entrada (
    entrada_id   INTEGER      PRIMARY KEY,
    asistente_id INTEGER      NOT NULL REFERENCES asistente (asistente_id),
    tipo         VARCHAR(5)   NOT NULL CHECK (tipo IN ('abono', 'dia', 'vip')),
    precio       NUMERIC(8,2) NOT NULL CHECK (precio >= 0)
);

-- La pulsera se activa con una entrada (1:1). El saldo nunca puede ser negativo.
CREATE TABLE pulsera (
    pulsera_id       VARCHAR(12)  PRIMARY KEY,
    entrada_id       INTEGER      NOT NULL UNIQUE REFERENCES entrada (entrada_id),
    fecha_activacion TIMESTAMP    NOT NULL,
    saldo            NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (saldo >= 0),
    estado           VARCHAR(10)  NOT NULL DEFAULT 'activa' CHECK (estado IN ('activa', 'bloqueada', 'devuelta'))
);

CREATE TABLE recarga (
    recarga_id   BIGINT       PRIMARY KEY,
    pulsera_id   VARCHAR(12)  NOT NULL REFERENCES pulsera (pulsera_id),
    fecha_hora   TIMESTAMP    NOT NULL,
    importe      NUMERIC(8,2) NOT NULL CHECK (importe > 0 AND importe <= 500),   -- tope antifraude
    canal        VARCHAR(8)   NOT NULL CHECK (canal IN ('online', 'app', 'taquilla'))
);

CREATE TABLE venta (
    venta_id       BIGINT        PRIMARY KEY,
    pulsera_id     VARCHAR(12)   NOT NULL REFERENCES pulsera (pulsera_id),
    punto_venta_id VARCHAR(5)    NOT NULL REFERENCES punto_venta (punto_venta_id),
    fecha_hora     TIMESTAMP     NOT NULL,
    importe_total  NUMERIC(10,2) NOT NULL CHECK (importe_total > 0)      -- lo cobrado (queda en el ticket)
);

CREATE TABLE linea_venta (
    venta_id        BIGINT       NOT NULL REFERENCES venta (venta_id) ON DELETE CASCADE,
    linea           SMALLINT     NOT NULL CHECK (linea > 0),
    producto_id     VARCHAR(4)   NOT NULL REFERENCES producto (producto_id),
    cantidad        SMALLINT     NOT NULL CHECK (cantidad BETWEEN 1 AND 20),
    precio_unitario NUMERIC(8,2) NOT NULL CHECK (precio_unitario > 0),   -- precio en el momento de la venta
    PRIMARY KEY (venta_id, linea)
);

-- Una sola devolución por pulsera, después del festival.
CREATE TABLE devolucion (
    devolucion_id BIGINT       PRIMARY KEY,
    pulsera_id    VARCHAR(12)  NOT NULL UNIQUE REFERENCES pulsera (pulsera_id),
    fecha_hora    TIMESTAMP    NOT NULL CHECK (fecha_hora >= TIMESTAMP '2027-07-11 06:00'),
    importe       NUMERIC(8,2) NOT NULL CHECK (importe >= 0),
    comision      NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (comision >= 0)
);

-- Índices para las consultas de las preguntas (las claves ajenas no se indexan solas en PostgreSQL)
CREATE INDEX ix_recarga_pulsera ON recarga (pulsera_id, fecha_hora);
CREATE INDEX ix_venta_pulsera   ON venta (pulsera_id, fecha_hora);
CREATE INDEX ix_venta_pv_fecha  ON venta (punto_venta_id, fecha_hora);

-- ---------------------------------------------------------------------------------------------
-- Compra atómica: descuenta saldo y stock y registra la venta en una sola transacción.
-- Si el saldo o el stock no llegan, la restricción CHECK salta y no queda nada a medias.
-- p_lineas: [{"producto_id": "P01", "cantidad": 2}, ...]
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION registrar_venta(p_pulsera VARCHAR, p_pv VARCHAR, p_lineas JSONB)
RETURNS BIGINT LANGUAGE plpgsql AS $$
DECLARE
    v_id    BIGINT;
    v_total NUMERIC(10,2);
BEGIN
    -- bloquea la fila de la pulsera: dos cobros simultáneos con la misma pulsera se ponen en cola
    PERFORM 1 FROM pulsera WHERE pulsera_id = p_pulsera AND estado = 'activa' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Pulsera % inexistente o no activa', p_pulsera;
    END IF;

    SELECT sum(p.precio * (l->>'cantidad')::INT) INTO v_total
    FROM jsonb_array_elements(p_lineas) l JOIN producto p ON p.producto_id = l->>'producto_id';

    SELECT coalesce(max(venta_id), 0) + 1 INTO v_id FROM venta;
    INSERT INTO venta VALUES (v_id, p_pulsera, p_pv, now()::TIMESTAMP, v_total);
    INSERT INTO linea_venta
    SELECT v_id, row_number() OVER (), l->>'producto_id', (l->>'cantidad')::INT, p.precio
    FROM jsonb_array_elements(p_lineas) l JOIN producto p ON p.producto_id = l->>'producto_id';

    UPDATE pulsera SET saldo = saldo - v_total WHERE pulsera_id = p_pulsera;        -- CHECK (saldo >= 0)
    UPDATE stock_pv s SET unidades = s.unidades - (l->>'cantidad')::INT              -- CHECK (unidades >= 0)
    FROM jsonb_array_elements(p_lineas) l
    WHERE s.punto_venta_id = p_pv AND s.producto_id = l->>'producto_id';
    RETURN v_id;
END $$;
