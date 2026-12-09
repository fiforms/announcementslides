"""RIST caller mode (rist_caller): the device connects out to a sender that
is itself the RIST listener."""
import pytest

from products.slideannouncer import srt_sink


@pytest.fixture(autouse=True)
def sink_file(tmp_path, monkeypatch):
    monkeypatch.setattr(srt_sink, "SRT_SINK_FILE", tmp_path / "srt-sink.json")
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: True)


def _caller_config(**overrides):
    srt_sink.update_settings({
        "mode": "rist_caller", "sender_host": "obs-pc.local", "sender_port": 5000,
        "sender_passphrase": "SenderPass01", **overrides,
    })
    srt_sink.set_local_enabled(True)
    return srt_sink.read_config()


def test_caller_input_args_connect_out_without_listen_marker():
    args = srt_sink.listener_input_args(_caller_config())
    assert args[-2:] == ["-i", "rist://obs-pc.local:5000"]
    assert "@" not in args[-1]
    assert args[args.index("-secret") + 1] == "SenderPass01"
    assert args[args.index("-analyzeduration") + 1] == str(srt_sink.CALLER_PROBE_MS * 1000)


def test_caller_needs_host_and_passphrase_to_be_enabled():
    config = _caller_config()
    assert srt_sink.effective_enabled(config)
    assert not srt_sink.effective_enabled({**config, "sender_host": ""})
    assert not srt_sink.effective_enabled({**config, "sender_passphrase": ""})


def test_caller_requires_rist_support(monkeypatch):
    config = _caller_config()
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: False)
    assert not srt_sink.effective_enabled(config)


@pytest.mark.parametrize("host", ["", "bad host", "obs?x=1", "a/b", "-leading.dash", "x" * 300])
def test_rejects_bad_sender_host(host):
    with pytest.raises(srt_sink.SrtSinkConfigError):
        srt_sink.update_settings({"sender_host": host})


@pytest.mark.parametrize("host", ["192.168.1.20", "obs-pc.local", "OBS"])
def test_accepts_hostname_or_ipv4(host):
    assert srt_sink.update_settings({"sender_host": host})["sender_host"] == host


def test_rejects_odd_sender_port():
    with pytest.raises(srt_sink.SrtSinkConfigError):
        srt_sink.update_settings({"sender_port": 5001})


def test_no_sender_url_in_caller_mode():
    assert srt_sink.sender_url("pi", _caller_config()) is None


def test_caller_fields_sync_from_server():
    srt_sink.apply_server_config({
        "revision": 3, "mode": "rist_caller", "sender_host": "10.0.0.5",
        "sender_port": 6000, "sender_passphrase": "SenderPass01",
    })
    config = srt_sink.read_config()
    assert (config["mode"], config["sender_host"], config["sender_port"]) == ("rist_caller", "10.0.0.5", 6000)
    assert srt_sink.report()["sender_host"] == "10.0.0.5"


def test_server_push_can_enable_and_disable_the_receiver():
    assert not srt_sink.read_config()["local_enabled"]
    srt_sink.apply_server_config({"revision": 1, "enabled": True})
    config = srt_sink.read_config()
    assert config["local_enabled"] and config["passphrase"]
    assert srt_sink.report()["enabled"] is True
    srt_sink.apply_server_config({"revision": 2, "enabled": False})
    assert srt_sink.report()["enabled"] is False


def test_server_push_keeps_its_own_passphrase_when_enabling():
    srt_sink.apply_server_config({"revision": 1, "enabled": True, "passphrase": "WebPassword1"})
    assert srt_sink.read_config()["passphrase"] == "WebPassword1"


def test_local_enable_is_reported_up():
    srt_sink.set_local_enabled(True)
    assert srt_sink.report()["enabled"] is True


# --- AirShow as the receiver ---------------------------------------------

@pytest.fixture
def airshow_on(tmp_path, monkeypatch):
    """AirShow is installed and new enough; its stream file is a temp path."""
    monkeypatch.setattr(srt_sink, "airshow_usable", lambda: True)
    monkeypatch.setattr(srt_sink, "AIRSHOW_STREAM_FILE", tmp_path / "airshow-stream.json")
    return tmp_path / "airshow-stream.json"


def _stream_file(path):
    import json
    return json.loads(path.read_text())["stream"]


