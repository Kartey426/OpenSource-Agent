"""
config.py — loads and validates config.yaml into a typed dataclass.
All other modules import AppConfig from here; nothing reads config.yaml directly.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

import yaml


@dataclass
class HealthConfig:
    min_stars: int
    min_forks: int
    max_days_since_last_commit: int
    min_merged_prs_last_90d: int


@dataclass
class AppConfig:
    languages: List[str]
    labels: List[str]
    top_n: int
    deep_dive_n: int
    ollama_model: str
    ollama_base_url: str
    health: HealthConfig

    # Resolved at load time from environment — never stored in config.yaml
    github_token: str = field(repr=False)
    gmail_address: str | None = field(repr=False, default=None)
    gmail_app_password: str | None = field(repr=False, default=None)
    email_to: str | None = field(default=None)


def load_config(config_path: Path | None = None) -> AppConfig:
    """
    Load config.yaml from disk and merge with environment variables.

    Reads:
      - config.yaml (relative to repo root, or override with config_path)
      - GITHUB_TOKEN env var (required)
      - GMAIL_ADDRESS env var (optional — enables email delivery)
      - GMAIL_APP_PASSWORD env var (optional — required if GMAIL_ADDRESS is set)

    Returns:
      AppConfig — fully populated, validated config object.

    Raises:
      FileNotFoundError  — if config.yaml does not exist
      EnvironmentError   — if GITHUB_TOKEN is not set
      ValueError         — if required fields are missing or invalid
    """
    loaded_config = _load_yaml(config_path)
    github_token = os.getenv("GITHUB_TOKEN")
    if not github_token:
        raise EnvironmentError("GITHUB_TOKEN environment variable is required")

    gmail_address = os.getenv("GMAIL_ADDRESS")
    gmail_app_password = os.getenv("GMAIL_APP_PASSWORD")

    top_n = loaded_config["top_n"]
    deep_dive_n = loaded_config["deep_dive_n"]
    if deep_dive_n > top_n:
        raise ValueError(f"deep_dive_n ({deep_dive_n}) cannot exceed top_n ({top_n})")

    health_config = HealthConfig(**loaded_config["health"])
    return AppConfig(
        languages=loaded_config["languages"],
        labels=loaded_config["labels"],
        top_n=top_n,
        deep_dive_n=deep_dive_n,
        ollama_model=loaded_config["ollama_model"],
        ollama_base_url=loaded_config["ollama_base_url"],
        health=health_config,
        github_token=github_token,
        gmail_address=gmail_address,
        gmail_app_password=gmail_app_password,
        email_to=loaded_config.get("email_to"),
    )

def _load_yaml(config_path: Path | None) -> dict:
    """
    Load config.yaml from disk.

    Args:
        config_path: Optional override path to config.yaml. If None, defaults
                     to "config.yaml" in the repo root.

    Returns:
        Parsed YAML as a dict.

    Raises:
        FileNotFoundError — if the file does not exist.
        ValueError      — if the file is empty or invalid YAML.
    """
    if config_path is None:
        config_path = Path(__file__).parent.parent / "config.yaml"

    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        try:
            data = yaml.safe_load(f)
            if data is None:
                raise ValueError("Config file is empty")
            return data
        except yaml.YAMLError as e:
            raise ValueError(f"Invalid YAML in config file: {e}") from e
