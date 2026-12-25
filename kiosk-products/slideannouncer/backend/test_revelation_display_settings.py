"""The saved variant must be a name Revelation knows: it silently shows the
normal view for anything else."""
import asyncio
import json

import pytest

from products.slideannouncer import product, revelation


@pytest.fixture
def settings_file(monkeypatch, tmp_path):
    path = tmp_path / "display.json"
    monkeypatch.setattr(revelation, "REVELATION_DISPLAY_SETTINGS_FILE", path)
    return path


def test_confidence_monitor_uses_revelations_name(settings_file):
    revelation.write_display_settings("confidencemonitor", None)
    assert json.loads(settings_file.read_text())["variant"] == "confidencemonitor"
    with pytest.raises(revelation.RevelationPeerError):
        revelation.write_display_settings("confidence", None)


@pytest.mark.parametrize("saved, expected", [
    ("confidence", "confidencemonitor"),
    ("lowerthirds", "lowerthirds"),
    (None, None),
])
def test_startup_migrates_legacy_name_on_disk(settings_file, saved, expected):
    settings_file.write_text(json.dumps({"variant": saved, "lang": "es"}))
    asyncio.run(revelation.migrate_display_settings())
    assert json.loads(settings_file.read_text()) == {"variant": expected, "lang": "es"}


def test_migration_without_saved_settings_is_a_no_op(settings_file):
    asyncio.run(revelation.migrate_display_settings())
    assert not settings_file.exists()


def test_migration_runs_at_startup():
    assert revelation.migrate_display_settings in product.background_tasks
