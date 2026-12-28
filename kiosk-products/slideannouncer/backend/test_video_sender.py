import pytest

from products.slideannouncer import video_sender


@pytest.fixture(autouse=True)
def config_file(tmp_path, monkeypatch):
    monkeypatch.setattr(video_sender, "CONFIG_FILE", tmp_path / "video-sender.json")


def test_first_enable_generates_a_passphrase_and_clearing_it_sticks():
    config = video_sender.update_settings({"enabled": True})
    assert len(config["passphrase"]) == 12
    assert video_sender.update_settings({"passphrase": ""})["passphrase"] == ""
    assert video_sender.update_settings({"enabled": True})["passphrase"] == ""


def test_changing_mode_moves_to_that_modes_default_port():
    assert video_sender.read_config()["port"] == 7003
    assert video_sender.update_settings({"mode": "srt_send"})["port"] == 7002
    assert video_sender.update_settings({"mode": "rist_send", "port": 6000})["port"] == 6000


@pytest.mark.parametrize("changes", [
    {"mode": "udp"}, {"host": "a b"}, {"host": "x?mode=listener"}, {"passphrase": "short"},
    {"port": 80}, {"bitrate_kbps": 50}, {"latency_ms": 5},
])
def test_invalid_settings_are_rejected(changes):
    with pytest.raises(video_sender.VideoSenderConfigError):
        video_sender.update_settings(changes)


def test_output_urls():
    config = video_sender.update_settings({"passphrase": ""})
    assert video_sender.output_url(config) == "srt://0.0.0.0:7003?mode=listener&pkt_size=1316&latency=120000"
    config = video_sender.update_settings({"mode": "srt_send"})
    assert video_sender.output_url(config) == ""
    config = video_sender.update_settings({"host": "hall.local", "passphrase": "Passphrase01"})
    assert video_sender.output_url(config) == (
        "srt://hall.local:7002?mode=caller&pkt_size=1316&latency=120000&passphrase=Passphrase01&pbkeylen=16"
    )
    config = video_sender.update_settings({"mode": "rist_send"})
    assert video_sender.output_url(config) == (
        "rist://hall.local:5000?pkt_size=1316&secret=Passphrase01&aes-type=128"
    )


def test_parse_timings():
    output = "\tActive width: 1920\n\tActive height: 1080\n\tPixelclock: 74250000 Hz (30.00 frames per second)\n"
    assert video_sender.parse_timings(output) == {"width": 1920, "height": 1080, "fps": 30}
    assert video_sender.parse_timings("\tActive width: 0\n\tActive height: 0\n") is None


def test_waiting_on_the_receivers_port_is_a_conflict_only_while_it_is_on(monkeypatch):
    config = video_sender.update_settings({"port": 7002})
    receiver = {"mode": "srt"}
    monkeypatch.setattr(video_sender.srt_sink, "read_config", lambda: receiver)
    monkeypatch.setattr(video_sender.srt_sink, "effective_enabled", lambda _: True)
    assert video_sender.port_conflict(config)
    assert not video_sender.port_conflict({**config, "port": 7003})
    assert not video_sender.port_conflict({**config, "mode": "srt_send"})
    monkeypatch.setattr(video_sender.srt_sink, "effective_enabled", lambda _: False)
    assert not video_sender.port_conflict(config)


def test_only_real_outgoing_traffic_counts_as_sending():
    rate = video_sender.TransmitRate()
    assert not rate.sending(0, 1_000_000)  # nothing to compare with yet
    assert not rate.sending(2, 1_002_000)  # 1 kB/s: an idle device
    assert rate.sending(4, 1_402_000)      # 200 kB/s: a stream
    assert not rate.sending(6, 1_402_000)
