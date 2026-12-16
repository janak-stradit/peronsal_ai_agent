"""Create the `personal_ai` database on the local PostgreSQL server.

Connection: postgresql://postgres:root@localhost:5432
Override with env vars PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE_NEW.
"""
import os
import pg8000.native

DB_NAME = os.getenv("PGDATABASE_NEW", "personal_ai")

conn = pg8000.native.Connection(
    user=os.getenv("PGUSER", "postgres"),
    password=os.getenv("PGPASSWORD", "root"),
    host=os.getenv("PGHOST", "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    database="postgres",
)
exists = conn.run("SELECT 1 FROM pg_database WHERE datname = :n", n=DB_NAME)
if exists:
    print(f"Database '{DB_NAME}' already exists - nothing to do.")
else:
    conn.run(f'CREATE DATABASE "{DB_NAME}"')
    print(f"Created database '{DB_NAME}'.")
conn.close()
