"""LAN Video Sender: capture an HDMI input on a CSI bridge board (TC358743)
and send it over SRT or RIST, backing Settings > LAN Video Sender.

The counterpart of the LAN video receiver (srt_sink.py / srt_stream_bridge.py).
Runs in-process as an asyncio task: it watches for the board and an HDMI
signal, and keeps an ffmpeg running while both are there and the sender is on.

The board's driver has to be loaded at boot (`dtoverlay=tc358743` in
config.txt); without it this reports "no_device". No audio: the board only
carries sound over separate I2S wiring.
"""
import asyncio
import ipaddress
import json
import re
import secrets
import socket
import string
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from . import srt_sink

CONFIG_FILE = Path("/data/status/video-sender.json")
SYSFS_V4L = Path("/sys/class/video4linux")
EDID_FILE = Path(__file__).with_name("video_sender_edid.bin")

# "srt_listen" — viewers (VLC) connect to this device; one at a time.
# "srt_send"   — call an SRT listener, e.g. another device's LAN Video Receiver.
# "rist_send"  — send to a RIST listener or a multicast group.
MODES = ("srt_listen", "srt_send", "rist_send")
DEFAULT_PORTS = {"srt_listen": 7003, "srt_send": 7002, "rist_send": 5000}
MIN_BITRATE_KBPS, MAX_BITRATE_KBPS = 1000, 12000
MIN_LATENCY_MS, MAX_LATENCY_MS = 20, 2000
FPS = 30
POLL_SECONDS = 2
RETRY_SECONDS = 5
NET_DIR = Path("/sys/class/net")
# Outgoing traffic above this, while ffmpeg runs, means someone is being sent
# video (see is_sending()). Well above an idle device, well below any stream.
SENDING_BYTES_PER_SECOND = 8000

_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")

# "off" | "no_device" | "no_cable" | "no_signal" | "running" | "error"
_status = {"state": "off", "width": None, "height": None, "fps": None, "error": None}


_sending = False


class VideoSenderConfigError(ValueError):
    pass


def read_config() -> dict:
    try:
        data = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        data = {}
    mode = data.get("mode") if data.get("mode") in MODES else "srt_listen"
    return {
        "enabled": bool(data.get("enabled", False)),
        "mode": mode,
        "host": data.get("host", ""),
        "port": data.get("port") or DEFAULT_PORTS[mode],
        "passphrase": data.get("passphrase", ""),
        "bitrate_kbps": data.get("bitrate_kbps", 6000),
        "latency_ms": data.get("latency_ms", 120),
    }


def update_settings(changes: dict) -> dict:
    """Apply and persist the given fields; raises VideoSenderConfigError."""
    config = read_config()
    if "mode" in changes:
        if changes["mode"] not in MODES:
            raise VideoSenderConfigError("Unknown mode")
        if changes["mode"] != config["mode"] and "port" not in changes:
            config["port"] = DEFAULT_PORTS[changes["mode"]]
    if "host" in changes:
        host = changes["host"].strip()
        if host and not _HOSTNAME_RE.match(host):
            raise VideoSenderConfigError("Enter a hostname or IP address")
        config["host"] = host
    if "passphrase" in changes:
        passphrase = changes["passphrase"]
        if passphrase and not 10 <= len(passphrase) <= 78:
            raise VideoSenderConfigError("Passphrase must be 10 to 78 characters, or empty")
        config["passphrase"] = passphrase
    for key, low, high in (
        ("port", 1024, 65535),
        ("bitrate_kbps", MIN_BITRATE_KBPS, MAX_BITRATE_KBPS),
        ("latency_ms", MIN_LATENCY_MS, MAX_LATENCY_MS),
    ):
        if key in changes:
            if not low <= changes[key] <= high:
                raise VideoSenderConfigError(f"{key} must be between {low} and {high}")
            config[key] = changes[key]
    for key in ("mode", "enabled"):
        if key in changes:
            config[key] = changes[key]
    # A first enable starts encrypted; clearing the passphrase later is the
    # user's choice and sticks.
    if changes.get("enabled") and not CONFIG_FILE.exists() and "passphrase" not in changes:
        alphabet = string.ascii_letters + string.digits
        config["passphrase"] = "".join(secrets.choice(alphabet) for _ in range(12))
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.touch(mode=0o640)
    CONFIG_FILE.chmod(0o640)
    CONFIG_FILE.write_text(json.dumps(config))
    return config


