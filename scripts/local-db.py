"""Initialize a development database on the private Windows instance."""
from pathlib import Path
import psycopg
from dotenv import dotenv_values

env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
with psycopg.connect(
    host="127.0.0.1", port=55432, user="agentstudio",
    password=env["POSTGRES_PASSWORD"], dbname="postgres", autocommit=True
) as db:
    if not db.execute("SELECT 1 FROM pg_database WHERE datname='agentstudio'").fetchone():
        db.execute("CREATE DATABASE agentstudio")