@pytest.mark.parametrize("version, expected", [
    ("0.2.0+fiforms2", (0, 2, 0)), ("1:0.10.1-3", (0, 10, 1)), ("0.1.0+fiforms2", (0, 1, 0)), ("", (0,)), ("junk", (0,)),
])
def test_parse_version(version, expected):
    assert srt_sink._parse_version(version) == expected
    assert (expected >= srt_sink.AIRSHOW_MIN_VERSION) == (version.startswith(("0.2", "1:0.10")))


def test_airshow_is_the_default_engine_when_usable(airshow_on):
    assert srt_sink.read_config()["receiver_engine"] == "airshow"
    assert srt_sink.use_airshow()


def test_legacy_when_airshow_unusable(monkeypatch):
    monkeypatch.setattr(srt_sink, "airshow_usable", lambda: False)
    assert not srt_sink.use_airshow()


def test_legacy_when_chosen(airshow_on):
    srt_sink.update_settings({"receiver_engine": "legacy"})
    assert not srt_sink.use_airshow()
    srt_sink.set_local_enabled(True)
    assert srt_sink.airshow_stream_settings() is None
    assert _stream_file(airshow_on) == {}


def test_rejects_unknown_engine():
    with pytest.raises(srt_sink.SrtSinkConfigError):
        srt_sink.update_settings({"receiver_engine": "gstreamer"})


def test_multicast_needs_an_airshow_that_can_join_groups(airshow_on, monkeypatch):
    srt_sink.update_settings({
        "mode": "rist_multicast", "multicast_group": "239.1.2.3", "multicast_passphrase": "MulticastPass1",
    })
    srt_sink.set_local_enabled(True)
    monkeypatch.setattr(srt_sink, "airshow_multicast_usable", lambda: False)
    assert not srt_sink.use_airshow()
    assert srt_sink.airshow_stream_settings() is None
    monkeypatch.setattr(srt_sink, "airshow_multicast_usable", lambda: True)
    assert srt_sink.use_airshow()


def test_rist_multicast_settings(airshow_on, monkeypatch):
    monkeypatch.setattr(srt_sink, "airshow_multicast_usable", lambda: True)
    srt_sink.update_settings({
        "mode": "rist_multicast", "multicast_group": "239.1.2.3", "multicast_port": 5004,
        "multicast_passphrase": "MulticastPass1", "rist_encryption_bits": 256, "rist_buffer_ms": 300,
        "enabled": True,
    })
    assert _stream_file(airshow_on) == {
        "ristListenPort": 5004, "ristMulticastGroup": "239.1.2.3", "ristSecret": "MulticastPass1",
        "ristMulticastSources": "0.0.0.0/0", "ristProfile": "main", "ristAesType": 256, "ristLatency": 300,
    }


def test_airshow_multicast_probe_reads_the_binary(tmp_path, monkeypatch):
    binary = tmp_path / "airshow"
    monkeypatch.setattr(srt_sink, "AIRSHOW", str(binary))
    srt_sink.airshow_multicast_usable.cache_clear()
    binary.write_bytes(b"\x7fELF stream/ristListenPort")
    assert not srt_sink.airshow_multicast_usable()
    srt_sink.airshow_multicast_usable.cache_clear()
    binary.write_bytes(b"\x7fELF stream/ristMulticastGroup\x00")
    assert srt_sink.airshow_multicast_usable()
    srt_sink.airshow_multicast_usable.cache_clear()
    binary.write_bytes(b"\x7fELF " + "stream/ristMulticastGroup".encode("utf-16-le"))  # a release build
    assert srt_sink.airshow_multicast_usable()
    srt_sink.airshow_multicast_usable.cache_clear()
    binary.unlink()
    assert not srt_sink.airshow_multicast_usable()
    srt_sink.airshow_multicast_usable.cache_clear()


def test_srt_listener_settings(airshow_on):
    srt_sink.update_settings({"srt_latency_ms": 90, "passphrase": "SrtPassphrase1", "enabled": True})
    assert _stream_file(airshow_on) == {
        "srtListenPort": 7002, "srtPassphrase": "SrtPassphrase1", "srtKeyLength": 16, "srtLatency": 90,
    }


def test_rist_unicast_settings(airshow_on):
    srt_sink.update_settings({
        "mode": "rist_unicast", "passphrase": "RistPassphrase1", "rist_buffer_ms": 200,
        "rist_encryption_bits": 256, "enabled": True,
    })
    assert _stream_file(airshow_on) == {
        "ristListenPort": 5000, "ristSecret": "RistPassphrase1", "ristProfile": "main",
        "ristAesType": 256, "ristLatency": 200,
    }


