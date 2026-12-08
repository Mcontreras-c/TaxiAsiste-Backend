-- CONFIG_COBRANZA: una sola fila con las reglas de la cuota semanal, que edita el Tesorero:
-- monto, dia y hora limite (hora de Chile) y si el bloqueo se aplica solo al vencer.
-- El bloqueo automatico parte APAGADO: instalar esta tabla no bloquea a nadie.
-- Idempotente -- se puede correr mas de una vez.
--
-- Uso:
--   psql -U postgres -h localhost -d taxiasiste_dev  -f scripts/migrar_cobranza_config_postgres.sql
--   psql -U postgres -h localhost -d taxiasiste_test -f scripts/migrar_cobranza_config_postgres.sql

CREATE TABLE IF NOT EXISTS "CONFIG_COBRANZA" (
    id_config            SMALLINT PRIMARY KEY,
    monto_semanal        NUMERIC(10,2) NOT NULL DEFAULT 7000,
    dia_vencimiento      SMALLINT      NOT NULL DEFAULT 4,
    hora_vencimiento     TIME          NOT NULL DEFAULT '12:00',
    bloqueo_automatico   BOOLEAN       NOT NULL DEFAULT FALSE,
    regla_desde          TIMESTAMPTZ,
    ultimo_cierre        DATE,
    id_usuario_actualiza INTEGER REFERENCES "USUARIOS"(id_usuario) ON DELETE SET NULL,
    fecha_actualizacion  TIMESTAMPTZ,
    CONSTRAINT chk_config_cobranza_unica CHECK (id_config = 1),
    CONSTRAINT chk_config_cobranza_monto CHECK (monto_semanal > 0),
    CONSTRAINT chk_config_cobranza_dia CHECK (dia_vencimiento BETWEEN 0 AND 6)
);

COMMENT ON TABLE "CONFIG_COBRANZA" IS 'Reglas de la cuota semanal (una sola fila)';
COMMENT ON COLUMN "CONFIG_COBRANZA".dia_vencimiento IS '0=lunes ... 6=domingo';
COMMENT ON COLUMN "CONFIG_COBRANZA".regla_desde IS 'Cuando cambio el plazo: no se bloquea por plazos anteriores';
COMMENT ON COLUMN "CONFIG_COBRANZA".ultimo_cierre IS 'Lunes de la ultima semana cerrada automaticamente';

INSERT INTO "CONFIG_COBRANZA" (id_config) VALUES (1) ON CONFLICT (id_config) DO NOTHING;
