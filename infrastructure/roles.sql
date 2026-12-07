\getenv app_password APP_PASSWORD
\getenv migration_password MIGRATION_PASSWORD
\getenv test_password TEST_PASSWORD

BEGIN;
SELECT format('CREATE ROLE %I LOGIN', name)
FROM (VALUES ('smartstock_app'), ('smartstock_migrate'), ('smartstock_test')) roles(name)
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name)
\gexec
ALTER ROLE smartstock_app PASSWORD :'app_password';
ALTER ROLE smartstock_migrate PASSWORD :'migration_password';
ALTER ROLE smartstock_test CREATEDB PASSWORD :'test_password';

REVOKE ALL ON DATABASE smartstock_dev FROM PUBLIC;
GRANT CONNECT ON DATABASE smartstock_dev TO smartstock_app, smartstock_migrate;
ALTER SCHEMA public OWNER TO smartstock_migrate;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO smartstock_app;

-- Adopt tables created by the original foundation migrations and their owned sequences.
SELECT format('ALTER TABLE public.%I OWNER TO smartstock_migrate', tablename)
FROM pg_tables WHERE schemaname = 'public' AND tableowner = 'smartstock'
\gexec
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO smartstock_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO smartstock_app;
ALTER DEFAULT PRIVILEGES FOR ROLE smartstock_migrate IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO smartstock_app;
ALTER DEFAULT PRIVILEGES FOR ROLE smartstock_migrate IN SCHEMA public
    GRANT USAGE ON SEQUENCES TO smartstock_app;
COMMIT;