def test_rist_caller_settings(airshow_on):
    srt_sink.update_settings({
        "mode": "rist_caller", "sender_host": "obs-pc.local", "sender_port": 5002,
        "sender_passphrase": "SenderPass01", "enabled": True,
    })
    settings = _stream_file(airshow_on)
    assert settings["ristUrl"] == "rist://obs-pc.local:5002"
    assert settings["ristSecret"] == "SenderPass01"
    assert "ristListenPort" not in settings


def test_nothing_listens_while_disabled_or_force_disabled(airshow_on):
    srt_sink.update_settings({"enabled": True})
    assert _stream_file(airshow_on) != {}
    srt_sink.set_server_allows(False)
    assert _stream_file(airshow_on) == {}
    srt_sink.set_server_allows(True)
    srt_sink.set_local_enabled(False)
    assert _stream_file(airshow_on) == {}


def test_changing_engine_republishes(airshow_on):
    srt_sink.update_settings({"enabled": True})
    srt_sink.update_settings({"receiver_engine": "legacy"})
    assert _stream_file(airshow_on) == {}
    srt_sink.update_settings({"receiver_engine": "airshow"})
    assert _stream_file(airshow_on)["srtListenPort"] == 7002


def test_stream_file_is_private_and_only_rewritten_on_change(airshow_on):
    srt_sink.update_settings({"enabled": True})
    assert oct(airshow_on.stat().st_mode & 0o777) == "0o640"
    before = airshow_on.stat().st_mtime_ns
    srt_sink.sync_airshow_stream()
    assert airshow_on.stat().st_mtime_ns == before


def test_rist_needs_no_ffmpeg_support_with_airshow(airshow_on, monkeypatch):
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: False)
    srt_sink.update_settings({"mode": "rist_unicast", "passphrase": "RistPassphrase1", "enabled": True})
    assert srt_sink.effective_enabled()
    srt_sink.update_settings({"receiver_engine": "legacy"})
    assert not srt_sink.effective_enabled()
    with pytest.raises(srt_sink.SrtSinkConfigError):
        srt_sink.update_settings({"mode": "rist_caller"})


def test_engine_and_mode_may_change_together(airshow_on, monkeypatch):
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: False)
    srt_sink.update_settings({"receiver_engine": "legacy"})
    srt_sink.update_settings({"receiver_engine": "airshow", "mode": "rist_unicast"})
    assert srt_sink.read_config()["mode"] == "rist_unicast"


def test_bridge_leaves_configured_listener_to_airshow(airshow_on):
    """The bridge's ffmpeg must not also bind the port AirShow listens on."""
    import asyncio
    from products.slideannouncer import srt_stream_bridge

    srt_sink.update_settings({"enabled": True})
    launched = []

    async def run():
        async def fake_exec(*cmd, **kw):
            launched.append(cmd)
            raise asyncio.CancelledError

        orig = asyncio.create_subprocess_exec
        asyncio.create_subprocess_exec = fake_exec
        try:
            await asyncio.wait_for(srt_stream_bridge.run_forever(), 0.3)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        finally:
            asyncio.create_subprocess_exec = orig

    asyncio.run(run())
    assert launched == []


# --- Revelation rist-screen push through AirShow ---------------------------

def _push(tmp_path, monkeypatch, **fields):
    import json
    path = tmp_path / "rist-push.json"
    record = {"streamId": "abc123", "host": "192.168.1.20", "port": 5100, "encryption": "128",
              "secret": "PushSecret12", "latencyMs": 200, "probeMs": 3000, **fields}
    path.write_text(json.dumps(record))
    monkeypatch.setattr(srt_sink, "RIST_PUSH_FILE", path)
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: False)  # AirShow needs no ffmpeg librist
    return path


def test_push_is_called_by_airshow_even_with_the_receiver_off(airshow_on, tmp_path, monkeypatch):
    _push(tmp_path, monkeypatch)
    assert not srt_sink.effective_enabled()
    assert srt_sink.airshow_stream_settings() == {
        "ristUrl": "rist://192.168.1.20:5100", "ristProfile": "main", "ristLatency": 200,
        "ristSecret": "PushSecret12", "ristAesType": 128,
    }


