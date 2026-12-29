"""AirShow integration: the backend module and the device script's pure parts."""
import asyncio
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from products.slideannouncer import airshow

# run-tests.sh stages the backend elsewhere; the image/ tree is under PRODUCT_ROOT.
_ROOT = Path(os.environ.get("PRODUCT_ROOT") or Path(__file__).resolve().parents[1])
SCRIPT = _ROOT / "image/system/scripts/slide-announcer-airshow"


def _load_script():
    if not SCRIPT.exists():
        pytest.skip(f"{SCRIPT} not found (set PRODUCT_ROOT)")
    loader = importlib.machinery.SourceFileLoader("slide_announcer_airshow", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_parse_remembered_columns():
    out = (
        "AA:BB:CC:DD:EE:FF        Jane's iPhone (AirPlay)\n"
        "win-laptop-guid          Daniel (Lab)  PC (Miracast)\n"
        "bare-id\n"
        "cast-1234                Cast\n"
    )
    assert airshow.parse_remembered(out) == [
        {"id": "AA:BB:CC:DD:EE:FF", "name": "Jane's iPhone", "protocol": "AirPlay"},
        {"id": "win-laptop-guid", "name": "Daniel (Lab)  PC", "protocol": "Miracast"},
        {"id": "bare-id", "name": "", "protocol": ""},
        {"id": "cast-1234", "name": "", "protocol": "Cast"},
    ]


def test_parse_remembered_empty():
    assert airshow.parse_remembered("No remembered devices.\n") == []


def test_settings_round_trip_and_default(tmp_path):
    path = tmp_path / "airshow.json"
    off = {"enabled": False, "background": False, "disabled_protocols": []}
    assert airshow.read_settings(path) == off
    on = {"enabled": False, "background": True, "disabled_protocols": []}
    assert airshow.write_settings({"background": True, "junk": 1}, path) == on
    assert airshow.read_settings(path) == on
    path.write_text("not json")
    assert airshow.read_settings(path) == off
    path.write_text("[1, 2]")
    assert airshow.read_settings(path) == off


def test_forget_rejects_option_like_targets(monkeypatch):
    monkeypatch.setattr(airshow, "installed", lambda: True)
    with pytest.raises(airshow.AirShowError):
        asyncio.run(airshow.forget("--list-remembered"))


def test_set_background_restarts_kiosk_only_on_change(tmp_path, monkeypatch):
    calls = []

    async def fake_systemctl(*args):
        calls.append(args)

    monkeypatch.setattr(airshow, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(airshow, "installed", lambda: True)
    monkeypatch.setattr(airshow, "_systemctl", fake_systemctl)

    restart = ("restart", "--no-block", airshow.KIOSK_UNIT)
    asyncio.run(airshow.set_background(True))  # feature still off: nothing runs yet
    assert calls == []
    asyncio.run(airshow.set_enabled(True))  # now background mirroring starts
    asyncio.run(airshow.set_background(True))
    assert calls == [restart]
    asyncio.run(airshow.set_enabled(False))  # and stops with the feature
    asyncio.run(airshow.set_enabled(True))
    asyncio.run(airshow.set_background(False))
    assert calls == [restart] * 4


def test_script_settings_match_backend(tmp_path):
    script = _load_script()
    path = tmp_path / "airshow.json"
    airshow.write_settings({"enabled": True, "background": True}, path)
    assert script.read_settings(path) == {"enabled": True, "background": True, "disabled_protocols": []}
    airshow.write_settings({"enabled": True, "disabled_protocols": ["dlna", "bogus", "airplay"]}, path)
    assert airshow.read_settings(path)["disabled_protocols"] == ["airplay", "dlna"]
    assert script.read_settings(path)["disabled_protocols"] == ["airplay", "dlna"]
    assert script.PROTOCOLS == airshow.PROTOCOLS
    assert script.HOLD_FILE == airshow.HOLD_FILE
    assert script.REVELATION_PRESENTING_FLAG == airshow.REVELATION_PRESENTING_FLAG
    assert script.CONFIG_HOME == Path(airshow.CONFIG_HOME)
    assert script.SETTINGS_FILE == airshow.SETTINGS_FILE


def test_script_hook_records_session(tmp_path, monkeypatch):
    script = _load_script()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("AIRSHOW_DEVICE", "$(reboot)'; x")
    monkeypatch.setenv("AIRSHOW_SESSION", "start")
    assert script.hook() == 0
    assert script.is_casting()
    monkeypatch.setenv("AIRSHOW_SESSION", "end")
    assert script.hook() == 0
    assert not script.is_casting()
    monkeypatch.setenv("AIRSHOW_SESSION", "bogus")
    assert script.hook() == 2


def test_script_background_hooks_point_back_at_itself():
    script = _load_script()
    argv = script.background_argv("/usr/local/sbin/slide-announcer-airshow")
    assert argv[:3] == [script.AIRSHOW, "--approval", "known-only"]
    assert argv[argv.index("--on-session-start") + 1] == "/usr/local/sbin/slide-announcer-airshow hook"
    assert argv[argv.index("--on-session-end") + 1] == "/usr/local/sbin/slide-announcer-airshow hook"


def test_script_session_reopens_closed_stdin():
    """labwc starts the session with fd 0 closed; GStreamer's plugin scan breaks without it."""
    import subprocess
    import sys

    _load_script()  # skips when the image tree isn't available
    code = (
        "import importlib.machinery, importlib.util, os\n"
        f"loader = importlib.machinery.SourceFileLoader('m', {str(SCRIPT)!r})\n"
        "spec = importlib.util.spec_from_loader('m', loader)\n"
        "m = importlib.util.module_from_spec(spec); loader.exec_module(m)\n"
        "m.ensure_stdio()\n"
        "print(os.readlink('/proc/self/fd/0'))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         preexec_fn=lambda: os.close(0), check=True).stdout.strip()
    assert out == os.devnull


def test_script_prepare_registry_skips_background_when_off(tmp_path, monkeypatch):
    script = _load_script()
    calls = []
    monkeypatch.setattr(script, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(script.os, "access", lambda *_: True)
    monkeypatch.setattr(script.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)) or
                        script.subprocess.CompletedProcess(argv, 0, "", ""))
    assert script.prepare_registry("background") == 0
    assert calls == []
    script.SETTINGS_FILE.write_text('{"background": true}')  # feature off
    assert script.prepare_registry("background") == 0
    assert calls == []
    script.SETTINGS_FILE.write_text('{"enabled": true, "background": true}')
    assert script.prepare_registry("background") == 0
    argv, kw = calls[0]
    assert argv == [script.AIRSHOW, "--help"]
    assert kw["env"]["QT_QPA_PLATFORM"] == "offscreen"
    assert kw["env"]["XDG_CONFIG_HOME"] == str(script.CONFIG_HOME)


def test_start_mode_refused_while_feature_off(tmp_path, monkeypatch):
    monkeypatch.setattr(airshow, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(airshow, "installed", lambda: True)
    with pytest.raises(airshow.AirShowError):
        asyncio.run(airshow.start_mode())


def test_hold_on_at_once_off_after_release_delay():
    hold = airshow.Hold(release_after=30)
    assert hold.observe(0, []) == []
    assert hold.observe(1, ["video_stream"]) == ["video_stream"]
    assert hold.observe(20, []) == ["video_stream"]  # a short gap keeps it paused
    assert hold.observe(25, ["revelation"]) == ["revelation"]
    assert hold.observe(54, []) == ["revelation"]
    assert hold.observe(55, []) == []


def test_hold_file_round_trip(tmp_path):
    path = tmp_path / "airshow-hold"
    airshow.write_hold(["video_stream", "revelation"], path)
    assert airshow.read_hold(path) == ["video_stream", "revelation"]
    airshow.write_hold([], path)
    assert not path.exists()
    assert airshow.read_hold(path) == []


def test_current_hold_reasons(tmp_path, monkeypatch):
    flag = tmp_path / "revelation-presenting"
    monkeypatch.setattr(airshow, "REVELATION_PRESENTING_FLAG", flag)
    monkeypatch.setattr(airshow.srt_stream_bridge, "is_playing", lambda: False)
    assert airshow.current_hold_reasons() == []
    flag.write_text("1")
    monkeypatch.setattr(airshow.srt_stream_bridge, "is_playing", lambda: True)
    assert airshow.current_hold_reasons() == ["video_stream", "revelation"]


def test_status_reports_pause_only_while_background_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(airshow, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(airshow, "HOLD_FILE", tmp_path / "airshow-hold")
    monkeypatch.setattr(airshow, "installed", lambda: True)
    airshow.write_hold(["video_stream"])
    airshow.write_settings({"enabled": False, "background": True})
    assert asyncio.run(airshow.status())["paused_for"] == []
    airshow.write_settings({"enabled": True, "background": True})
    assert asyncio.run(airshow.status()) == {
        "installed": True, "enabled": True, "background": True, "disabled_protocols": [],
        "interrupted": False, "paused_for": ["video_stream"]}


# --- AirShow as the LAN video receiver (stream settings) ------------------

def test_script_reads_only_known_well_typed_stream_keys(tmp_path):
    import json
    script = _load_script()
    path = tmp_path / "airshow-stream.json"
    assert script.read_stream_settings(path) == {}  # missing file
    path.write_text("not json")
    assert script.read_stream_settings(path) == {}
    path.write_text(json.dumps({"stream": {
        "srtListenPort": 7002, "srtPassphrase": "pass phrase", "srtLatency": "100",  # wrong type
        "ristSecret": "bad\nnewline", "evil": "x", "ristMulticastGroup": "239.1.2.3", "srtUrl": "", "ristAesType": True,
    }}))
    assert script.read_stream_settings(path) == {
        "srtListenPort": 7002, "srtPassphrase": "pass phrase", "ristMulticastGroup": "239.1.2.3",
    }


def test_script_attended_only_stream_is_for_airshow_mode_only(tmp_path):
    import json
    script = _load_script()
    path = tmp_path / "airshow-stream.json"
    path.write_text(json.dumps({"stream": {"srtListenPort": 7002}, "attended_only": True}))
    assert script.read_stream_settings(path) == {}  # background AirShow never listens
    assert script.read_stream_settings(path, attended=True) == {"srtListenPort": 7002}
    path.write_text(json.dumps({"stream": {"srtListenPort": 7002}, "attended_only": False}))
    assert script.read_stream_settings(path) == {"srtListenPort": 7002}


def test_script_stream_section_quotes_strings():
    script = _load_script()
    text = script.stream_section({"srtListenPort": 7002, "srtPassphrase": 'a,b"c\\d'})
    assert text == '[stream]\nsrtListenPort=7002\nsrtPassphrase="a,b\\"c\\\\d"\n'


def test_script_apply_stream_settings_replaces_only_its_section(tmp_path):
    script = _load_script()
    conf = tmp_path / "AirShow" / "AirShow.conf"
    conf.parent.mkdir()
    conf.write_text("[app]\nfirstLaunchComplete=true\n\n[stream]\nsrtListenPort=1\n\n[security]\ntrustedDevices=a, b\n")
    script.apply_stream_settings({"srtListenPort": 7002}, conf)
    assert conf.read_text() == (
        "[app]\nfirstLaunchComplete=true\n\n[security]\ntrustedDevices=a, b\n\n[stream]\nsrtListenPort=7002\n"
    )
    assert oct(conf.stat().st_mode & 0o777) == "0o600"
    script.apply_stream_settings({}, conf)
    assert conf.read_text() == "[app]\nfirstLaunchComplete=true\n\n[security]\ntrustedDevices=a, b\n"


def test_script_apply_stream_settings_creates_file_and_skips_no_op(tmp_path):
    script = _load_script()
    conf = tmp_path / "cfg" / "AirShow" / "AirShow.conf"
    script.apply_stream_settings({}, conf)
    assert not conf.exists()
    script.apply_stream_settings({"ristListenPort": 5000}, conf)
    assert conf.read_text() == "[stream]\nristListenPort=5000\n"
    before = conf.stat().st_mtime_ns
    script.apply_stream_settings({"ristListenPort": 5000}, conf)
    assert conf.stat().st_mtime_ns == before


def test_script_wanted_combines_mirroring_and_stream(tmp_path):
    script = _load_script()
    off = {"enabled": False, "background": False, "disabled_protocols": []}
    assert script.wanted(off, {}) == (False, (), ())
    assert not script.airshow_wanted(script.wanted(off, {}))
    assert script.airshow_wanted(script.wanted(off, {"srtListenPort": 1}))
    assert script.airshow_wanted(script.wanted({"enabled": True, "background": True, "disabled_protocols": []}, {}))
    # the feature switch alone isn't mirroring: background has to be on too
    assert not script.airshow_wanted(script.wanted({"enabled": True, "background": False, "disabled_protocols": []}, {}))


def test_script_disabled_protocols_become_a_disable_flag():
    script = _load_script()
    assert "--disable" not in script.background_argv("/x/s")
    argv = script.background_argv("/x/s", True, ("miracast", "dlna"))
    assert argv[argv.index("--disable") + 1] == "miracast,dlna"
    argv = script.background_argv("/x/s", True, ("wifi-direct-sources",))
    assert argv[argv.index("--disable") + 1] == "wifi-direct-sources"
    # stream-only runs --policy closed: --disable there would be an error in AirShow
    assert "--disable" not in script.background_argv("/x/s", False, ("dlna",))
    every = {"enabled": True, "background": True, "disabled_protocols": list(script.PROTOCOLS)}
    assert not script.airshow_wanted(script.wanted(every, {}))
    assert script.wanted(every, {"srtListenPort": 1})[2] == ()


def test_set_disabled_protocols_validates(tmp_path, monkeypatch):
    monkeypatch.setattr(airshow, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(airshow, "installed", lambda: False)
    with pytest.raises(airshow.AirShowError):
        asyncio.run(airshow.set_disabled_protocols(["nope"]))
    assert asyncio.run(airshow.set_disabled_protocols(["cast"]))["disabled_protocols"] == ["cast"]


def test_script_stream_only_airshow_runs_with_no_protocols():
    script = _load_script()
    assert "--policy" not in script.background_argv("/x/s")
    argv = script.background_argv("/x/s", mirroring=False)
    assert argv[argv.index("--policy") + 1] == "closed"
    assert "known-only" in argv


def test_script_prepare_registry_runs_for_a_stream_receiver(tmp_path, monkeypatch):
    script = _load_script()
    calls = []
    monkeypatch.setattr(script, "SETTINGS_FILE", tmp_path / "airshow.json")
    monkeypatch.setattr(script, "STREAM_FILE", tmp_path / "airshow-stream.json")
    monkeypatch.setattr(script.os, "access", lambda *_: True)
    monkeypatch.setattr(script.subprocess, "run", lambda argv, **kw: calls.append(argv) or
                        script.subprocess.CompletedProcess(argv, 0, "", ""))
    script.prepare_registry("background")
    assert calls == []
    script.STREAM_FILE.write_text('{"stream": {"srtListenPort": 7002}}')
    script.prepare_registry("background")
    assert calls == [[script.AIRSHOW, "--help"]]


# --- Interrupting with the remote -------------------------------------------

def test_interrupted_activity_and_resume(tmp_path):
    flag = tmp_path / "airshow-interrupted"
    assert not airshow.interrupted(flag)
    assert airshow.note_activity(flag) is False and not flag.exists()  # only the wrapper makes it
    flag.write_text("")
    os.utime(flag, (1, 1))
    assert airshow.interrupted(flag) and airshow.note_activity(flag) is True
    assert flag.stat().st_mtime > 1
    airshow.resume(flag)
    airshow.resume(flag)
    assert not airshow.interrupted(flag)


def test_script_and_backend_agree_on_the_interrupted_file():
    assert _load_script().PAUSE_FILE == airshow.INTERRUPTED_FILE


def test_script_pause_ends_when_idle_and_a_key_press_extends_it(tmp_path):
    script = _load_script()
    pause = script.Pause(tmp_path / "p", idle=300)
    assert pause.ended_because(0) is None  # not active
    assert pause.begin(1000) and pause.path.exists()
    assert pause.ended_because(1299) is None
    os.utime(pause.path, (5, 5))
    assert pause.ended_because(1299.5) is None
    assert pause.ended_because(1599) is None and pause.active
    assert "no key" in pause.ended_because(1600)
    assert not pause.active and not pause.path.exists()


def test_script_pause_ends_when_the_file_is_removed(tmp_path):
    pause = _load_script().Pause(tmp_path / "p")
    pause.begin(0)
    airshow.resume(pause.path)
    assert "return" in pause.ended_because(1)
    assert not pause.active


def test_script_pause_needs_a_writable_file(tmp_path):
    pause = _load_script().Pause(tmp_path / "missing" / "p")
    assert pause.begin(0) is False and not pause.active


FAKE_AIRSHOW = """#!/usr/bin/python3 -I
import os, signal, socket, sys, time
from pathlib import Path
d = Path(__file__).parent
with open(d / "log", "a") as f: f.write("airshow\\n")
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); s.connect(os.environ["NOTIFY_SOCKET"]); s.send(b"READY=1")
(d / "airshow-casting").write_text("start")
while not (d / "exit").exists(): time.sleep(0.02)
code = int((d / "exit").read_text()); (d / "exit").unlink(); sys.exit(code)
"""
FAKE_CHROMIUM = """#!/usr/bin/python3 -I
import time
from pathlib import Path
with open(Path(__file__).parent / "log", "a") as f: f.write("chromium\\n")
time.sleep(60)
"""


@pytest.fixture
def session(tmp_path):
    """The real wrapper supervising stand-ins for AirShow (casting at once, exits
    with the status written to `exit`) and Chromium."""
    if not SCRIPT.exists():
        pytest.skip(f"{SCRIPT} not found (set PRODUCT_ROOT)")
    for name, text in (("airshow", FAKE_AIRSHOW), ("chromium", FAKE_CHROMIUM)):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    (tmp_path / "stream.json").write_text('{"stream": {"ristListenPort": 5000}}')
    driver = f"""
import importlib.machinery, importlib.util, sys
from pathlib import Path
d = Path({str(tmp_path)!r})
sys.dont_write_bytecode = True
l = importlib.machinery.SourceFileLoader("s", {str(SCRIPT)!r})
m = importlib.util.module_from_spec(importlib.util.spec_from_loader("s", l)); l.exec_module(m)
m.AIRSHOW, m.CONFIG_HOME, m.SETTINGS_FILE = str(d / "airshow"), d / "conf", d / "none"
m.HOLD_FILE, m.STREAM_FILE, m.PAUSE_FILE = d / "hold", d / "stream.json", d / "interrupted"
m.REVELATION_PRESENTING_FLAG = d / "presenting"
m.PAUSE_IDLE_SECONDS = 300.0
m.POLL_SECONDS, m.WANT_POLL_SECONDS = 0.02, 0.05
sys.exit(m.background([str(d / "chromium")]))
"""
    proc = subprocess.Popen([sys.executable, "-c", driver], env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)})
    yield tmp_path
    proc.terminate()
    assert proc.wait(10) == 0
    assert not (tmp_path / "interrupted").exists()


def _until(condition, seconds=8.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def _log(d):
    return (d / "log").read_text().split() if (d / "log").exists() else []


def test_script_quit_key_brings_the_slideshow_and_resume_brings_airshow(session):
    assert _until(lambda: _log(session) == ["airshow"])
    time.sleep(0.3)
    (session / "exit").write_text("0")
    assert _until(lambda: (session / "interrupted").exists() and _log(session) == ["airshow", "chromium"])
    time.sleep(0.4)
    assert _log(session) == ["airshow", "chromium"]  # stays interrupted
    airshow.resume(session / "interrupted")
    assert _until(lambda: _log(session)[:3] == ["airshow", "chromium", "airshow"])


def test_script_crash_is_not_an_interruption(session):
    assert _until(lambda: _log(session) == ["airshow"])
    time.sleep(0.3)
    (session / "exit").write_text("3")
    assert _until(lambda: "chromium" in _log(session))
    time.sleep(0.3)
    assert _log(session) == ["airshow", "chromium"] and not (session / "interrupted").exists()


def test_script_interruption_ends_when_the_receiver_is_switched_off(session):
    assert _until(lambda: _log(session) == ["airshow"])
    time.sleep(0.3)
    (session / "exit").write_text("0")
    assert _until((session / "interrupted").exists)
    (session / "stream.json").write_text('{"stream": {}}')
    assert _until(lambda: not (session / "interrupted").exists())
    assert _log(session).count("airshow") == 1
