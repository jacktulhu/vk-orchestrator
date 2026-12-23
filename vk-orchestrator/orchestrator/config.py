"""Загрузка config.yaml и переменных окружения."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv


@dataclass
class Config:
    raw: dict
    root: Path

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        path = Path(path).resolve()
        load_dotenv(path.parent / ".env")
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")), path.parent)

    def __getitem__(self, section: str) -> dict:
        return self.raw[section]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.raw["timezone"])

    def now(self) -> datetime:
        return datetime.now(self.tz)

    @property
    def vault(self) -> Path:
        return (self.root / self.raw["vault"]["path"]).resolve()

    def note(self, key: str) -> Path:
        return self.vault / self.raw["vault"][key]


def env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"Не задана переменная {name}. Заполните файл .env по образцу .env.example")
    return value