def test_push_replaces_the_configured_listener_until_it_stops(airshow_on, tmp_path, monkeypatch):
    srt_sink.set_local_enabled(True)
    path = _push(tmp_path, monkeypatch, encryption="256", latencyMs=0)
    settings = srt_sink.airshow_stream_settings()
    assert settings["ristAesType"] == 256 and settings["ristLatency"] == srt_sink.DEFAULT_RIST_BUFFER_MS
    assert "ristListenPort" not in settings and "srtListenPort" not in settings
    path.unlink()
    assert "srtListenPort" in srt_sink.airshow_stream_settings()


def test_unencrypted_push_has_no_secret(airshow_on, tmp_path, monkeypatch):
    _push(tmp_path, monkeypatch, encryption="none", secret="")
    assert "ristSecret" not in srt_sink.airshow_stream_settings()


def test_push_with_a_secret_airshow_cannot_use_stays_with_the_bridge(airshow_on, tmp_path, monkeypatch):
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: True)
    _push(tmp_path, monkeypatch, secret="short")
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: True)
    assert not srt_sink.push_via_airshow(srt_sink.read_rist_push())
    assert srt_sink.airshow_stream_settings() is None


def test_push_stays_with_the_bridge_on_the_legacy_engine(airshow_on, tmp_path, monkeypatch):
    srt_sink.update_settings({"receiver_engine": "legacy"})
    _push(tmp_path, monkeypatch)
    monkeypatch.setattr(srt_sink, "rist_supported", lambda: True)
    assert not srt_sink.push_via_airshow(srt_sink.read_rist_push())
    assert srt_sink.airshow_stream_settings() is None


# --- SRT without a password (passphrase_required = false) -------------------

def _open_srt(**overrides):
    srt_sink.update_settings({"passphrase_required": False, "enabled": True, **overrides})
    return srt_sink.read_config()


def test_password_is_required_by_default():
    assert srt_sink.read_config()["passphrase_required"] is True
    assert srt_sink.report()["passphrase_required"] is True


def test_open_srt_is_listened_for_by_airshow_without_a_passphrase(airshow_on):
    import json
    _open_srt(srt_latency_ms=90)
    assert _stream_file(airshow_on) == {"srtListenPort": 7002, "srtKeyLength": 16, "srtLatency": 90}
    assert json.loads(airshow_on.read_text())["attended_only"] is True  # AirShow mode only


def test_password_protected_srt_is_not_attended_only(airshow_on):
    import json
    srt_sink.update_settings({"enabled": True})
    assert json.loads(airshow_on.read_text())["attended_only"] is False


def test_open_srt_is_never_received_by_the_legacy_player(airshow_on):
    config = _open_srt(receiver_engine="legacy")
    assert srt_sink.effective_enabled(config) is False
    assert _stream_file(airshow_on) == {}


def test_open_srt_is_never_received_without_airshow(monkeypatch):
    monkeypatch.setattr(srt_sink, "airshow_usable", lambda: False)
    assert srt_sink.effective_enabled(_open_srt()) is False


def test_stored_passphrase_survives_going_open_and_back(airshow_on):
    srt_sink.update_settings({"passphrase": "KeepThisOne1", "enabled": True})
    _open_srt()
    srt_sink.update_settings({"passphrase_required": True})
    assert srt_sink.read_config()["passphrase"] == "KeepThisOne1"
    assert _stream_file(airshow_on)["srtPassphrase"] == "KeepThisOne1"


def test_rist_unicast_keeps_its_passphrase_when_srt_is_open(airshow_on):
    import json
    config = _open_srt(mode="rist_unicast")
    assert config["passphrase"]  # generated on enable, as before
    assert "ristSecret" in _stream_file(airshow_on)
    assert json.loads(airshow_on.read_text())["attended_only"] is False


def test_sender_url_has_no_passphrase_when_open():
    config = _open_srt()
    url = srt_sink.sender_url("pi", config)
    assert url.startswith("srt://pi.local:7002?mode=caller") and "passphrase" not in url


def test_server_push_can_turn_the_password_off_and_on():
    srt_sink.apply_server_config({"revision": 1, "passphrase_required": False})
    assert srt_sink.read_config()["passphrase_required"] is False
    srt_sink.apply_server_config({"revision": 2, "passphrase_required": True})
    assert srt_sink.read_config()["passphrase_required"] is True
