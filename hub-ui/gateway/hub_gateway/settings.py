"""hub-ui settings. Every value comes from a HUB_ environment variable."""

import base64
import binascii
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TEST_KEY_PREFIX = "test:"
KNOWN_MODULES = {"data-products", "knowledge"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HUB_", extra="ignore", hide_input_in_errors=True)

    env: Literal["local", "office"] = "office"
    log_level: str = "INFO"
    product_name: str = "Business Data Hub"
    logo_path: Path | None = None
    modules: str = "data-products"  # comma separated
    # For example https://hub.example.com. When set, writes from other origins are refused.
    public_origin: str = ""

    backend_dps_url: str
    backend_knowledge_url: str = ""
    backend_timeout_seconds: float = 60
    # CA file for a private certificate authority. Verification is never turned off.
    ca_bundle: Path | None = None

    # CML API key with the Application audience.
    cml_api_key: SecretStr
    # Ed25519 private key: 32 raw bytes, base64 encoded.
    identity_private_key: SecretStr

    @property
    def module_list(self) -> list[str]:
        return [m.strip() for m in self.modules.split(",") if m.strip()]

    @property
    def backends(self) -> dict[str, str]:
        urls = {"dps": self.backend_dps_url, "knowledge": self.backend_knowledge_url}
        return {name: url for name, url in urls.items() if url}

    @field_validator("modules")
    @classmethod
    def _known_modules(cls, value: str) -> str:
        unknown = {m.strip() for m in value.split(",") if m.strip()} - KNOWN_MODULES
        if unknown:
            raise ValueError(f"unknown modules: {', '.join(sorted(unknown))}")
        return value

    @field_validator("backend_dps_url", "backend_knowledge_url")
    @classmethod
    def _clean_url(cls, value: str) -> str:
        if value:
            parts = urlsplit(value)
            if parts.scheme not in ("http", "https") or not parts.netloc or parts.query:
                raise ValueError("must be an http(s) address")
        return value.rstrip("/")

    @field_validator("identity_private_key")
    @classmethod
    def _valid_key(cls, value: SecretStr) -> SecretStr:
        text = value.get_secret_value().removeprefix(TEST_KEY_PREFIX)
        try:
            raw = base64.b64decode(text, validate=True)
        except binascii.Error as exc:
            raise ValueError("must be base64") from exc
        if len(raw) != 32:
            raise ValueError("must be a 32-byte Ed25519 private key")
        return value

    @model_validator(mode="after")
    def _office_rules(self) -> "Settings":
        if self.env == "office":
            if self.identity_private_key.get_secret_value().startswith(TEST_KEY_PREFIX):
                raise ValueError("HUB_IDENTITY_PRIVATE_KEY is a test key; test keys are refused in the office")
            if any(url.startswith("http://") for url in self.backends.values()):
                raise ValueError("backend addresses must use https in the office")
        return self
