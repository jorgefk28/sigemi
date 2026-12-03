"""Regression tests for Settings parsing of list fields from env sources.

pydantic-settings JSON-decodes complex-typed fields before validators run.
These tests pin the NoDecode contract that keeps the comma-separated
CORS_ORIGINS format documented in `env.example` working from both the
process environment and a `.env` file.
"""

from pathlib import Path

from app.core.config import Settings


def test_cors_origins_from_process_env_comma_separated(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://a:5173, http://b:5173")
    settings = Settings(_env_file=None)
    assert settings.cors_origins == ["http://a:5173", "http://b:5173"]


def test_cors_origins_from_dotenv_comma_separated(monkeypatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("CORS_ORIGINS=http://a:5173,http://b:5173\n", encoding="utf-8")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    settings = Settings(_env_file=env_file)
    assert settings.cors_origins == ["http://a:5173", "http://b:5173"]


def test_cors_origins_from_dotenv_json_still_accepted(
    monkeypatch, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        'CORS_ORIGINS=["http://a:5173", "http://b:5173"]\n', encoding="utf-8"
    )
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    settings = Settings(_env_file=env_file)
    assert settings.cors_origins == ["http://a:5173", "http://b:5173"]
