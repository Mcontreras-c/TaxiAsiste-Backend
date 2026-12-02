-- COTIZACIONES: el valor estimado de cada carrera que un movil toma por la aplicacion
-- (agendada o del dia). Una fila por carrera y movil. Las consultas sueltas del cotizador
-- (paletero, etc.) NO se guardan. Sirve para el estudio interno; la tarifa es una
-- ESTIMACION del taximetro, no el cobro real.
-- Idempotente -- se puede correr mas de una vez.
--
-- Uso:
--   psql -U postgres -h localhost -d taxiasiste_dev  -f scripts/migrar_cotizaciones_postgres.sql
--   psql -U postgres -h localhost -d taxiasiste_test -f scripts/migrar_cotizaciones_postgres.sql

-- La primera version de la tabla guardaba cada consulta del cotizador. Si existe: se elimina
-- cuando esta vacia; si tiene filas, se conserva con otro nombre (no se pierde nada).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'COTIZACIONES' AND column_name = 'origen_tipo') THEN
        IF EXISTS (SELECT 1 FROM "COTIZACIONES") THEN
            ALTER TABLE "COTIZACIONES" RENAME TO "COTIZACIONES_CONSULTAS";
        ELSE
            DROP TABLE "COTIZACIONES";
        END IF;
    END IF;
END $$;

CREATE SEQUENCE IF NOT EXISTS seq_cotizaciones START WITH 1 INCREMENT BY 1;

CREATE TABLE IF NOT EXISTS "COTIZACIONES" (
    id_cotizacion    INTEGER PRIMARY KEY,
    tipo             VARCHAR(8)   NOT NULL,
    id_solicitud     INTEGER REFERENCES "SOLICITUDES"(id_solicitud) ON DELETE SET NULL,
    id_reserva       INTEGER REFERENCES "RESERVAS"(id_reserva) ON DELETE SET NULL,
    folio            VARCHAR(20)  NOT NULL,
    id_movil         INTEGER      NOT NULL REFERENCES "MOVILES"(id_movil),
    origen           VARCHAR(200) NOT NULL,
    destino          VARCHAR(200) NOT NULL,
    distancia_m      INTEGER,
    duracion_s       INTEGER,
    tarifa_estimada  INTEGER,
    estado           VARCHAR(12)  NOT NULL DEFAULT 'ASIGNADA',
    fecha_asignacion TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fecha_termino    TIMESTAMP,
    CONSTRAINT chk_cotizacion_tipo CHECK (tipo IN ('AGENDADA', 'DEL_DIA')),
    CONSTRAINT chk_cotizacion_estado CHECK (estado IN ('ASIGNADA', 'COMPLETADA', 'ANULADA'))
);

COMMENT ON TABLE "COTIZACIONES" IS 'Valor estimado de cada carrera tomada por un movil en la aplicacion; estimacion, no cobro real';
COMMENT ON COLUMN "COTIZACIONES".tipo IS 'AGENDADA (reserva) | DEL_DIA (solicitud)';
COMMENT ON COLUMN "COTIZACIONES".estado IS 'ASIGNADA | COMPLETADA | ANULADA';

-- una sola fila vigente por carrera (las anuladas quedan como historial)
CREATE UNIQUE INDEX IF NOT EXISTS uq_cotizaciones_carrera_vigente ON "COTIZACIONES" (folio) WHERE estado <> 'ANULADA';
CREATE INDEX IF NOT EXISTS idx_cotizaciones_carrera_movil ON "COTIZACIONES" (id_movil);
CREATE INDEX IF NOT EXISTS idx_cotizaciones_carrera_asignacion ON "COTIZACIONES" (fecha_asignacion);
CREATE INDEX IF NOT EXISTS idx_cotizaciones_carrera_termino ON "COTIZACIONES" (fecha_termino);
