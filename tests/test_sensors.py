"""Sensor tests: /proc parsing, CPU deltas, pantry/disk math, BodySensor with
injected fake sources. No real machine state is needed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from gus.body import (
    BodySensor,
    CpuSampler,
    cpu_busy_total,
    disk_pct,
    mem_pct,
    pantry_bytes,
    pantry_pct,
    parse_meminfo,
    parse_proc_stat,
    parse_uptime,
)
from tests.conftest import make_config

PROC_STAT_A = "cpu  100 0 0 900 0 0 0 0 0 0\ncpu0 50 0 0 450 0 0 0 0 0 0\nintr 1\n"
PROC_STAT_B = "cpu  150 0 0 950 0 0 0 0 0 0\ncpu0 75 0 0 475 0 0 0 0 0 0\nintr 2\n"
PROC_STAT_C = "cpu  200 0 0 1000 0 0 0 0 0 0\nintr 3\n"
# idle frozen between C and D: busy grows by the whole total delta -> 100%
PROC_STAT_D = "cpu  400 0 0 1000 0 0 0 0 0 0\nintr 4\n"
PROC_STAT_E = "cpu  450 0 0 1050 0 0 0 0 0 0\nintr 5\n"

MEMINFO = (
    "MemTotal:       1000 kB\n"
    "MemFree:          100 kB\n"
    "MemAvailable:    400 kB\n"
    "Buffers:           10 kB\n"
)


def test_parse_proc_stat_takes_aggregate_cpu_line():
    times = parse_proc_stat(PROC_STAT_A)
    assert times == [100, 0, 0, 900, 0, 0, 0, 0, 0, 0]


def test_parse_proc_stat_rejects_text_without_cpu_line():
    with pytest.raises(ValueError):
        parse_proc_stat("intr 1\nctxt 2\n")


def test_cpu_busy_total():
    busy, total = cpu_busy_total([100, 0, 0, 900, 0])
    assert busy == 100
    assert total == 1000


def test_cpu_sampler_single_sample_is_unknown():
    sampler = CpuSampler()
    assert sampler.add([100, 0, 0, 900, 0]) is None


def test_cpu_sampler_two_samples_one_delta():
    sampler = CpuSampler()
    sampler.add([100, 0, 0, 900, 0])
    pct = sampler.add([150, 0, 0, 950, 0])
    # busy delta 50 / total delta 100
    assert pct == pytest.approx(50.0)


def test_cpu_sampler_averages_last_3_deltas():
    sampler = CpuSampler()
    sampler.add([100, 0, 0, 900, 0])   # baseline: busy 100, total 1000
    sampler.add([150, 0, 0, 950, 0])   # delta: 50 busy / 100 total = 50%
    sampler.add([200, 0, 0, 1000, 0])  # delta: 50%
    pct = sampler.add([400, 0, 0, 1000, 0])  # delta: 200 busy / 200 total = 100%
    assert pct == pytest.approx((50.0 + 50.0 + 100.0) / 3)


def test_cpu_sampler_window_drops_old_deltas():
    sampler = CpuSampler()
    sampler.add([100, 0, 0, 900, 0])
    sampler.add([150, 0, 0, 950, 0])   # delta 50%
    sampler.add([200, 0, 0, 1000, 0])  # delta 50%
    sampler.add([400, 0, 0, 1000, 0])  # delta 100%
    pct = sampler.add([450, 0, 0, 1050, 0])  # delta 50%; oldest sample dropped:
    # window keeps the last 4 samples -> deltas (50, 100, 50)
    assert pct == pytest.approx((50.0 + 100.0 + 50.0) / 3)


def test_cpu_sampler_clamps_to_100():
    sampler = CpuSampler()
    sampler.add([100, 0, 0, 900, 0])
    # busy grows by 200 while total grows by 100 -> clamp to 100
    pct = sampler.add([300, 0, 0, 800, 0])
    assert pct == pytest.approx(100.0)


def test_parse_meminfo():
    total, available = parse_meminfo(MEMINFO)
    assert total == 1000
    assert available == 400


def test_mem_pct():
    assert mem_pct(1000, 400) == pytest.approx(60.0)
    assert mem_pct(1000, 0) == pytest.approx(100.0)
    assert mem_pct(1000, 1000) == pytest.approx(0.0)


def test_parse_meminfo_requires_both_fields():
    with pytest.raises(ValueError):
        parse_meminfo("MemTotal: 1000 kB\n")


def test_parse_uptime():
    assert parse_uptime("5321.41 123456.78\n") == pytest.approx(5321.41)


def test_disk_pct_from_statvfs_fields():
    statv = SimpleNamespace(f_blocks=100, f_bfree=25, f_frsize=4096)
    assert disk_pct(statv) == pytest.approx(75.0)


def test_disk_pct_zero_total_is_zero():
    assert disk_pct(SimpleNamespace(f_blocks=0, f_bfree=0, f_frsize=4096)) == 0.0


def test_pantry_bytes_missing_dir_is_zero(tmp_path):
    assert pantry_bytes(tmp_path / "nope") == 0


def test_pantry_bytes_sums_files_recursively(tmp_path):
    pantry = tmp_path / "gus-home" / "pantry"
    pantry.mkdir(parents=True)
    (pantry / "turkey.bin").write_bytes(b"x" * 300)
    (pantry / "gravy.bin").write_bytes(b"x" * 200)
    sub = pantry / "leftovers"
    sub.mkdir()
    (sub / "pie.bin").write_bytes(b"x" * 100)
    assert pantry_bytes(pantry) == 600


def test_pantry_pct_capped_at_100():
    assert pantry_pct(2048, 1024) == pytest.approx(100.0)
    assert pantry_pct(512, 1024) == pytest.approx(50.0)
    assert pantry_pct(0, 1024) == pytest.approx(0.0)


class FakeSources:
    """Feeds BodySensor scripted /proc text and fake statvfs/pantry values."""

    def __init__(self, stat_texts, meminfo=MEMINFO, uptime="5321.41 1\n",
                 statv=None, pantry=0):
        self.stat_texts = list(stat_texts)
        self.meminfo = meminfo
        self.uptime = uptime
        self.statv = statv or SimpleNamespace(f_blocks=100, f_bfree=50, f_frsize=4096)
        self.pantry = pantry

    def read_stat(self):
        return self.stat_texts.pop(0)

    def read_meminfo(self):
        return self.meminfo

    def read_uptime(self):
        return self.uptime

    def statvfs(self, path):
        return self.statv

    def pantry_bytes(self):
        return self.pantry


def make_sensor(tmp_path, sources, **cfg_overrides):
    cfg = make_config(tmp_path, **cfg_overrides)
    return BodySensor(
        cfg,
        read_stat=sources.read_stat,
        read_meminfo=sources.read_meminfo,
        read_uptime=sources.read_uptime,
        statvfs=sources.statvfs,
        pantry_bytes_fn=sources.pantry_bytes,
    )


def test_body_sensor_first_tick_has_zero_cpu(tmp_path):
    src = FakeSources([PROC_STAT_A])
    sensor = make_sensor(tmp_path, src)
    raw = sensor.read()
    assert raw["cpu_pct"] == pytest.approx(0.0)  # no delta yet
    assert raw["mem_pct"] == pytest.approx(60.0)
    assert raw["disk_pct"] == pytest.approx(50.0)
    assert raw["pantry_pct"] == pytest.approx(0.0)
    assert raw["uptime_s"] == pytest.approx(5321.41)


def test_body_sensor_cpu_delta_on_second_tick(tmp_path):
    src = FakeSources([PROC_STAT_A, PROC_STAT_B])
    sensor = make_sensor(tmp_path, src)
    sensor.read()
    raw = sensor.read()
    assert raw["cpu_pct"] == pytest.approx(50.0)


def test_body_sensor_stomach_is_max_of_disk_and_pantry(tmp_path):
    statv = SimpleNamespace(f_blocks=100, f_bfree=90, f_frsize=4096)  # 10% disk
    src = FakeSources([PROC_STAT_A], statv=statv, pantry=512)
    sensor = make_sensor(tmp_path, src, stomach_bytes=1024)
    raw = sensor.read()
    assert raw["disk_pct"] == pytest.approx(10.0)
    assert raw["pantry_pct"] == pytest.approx(50.0)
    assert raw["stomach_pct"] == pytest.approx(50.0)


def test_body_sensor_stomach_counts_disk_when_bigger(tmp_path):
    statv = SimpleNamespace(f_blocks=100, f_bfree=10, f_frsize=4096)  # 90% disk
    src = FakeSources([PROC_STAT_A], statv=statv, pantry=100)
    sensor = make_sensor(tmp_path, src, stomach_bytes=1024)
    raw = sensor.read()
    assert raw["stomach_pct"] == pytest.approx(90.0)


def test_body_sensor_pantry_capped_at_100(tmp_path):
    statv = SimpleNamespace(f_blocks=100, f_bfree=100, f_frsize=4096)  # 0% disk
    src = FakeSources([PROC_STAT_A], statv=statv, pantry=999999)
    sensor = make_sensor(tmp_path, src, stomach_bytes=1024)
    raw = sensor.read()
    assert raw["pantry_pct"] == pytest.approx(100.0)
    assert raw["stomach_pct"] == pytest.approx(100.0)


def test_body_sensor_keeps_last_known_values_on_read_failure(tmp_path):
    src = FakeSources([PROC_STAT_A, PROC_STAT_B])
    sensor = make_sensor(tmp_path, src)
    sensor.read()
    good = sensor.read()
    assert good["cpu_pct"] == pytest.approx(50.0)
    # now the source blows up: sensor must fall back to last known values
    def boom():
        raise OSError("nope")
    sensor._read_stat = boom
    raw = sensor.read()
    assert raw["cpu_pct"] == pytest.approx(50.0)
    assert raw["mem_pct"] == pytest.approx(60.0)


def test_body_sensor_uptime_falls_back_to_process_uptime(tmp_path):
    def bad_uptime():
        raise OSError("no uptime")
    cfg = make_config(tmp_path)
    sensor = BodySensor(
        cfg,
        read_stat=lambda: PROC_STAT_A,
        read_meminfo=lambda: MEMINFO,
        read_uptime=bad_uptime,
        statvfs=lambda p: SimpleNamespace(f_blocks=100, f_bfree=50, f_frsize=4096),
        pantry_bytes_fn=lambda: 0,
    )
    raw = sensor.read()
    assert 0.0 <= raw["uptime_s"] < 5.0  # process just started


def test_body_sensor_reads_real_pantry_dir(tmp_path):
    cfg = make_config(tmp_path)
    cfg.home.mkdir(parents=True)
    pantry = cfg.pantry_dir
    pantry.mkdir()
    (pantry / "turkey.bin").write_bytes(b"x" * 400)
    src = FakeSources([PROC_STAT_A])
    sensor = BodySensor(
        cfg,
        read_stat=src.read_stat,
        read_meminfo=src.read_meminfo,
        read_uptime=src.read_uptime,
        statvfs=src.statvfs,
    )
    raw = sensor.read()
    assert raw["pantry_pct"] == pytest.approx(400 / 1024 * 100)
