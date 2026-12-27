"""Launch the trusted host worker with compose.worker.yaml's local DB mapping."""

import os
import sys
from pathlib import Path
from urllib.parse import quote

from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
config = dotenv_values(root / ".env")
password = os.getenv("POSTGRES_PASSWORD") or config.get("POSTGRES_PASSWORD")
if not password:
    raise SystemExit("Missing POSTGRES_PASSWORD")
os.environ["DATABASE_URL"] = (
    f"postgresql+psycopg://agentstudio:{quote(password, safe='')}@127.0.0.1:55433/agentstudio"
)
skills = (
    os.getenv("STUDIO_SKILLS_DIR") or config.get("STUDIO_SKILLS_DIR") or ".local/skills"
)
os.environ["SKILLS_DIR"] = str((root / skills).resolve())
os.chdir(root / "backend")
os.execv(sys.executable, [sys.executable, "-m", "app.worker"])