def output_url(config: dict) -> str:
    """Where ffmpeg sends. Empty when a send mode has no destination yet."""
    mode, port, passphrase = config["mode"], config["port"], quote(config["passphrase"])
    if mode != "srt_listen" and not config["host"]:
        return ""
    if mode == "rist_send":
        url = f"rist://{config['host']}:{port}?pkt_size=1316"
        return url + (f"&secret={passphrase}&aes-type=128" if passphrase else "")
    host, role = ("0.0.0.0", "listener") if mode == "srt_listen" else (config["host"], "caller")
    url = f"srt://{host}:{port}?mode={role}&pkt_size=1316&latency={config['latency_ms'] * 1000}"
    return url + (f"&passphrase={passphrase}&pbkeylen=16" if passphrase else "")


def port_conflict(config: dict) -> bool:
    """Waiting for a viewer on the port this device's own receiver listens on."""
    if config["mode"] != "srt_listen" or config["port"] != srt_sink.SRT_PORT:
        return False
    receiver = srt_sink.read_config()
    return receiver["mode"] == "srt" and srt_sink.effective_enabled(receiver)


def viewer_url(hostname: str, config: dict) -> str | None:
    """For "srt_listen": what to open in VLC."""
    if config["mode"] != "srt_listen":
        return None
    return f"srt://{hostname}.local:{config['port']}"


def ffmpeg_command(video: str, config: dict) -> list[str]:
    bitrate = f"{config['bitrate_kbps']}k"
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-fflags", "nobuffer", "-flags", "low_delay",
        "-f", "v4l2", "-i", video, "-map", "0:v", "-r", str(FPS),
        # The board's native format goes straight into the hardware encoder.
        # Converting it in software first manages only ~14 fps on a Pi 4.
        "-pix_fmt", "uyvy422", "-c:v", "h264_v4l2m2m",
        "-b:v", bitrate, "-g", str(FPS),
        # SPS/PPS on every keyframe, for viewers joining mid-stream.
        "-bsf:v", "dump_extra",
        # fifo: a slow or absent peer drops packets instead of stalling the
        # capture, and a lost connection is reopened.
        "-f", "fifo", "-fifo_format", "mpegts", "-queue_size", "4",
        "-drop_pkts_on_overflow", "1", "-restart_with_keyframe", "1",
        "-attempt_recovery", "1", "-recover_any_error", "1", "-recovery_wait_time", "1",
        "-format_opts", "flush_packets=1",
        output_url(config),
    ]


def find_capture() -> tuple[str, str] | None:
    """(video node, subdevice node) of the HDMI bridge, or None."""
    video = subdevice = None
    for entry in sorted(SYSFS_V4L.glob("*")):
        try:
            name = (entry / "name").read_text().strip()
        except OSError:
            continue
        if name.startswith("unicam"):
            video = video or f"/dev/{entry.name}"
        elif name.startswith("tc358743"):
            subdevice = f"/dev/{entry.name}"
    return (video, subdevice) if video and subdevice else None


