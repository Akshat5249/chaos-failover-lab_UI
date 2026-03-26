#!/bin/bash
# =============================================================================
# Primary Initialization Script
# =============================================================================
# This script runs ONCE during the first startup of the primary container
# (placed in /docker-entrypoint-initdb.d/).
#
# It creates:
#   1. A 'replicator' role with REPLICATION + LOGIN privileges
#   2. The 'events' table inside the 'chaos_lab' database
# =============================================================================

set -e

echo ">>> Creating replication user 'replicator'..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- Replication role used by the replica's streaming connection
    CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD 'replicator_pass';

    -- Table used by the chaos lab writer script
    CREATE TABLE IF NOT EXISTS events (
        id          SERIAL PRIMARY KEY,
        write_ts    TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
        payload     TEXT,
        source      VARCHAR(32) DEFAULT 'primary'
    );
EOSQL

echo ">>> Primary initialization complete."
