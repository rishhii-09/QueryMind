-- Create a least-privilege PostgreSQL role for read-only application access.
CREATE ROLE texttosql_readonly LOGIN PASSWORD 'change_me';

-- Grant schema usage and read access to existing and future tables.
GRANT USAGE ON SCHEMA public TO texttosql_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO texttosql_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT ON TABLES TO texttosql_readonly;

-- Keep the role read-only and limit long-running queries.
ALTER ROLE texttosql_readonly SET default_transaction_read_only = on;
ALTER ROLE texttosql_readonly SET statement_timeout = '10s';
