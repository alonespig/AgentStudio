from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        extra="ignore",
    )
    database_url: SecretStr
    provider_key: SecretStr = SecretStr("")
    skills_dir: Path = Path.home() / ".codex" / "skills"
    cookie_secure: bool = True
    studio_ssh: str = ""
    studio_runtime: str = ""
    codex_bin: str = "codex"


settings = Settings()
