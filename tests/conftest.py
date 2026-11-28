"""Shared fixtures: config factories and API client helpers."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gus.config import Config
from gus.main import create_app

TS_RE = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"


def make_config(tmp_path: Path, **overrides) -> Config:
    """A test-friendly config: mock connectors, no GROGGY, never DROWSY by default."""
    values = dict(
        home=tmp_path / "gus-home",
        disk_path=str(tmp_path),
        stomach_bytes=1024,
        tick_s=0.05,
        drowsy_after_s=3600.0,
        groggy_s=0.0,
        wake_gap_s=30.0,
        ollama_gateway=None,
        model="llama3.2",
        llm_timeout_s=5.0,
        mock_connectors=True,
    )
    values.update(overrides)
    return Config(**values)


class CalmSensor:
    """Fixed, calm vitals so API tests don't depend on how busy the host is.

    Real /proc parsing is covered in test_sensors.py; a loaded CI box would
    otherwise make HEATED outrank the mood a test is asserting.
    """

    def read(self) -> dict[str, float]:
        return {"cpu_pct": 5.0, "mem_pct": 40.0, "disk_pct": 30.0,
                "pantry_pct": 0.0, "stomach_pct": 30.0, "uptime_s": 1234.5}


def make_client(config: Config, **app_kwargs) -> TestClient:
    app_kwargs.setdefault("sensor", CalmSensor())
    app = create_app(config, **app_kwargs)
    return TestClient(app)


@pytest.fixture
def config(tmp_path):
    return make_config(tmp_path)


@pytest.fixture
def api(config):
    with make_client(config) as client:
        yield client


@pytest.fixture
def slow_api(tmp_path):
    """API whose sensor loop ticks lazily (fast tests, no busy loop)."""
    cfg = make_config(tmp_path, tick_s=0.2)
    with make_client(cfg) as client:
        yield client
