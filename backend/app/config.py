from pathlib import Path

from pydantic import Field, SecretStr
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
    studio_team_limit: int = Field(default=2, ge=1, le=2)
    studio_parallel_min_mib: int = Field(default=0, ge=0, le=1048576)
    studio_rootless_dir: Path | None = None
    studio_public_url: str = ""
    codex_bin: str = "codex"


settings = Settings()
