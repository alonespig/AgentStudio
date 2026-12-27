"""Prepare local config without embedding any credentials in source control."""
import secrets
import base64
from pathlib import Path

root = Path(__file__).resolve().parents[1]
config = root / ".env"
if config.exists():
    existing = config.read_text(encoding="utf8").splitlines()
    if not any(line.startswith("PROVIDER_KEY=") and line[13:].strip() for line in existing):
        existing = [line for line in existing if not line.startswith(("SETUP_CODE=", "PROVIDER_KEY="))]
        existing.append("PROVIDER_KEY="+base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
        config.write_text("\n".join(existing)+"\n", encoding="utf8")
    raise SystemExit(0)
password = secrets.token_hex(24)
key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
with config.open("x", encoding="utf8") as file:
    config.chmod(0o600)
    file.write(
        f"POSTGRES_PASSWORD={password}\n"
        f"PROVIDER_KEY={key}\n"
        "COOKIE_SECURE=false\n"
        f"DATABASE_URL=postgresql+psycopg://agentstudio:{password}@127.0.0.1:55432/agentstudio\n"
    )
print("Generated .env. Run python -m app.cli init-admin from backend.")
