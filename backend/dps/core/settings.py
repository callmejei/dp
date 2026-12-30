"""Settings for dps-api and dps-worker. Every value comes from a DPS_ environment variable."""

import base64
import binascii
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TEST_KEY_PREFIX = "test:"


def split_list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DPS_", extra="ignore", hide_input_in_errors=True)

    env: Literal["local", "office"] = "office"
    log_level: str = "INFO"
    database_url: SecretStr
    # CA file for a private certificate authority. Verification is never turned off.
    ca_bundle: Path | None = None

    # Sign-in (dps-api only). Ed25519 public key of hub-ui: 32 raw bytes, base64 encoded.
    hub_public_key: str = ""
    # CML account that owns the hub's API key. Only this caller is accepted.
    hub_service_user: str = ""

    # Roles
    ldap_url: str = ""
    ldap_bind_dn: str = ""
    ldap_bind_password: SecretStr = SecretStr("")
    ldap_user_base: str = ""
    ldap_group_base: str = ""
    ldap_user_filter: str = "(sAMAccountName={user})"
    # The number is Active Directory's rule for nested groups.
    ldap_group_filter: str = "(member:1.2.840.113556.1.4.1941:={dn})"
    role_cache_seconds: int = 300
    bootstrap_admin_group: str = ""

    # dbt artifacts
    artifact_store: Literal["hdfs_cli", "local"] = "hdfs_cli"
    artifact_root: str = "/dps/artifacts"
    artifact_environments: str = "prod"
    artifact_max_mb: int = 300
    hdfs_command: str = "hdfs"
    kerberos_principal: str = ""
    kerberos_keytab: str = ""

    # LLM
    llm_api: Literal["openai", "openai_cloud"] = "openai"  # openai_cloud is OpenAI's own service
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_fallback_model: str = ""
    llm_json_mode: Literal["json_schema", "json_object", "prompt"] = "json_object"
    llm_timeout_seconds: float = 180
    # Stops a model that never finishes. Reasoning models need room for their thinking too.
    llm_max_tokens: int = 8000
    llm_send_sql: bool = True

    # Access portal
    portal_mode: Literal["manual", "rest"] = "manual"
    portal_base_url: str = ""
    portal_token: SecretStr = SecretStr("")
    portal_help: str = "Request access through the bank's access portal."

    # Worker
    # One slot never runs AI and one never takes wide tables, so at least three are needed.
    worker_concurrency: int = Field(default=3, ge=3)
    artifact_poll_seconds: int = 300
    portal_poll_seconds: int = 600
    source_scan_seconds: int = 86400

    # Hosts that sources may use, comma separated. Empty blocks every source.
    allowed_hosts: str = ""

    @property
    def environments(self) -> list[str]:
        return split_list(self.artifact_environments)

    @field_validator("hub_public_key")
    @classmethod
    def _valid_key(cls, value: str) -> str:
        if not value:
            return value
        try:
            raw = base64.b64decode(value.removeprefix(TEST_KEY_PREFIX), validate=True)
        except binascii.Error as exc:
            raise ValueError("must be base64") from exc
        if len(raw) != 32:
            raise ValueError("must be a 32-byte Ed25519 public key")
        return value

    @field_validator("ca_bundle", mode="before")
    @classmethod
    def _blank_path(cls, value):
        return value or None

    @model_validator(mode="after")
    def _office_rules(self) -> "Settings":
        if self.env == "office":
            if self.hub_public_key.startswith(TEST_KEY_PREFIX):
                raise ValueError("DPS_HUB_PUBLIC_KEY is a test key; test keys are refused in the office")
            if self.ldap_url and not self.ldap_url.startswith("ldaps://"):
                raise ValueError("DPS_LDAP_URL must use ldaps:// in the office")
        return self
