-- Cotizaciones: cada vez que alguien calcula una tarifa en el cotizador (paletero, conductor
-- o Central) queda un registro con el origen, el destino, los km, los minutos y el rango de
-- tarifa de la ruta recomendada. Sirve para analisis interno (cuanto se cotiza por dia, por
-- conductor, desde donde...). Es una ESTIMACION, no el cobro real del taximetro.
-- Idempotente -- se puede correr mas de una vez.
--
-- Uso:
--   psql -U postgres -h localhost -d taxiasiste_dev  -f scripts/migrar_cotizaciones_postgres.sql
--   psql -U postgres -h localhost -d taxiasiste_test -f scripts/migrar_cotizaciones_postgres.sql

CREATE SEQUENCE IF NOT EXISTS seq_cotizaciones START WITH 1 INCREMENT BY 1;

CREATE TABLE IF NOT EXISTS "COTIZACIONES" (
    id_cotizacion   INTEGER PRIMARY KEY,
    id_usuario      INTEGER REFERENCES "USUARIOS"(id_usuario),
    id_movil        INTEGER REFERENCES "MOVILES"(id_movil),
    origen_tipo     VARCHAR(10) NOT NULL,
    origen          VARCHAR(200),
    origen_lat      NUMERIC(10, 6),
    origen_lng      NUMERIC(10, 6),
    destino         VARCHAR(200) NOT NULL,
    destino_lat     NUMERIC(10, 6),
    destino_lng     NUMERIC(10, 6),
    cantidad_rutas  SMALLINT NOT NULL,
    distancia_m     INTEGER NOT NULL,
    duracion_s      INTEGER NOT NULL,
    tarifa_minima   INTEGER NOT NULL,
    tarifa_maxima   INTEGER NOT NULL,
    fecha_hora      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_cotizacion_origen_tipo CHECK (origen_tipo IN ('HOSPITAL', 'GPS', 'TEXTO'))
);

COMMENT ON TABLE "COTIZACIONES" IS 'Cada calculo del cotizador de tarifas (ruta recomendada); estimacion, no cobro real';
COMMENT ON COLUMN "COTIZACIONES".id_movil IS 'Movil del conductor que cotizo; NULL si cotizo el paletero, Central u otro rol';
COMMENT ON COLUMN "COTIZACIONES".origen_tipo IS 'HOSPITAL | GPS | TEXTO';

CREATE INDEX IF NOT EXISTS idx_cotizaciones_fecha ON "COTIZACIONES" (fecha_hora);
CREATE INDEX IF NOT EXISTS idx_cotizaciones_movil ON "COTIZACIONES" (id_movil);
CREATE INDEX IF NOT EXISTS idx_cotizaciones_usuario ON "COTIZACIONES" (id_usuario);
