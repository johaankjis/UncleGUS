"""Environment configuration for Gus.

Every variable and default matches docs/M1_CONTRACT.md (Configuration table).
All variables are optional; local operation needs no credentials and no network.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_STOMACH_BYTES = 2147483648  # 2 GiB
DEFAULT_TICK_S = 2.0
DEFAULT_DROWSY_AFTER_S = 240.0
DEFAULT_GROGGY_S = 45.0
DEFAULT_WAKE_GAP_S = 30.0
DEFAULT_MODEL = "llama3.2"
DEFAULT_LLM_TIMEOUT_S = 30.0
DEFAULT_EVENT_YEAR = 2026
EMAIL_AUTHORIZED_TOKEN = "yes-send-real-email"


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _choice(name: str, allowed: tuple[str, ...], default: str) -> str:
    value = os.environ.get(name, "").strip().lower()
    return value if value in allowed else default


def _positive(value, default):
    """Zero or negative (e.g. GUS_TICK_S=0 would spin the sensor loop) => default."""
    return value if value > 0 else default


def _default_disk_path() -> str:
    """/home/sprite if it exists, else $HOME (contract default for GUS_DISK_PATH)."""
    if os.path.isdir("/home/sprite"):
        return "/home/sprite"
    return os.environ.get("HOME") or str(Path.home())


@dataclass(frozen=True)
class Config:
    home: Path
    disk_path: str
    stomach_bytes: int
    tick_s: float
    drowsy_after_s: float
    groggy_s: float
    wake_gap_s: float
    ollama_gateway: str | None
    model: str
    llm_timeout_s: float
    mock_connectors: bool
    # M2: memory (spritesoul). Defaults keep M1 call sites working.
    soul_name: str = "gus"
    redis_gateway: str | None = None
    redis_timeout_s: float = 5.0
    redis_pipeline: str = "auto"  # auto | on | off (Upstash /pipeline via the gateway)
    redis_wire: str = "auto"  # auto | json | path (Upstash REST wire via the gateway)
    soul_store_file: Path | None = None
    heartbeat_s: float = 10.0
    shook_s: float = 300.0
    # M3B: planning, invites and tools
    event_year: int = DEFAULT_EVENT_YEAR
    tools_mode: str = "auto"  # auto | on | off (brain tool calling)
    email_mode: str = ""  # GUS_EMAIL_MODE; "resend" requests real delivery
    email_authorized: str = ""  # GUS_EMAIL_AUTHORIZED; must equal the token
    resend_gateway: str | None = None
    from_email: str | None = None
    email_allowlist: tuple = ()  # addresses or "@domain" entries, lowercase

    @property
    def memory_backend(self) -> str:
        """`upstash` if REDIS_GATEWAY is set and MOCK_CONNECTORS != 1, else `local-file`."""
        if self.redis_gateway and not self.mock_connectors:
            return "upstash"
        return "local-file"

    @property
    def store_file(self) -> Path:
        """Simulated external memory for local runs. Lives NEXT TO, never inside, GUS_HOME,
        so restoring GUS_HOME (a simulated checkpoint restore) does not roll it back."""
        if self.soul_store_file is not None:
            return self.soul_store_file
        home = self.home.expanduser().resolve()  # GUS_HOME=. must not put the store inside it
        return home.parent / f"{home.name}-external-memory.json"

    @property
    def pantry_dir(self) -> Path:
        return self.home / "pantry"

    @property
    def brain_mode(self) -> str:
        """`llm` if OLLAMA_GATEWAY is set and MOCK_CONNECTORS != 1, else `canned`."""
        if self.ollama_gateway and not self.mock_connectors:
            return "llm"
        return "canned"

    @property
    def delivery(self) -> str:
        """`resend` only when EVERY real-email authorization variable is set
        explicitly (GUS_EMAIL_MODE=resend, GUS_EMAIL_AUTHORIZED equal to the
        safety token, RESEND_GATEWAY, GUS_FROM_EMAIL and a non-empty
        GUS_EMAIL_ALLOWLIST). Anything missing means `mock`: no real mail.
        MOCK_CONNECTORS=1 always forces `mock`, whatever else is set."""
        if self.mock_connectors:
            return "mock"
        if (
            self.email_mode == "resend"
            and self.email_authorized == EMAIL_AUTHORIZED_TOKEN
            and self.resend_gateway
            and self.from_email
            and self.email_allowlist
        ):
            return "resend"
        return "mock"

    @property
    def tools_enabled(self) -> bool:
        """Brain tool calling: GUS_TOOLS=off disables it; the default `auto`
        (and `on`) means on in LLM mode."""
        return self.brain_mode == "llm" and self.tools_mode in ("auto", "on")

    @classmethod
    def from_env(cls) -> "Config":
        raw_home = os.environ.get("GUS_HOME", "").strip()
        if not raw_home:
            raw_home = os.path.join(os.path.expanduser("~"), ".gus")
        raw_gateway = os.environ.get("OLLAMA_GATEWAY", "").strip()
        raw_disk = os.environ.get("GUS_DISK_PATH", "").strip()
        return cls(
            home=Path(raw_home).expanduser(),
            disk_path=raw_disk or _default_disk_path(),
            stomach_bytes=_positive(_env_int("GUS_STOMACH_BYTES", DEFAULT_STOMACH_BYTES), DEFAULT_STOMACH_BYTES),
            tick_s=_positive(_env_float("GUS_TICK_S", DEFAULT_TICK_S), DEFAULT_TICK_S),
            drowsy_after_s=max(0.0, _env_float("GUS_DROWSY_AFTER", DEFAULT_DROWSY_AFTER_S)),
            groggy_s=max(0.0, _env_float("GUS_GROGGY_S", DEFAULT_GROGGY_S)),
            wake_gap_s=max(0.0, _env_float("GUS_WAKE_GAP_S", DEFAULT_WAKE_GAP_S)),
            ollama_gateway=raw_gateway or None,
            model=os.environ.get("GUS_MODEL", "").strip() or DEFAULT_MODEL,
            llm_timeout_s=_positive(_env_float("GUS_LLM_TIMEOUT", DEFAULT_LLM_TIMEOUT_S), DEFAULT_LLM_TIMEOUT_S),
            mock_connectors=os.environ.get("MOCK_CONNECTORS", "0").strip() == "1",
            soul_name=os.environ.get("SOUL_NAME", "").strip() or "gus",
            redis_gateway=os.environ.get("REDIS_GATEWAY", "").strip() or None,
            redis_timeout_s=_positive(_env_float("REDIS_TIMEOUT", 5.0), 5.0),
            redis_pipeline=_choice("REDIS_PIPELINE", ("auto", "on", "off"), "auto"),
            redis_wire=_choice("REDIS_WIRE", ("auto", "json", "path"), "auto"),
            soul_store_file=(Path(os.environ["SOUL_STORE_FILE"]).expanduser()
                             if os.environ.get("SOUL_STORE_FILE", "").strip() else None),
            heartbeat_s=_positive(_env_float("GUS_HEARTBEAT_S", 10.0), 10.0),
            shook_s=max(0.0, _env_float("GUS_SHOOK_S", 300.0)),
            event_year=_positive(_env_int("GUS_EVENT_YEAR", DEFAULT_EVENT_YEAR),
                                 DEFAULT_EVENT_YEAR),
            tools_mode=_choice("GUS_TOOLS", ("auto", "on", "off"), "auto"),
            email_mode=os.environ.get("GUS_EMAIL_MODE", "").strip().lower(),
            email_authorized=os.environ.get("GUS_EMAIL_AUTHORIZED", "").strip(),
            resend_gateway=os.environ.get("RESEND_GATEWAY", "").strip() or None,
            from_email=os.environ.get("GUS_FROM_EMAIL", "").strip() or None,
            email_allowlist=tuple(
                entry.strip().lower()
                for entry in os.environ.get("GUS_EMAIL_ALLOWLIST", "").split(";")
                if entry.strip()
            ),
        )
