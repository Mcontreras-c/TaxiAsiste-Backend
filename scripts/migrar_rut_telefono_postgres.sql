-- Deja los datos ya guardados en el formato que exigen las reglas de campos:
--   * RUT sin puntos ni guion y con la K en mayuscula (el guion se muestra, no se guarda).
--   * Celulares de Chile como +569XXXXXXXX. Lo que no sea un celular chileno NO se toca y se
--     lista al final para revisarlo a mano.
-- Idempotente -- se puede correr mas de una vez. Todo o nada: si dos registros resultan ser el
-- mismo RUT escrito de dos formas, se detiene sin cambiar nada.
--
-- Uso (respaldar antes):
--   pg_dump -U postgres -h localhost -d taxiasiste_dev -t '"SOCIOS"' -t '"PASAJEROS"' -t '"USUARIOS"' -f respaldo.sql
--   psql -U postgres -h localhost -d taxiasiste_dev -f scripts/migrar_rut_telefono_postgres.sql
--   (produccion: mismo comando contra taxiasiste_prod con el usuario de la app)

\set ON_ERROR_STOP on
BEGIN;

DO $$
DECLARE
    repetidos TEXT;
BEGIN
    SELECT string_agg(tabla || ' ids ' || ids, '; ') INTO repetidos FROM (
        SELECT 'SOCIOS' AS tabla, string_agg(id_socio::text, ',') AS ids FROM "SOCIOS"
        GROUP BY upper(regexp_replace(rut, '[.[:space:]-]', '', 'g')) HAVING count(*) > 1
        UNION ALL
        SELECT 'PASAJEROS', string_agg(id_pasajero::text, ',') FROM "PASAJEROS"
        GROUP BY upper(regexp_replace(rut, '[.[:space:]-]', '', 'g')) HAVING count(*) > 1
    ) d;
    IF repetidos IS NOT NULL THEN
        RAISE EXCEPTION 'Hay registros con el mismo RUT escrito distinto, unifiquelos primero: %', repetidos;
    END IF;
END $$;

UPDATE "SOCIOS" SET rut = upper(regexp_replace(rut, '[.[:space:]-]', '', 'g'))
 WHERE rut <> upper(regexp_replace(rut, '[.[:space:]-]', '', 'g'));

UPDATE "PASAJEROS" SET rut = upper(regexp_replace(rut, '[.[:space:]-]', '', 'g'))
 WHERE rut <> upper(regexp_replace(rut, '[.[:space:]-]', '', 'g'));

UPDATE "SOCIOS" SET telefono = '+56' || right(regexp_replace(telefono, '[^0-9]', '', 'g'), 9)
 WHERE telefono ~ '^[+]?[0-9 ()-]+$' AND telefono !~ '^[+]569[0-9]{8}$'
   AND regexp_replace(telefono, '[^0-9]', '', 'g') ~ '^(56)?9[0-9]{8}$';

-- Pasajeros: celular (+569) o fijo de Santiago (+562).
UPDATE "PASAJEROS" SET telefono = '+56' || right(regexp_replace(telefono, '[^0-9]', '', 'g'), 9)
 WHERE telefono ~ '^[+]?[0-9 ()-]+$' AND telefono !~ '^[+]56[29][0-9]{8}$'
   AND regexp_replace(telefono, '[^0-9]', '', 'g') ~ '^(56)?[29][0-9]{8}$';

UPDATE "USUARIOS" SET telefono = '+56' || right(regexp_replace(telefono, '[^0-9]', '', 'g'), 9)
 WHERE telefono ~ '^[+]?[0-9 ()-]+$' AND telefono !~ '^[+]569[0-9]{8}$'
   AND regexp_replace(telefono, '[^0-9]', '', 'g') ~ '^(56)?9[0-9]{8}$';

COMMIT;

-- Para revisar a mano: telefonos que no son un celular chileno (en pasajeros tambien vale un fijo de Santiago).
SELECT 'SOCIOS' AS tabla, id_socio AS id, telefono FROM "SOCIOS"
 WHERE telefono <> '' AND telefono !~ '^[+]569[0-9]{8}$'
UNION ALL
SELECT 'PASAJEROS', id_pasajero, telefono FROM "PASAJEROS"
 WHERE telefono <> '' AND telefono !~ '^[+]56[29][0-9]{8}$'
UNION ALL
SELECT 'USUARIOS', id_usuario, telefono FROM "USUARIOS"
 WHERE telefono <> '' AND telefono !~ '^[+]569[0-9]{8}$'
ORDER BY 1, 2;