def _v4l2(device: str, *args: str) -> tuple[int, str]:
    try:
        result = subprocess.run(["v4l2-ctl", "-d", device, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return result.returncode, result.stdout


def parse_timings(output: str) -> dict | None:
    """`v4l2-ctl --query-dv-timings` output; None when there is no signal."""
    width = re.search(r"Active width:\s*(\d+)", output)
    height = re.search(r"Active height:\s*(\d+)", output)
    fps = re.search(r"\(([\d.]+) frames per second\)", output)
    if not (width and height and int(width[1]) and int(height[1])):
        return None
    return {"width": int(width[1]), "height": int(height[1]), "fps": round(float(fps[1])) if fps else None}


def probe(video: str, subdevice: str) -> tuple[str, dict | None]:
    """("no_cable" | "no_signal" | "signal", timings)."""
    # A source only sends once it has read an EDID; the driver starts with none.
    if _v4l2(subdevice, "--get-edid")[0] != 0:
        _v4l2(subdevice, f"--set-edid=file={EDID_FILE},format=raw")
    code, output = _v4l2(video, "--query-dv-timings")
    timings = parse_timings(output) if code == 0 else None
    if timings:
        return "signal", timings
    code, output = _v4l2(subdevice, "--get-ctrl=power_present")
    plugged = code != 0 or not re.search(r":\s*(0x)?0+\s*$", output.strip())
    return ("no_signal" if plugged else "no_cable"), None


def prepare_capture(video: str, timings: dict) -> bool:
    return (
        _v4l2(video, "--set-dv-bt-timings", "query")[0] == 0
        and _v4l2(video, f"--set-fmt-video=width={timings['width']},height={timings['height']},pixelformat=UYVY")[0] == 0
    )


def is_sending() -> bool:
    """Is video leaving this device? Holds off updates (update_hold.py).

    A running ffmpeg isn't enough: waiting for a viewer it runs for as long as
    a source is plugged in, and it doesn't say whether anyone has connected. So
    this goes by what the network interfaces transmit.
    """
    return _sending


def transmitted_bytes() -> int:
    total = 0
    for interface in NET_DIR.glob("*"):
        if interface.name == "lo":
            continue
        try:
            total += int((interface / "statistics" / "tx_bytes").read_text())
        except (OSError, ValueError):
            pass
    return total


class TransmitRate:
    def __init__(self):
        self.last: tuple[float, int] | None = None

    def sending(self, now: float, total: int) -> bool:
        previous, self.last = self.last, (now, total)
        if previous is None or now <= previous[0]:
            return False
        return (total - previous[1]) / (now - previous[0]) >= SENDING_BYTES_PER_SECOND


def status() -> dict:
    return dict(_status)


def response() -> dict:
    config = read_config()
    return {**config, **status(), "viewer_url": viewer_url(socket.gethostname(), config)}


def _set_status(state: str, timings: dict | None = None, error: str | None = None) -> None:
    _status.update({"state": state, "width": None, "height": None, "fps": None, "error": error})
    _status.update(timings or {})


async def _stop(process) -> None:
    if process is None or process.returncode is not None:
        return
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), 3)
    except asyncio.TimeoutError:
        # ffmpeg waiting for an SRT caller ignores SIGTERM.
        process.kill()
        await process.wait()


async def _log_stderr(process, config: dict, errors: list) -> None:
    async for line in process.stderr:
        text = line.decode(errors="replace").strip()
        if config["passphrase"]:
            text = text.replace(quote(config["passphrase"]), "***")
        errors[:] = [text]
        print(f"[video-sender] {text}", flush=True)


async def run_forever() -> None:
    global _sending
    rate = TransmitRate()
    process = running_as = log_task = None
    errors: list = []
    try:
        while True:
            config = read_config()
            delay = POLL_SECONDS
            capture = await asyncio.to_thread(find_capture)
            wanted = timings = None
            if not config["enabled"]:
                _set_status("off")
            elif not capture:
                _set_status("no_device")
            else:
                state, timings = await asyncio.to_thread(probe, *capture)
                if not timings:
                    _set_status(state)
                elif not output_url(config):
                    _set_status("error", timings, "Enter a destination address")
                elif port_conflict(config):
                    _set_status("error", timings, f"Port {config['port']} is used by LAN Video Receiver")
                else:
                    wanted = (config, timings, capture[0])

            if process and process.returncode is not None:
                delay = RETRY_SECONDS
                _set_status("error", timings, errors[0] if errors else "ffmpeg stopped")
                process = running_as = None
            elif process and wanted != running_as:
                await _stop(process)
                process = running_as = None

            if wanted and not process and delay == POLL_SECONDS:
                if await asyncio.to_thread(prepare_capture, capture[0], timings):
                    errors.clear()
                    process = await asyncio.create_subprocess_exec(
                        *ffmpeg_command(capture[0], config),
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                    )
                    running_as = wanted
                    log_task = asyncio.create_task(_log_stderr(process, config, errors))
                else:
                    _set_status("error", timings, "Could not set up the capture board")
            if process:
                _set_status("running", timings)
            sending = rate.sending(time.monotonic(), transmitted_bytes())
            _sending = bool(process) and sending
            await asyncio.sleep(delay)
    finally:
        _sending = False
        if log_task:
            log_task.cancel()
        await _stop(process)
