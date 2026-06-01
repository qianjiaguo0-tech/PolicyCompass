import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
import os

conn = psycopg2.connect(
    host=os.environ["PGHOST"],
    port=int(os.environ.get("PGPORT", "5432")),
    user=os.environ["PGUSER"],
    password=os.environ["PGPASSWORD"],
    dbname=os.environ.get("PGDATABASE", "postgres"),
)
conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
cur = conn.cursor()
target_db = os.environ.get("POLICY_DB_NAME", "policy")
cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target_db,))
if not cur.fetchone():
    cur.execute(f'CREATE DATABASE "{target_db}"')
    print(f"Database '{target_db}' created successfully")
else:
    print(f"Database '{target_db}' already exists")
cur.close()
conn.close()
