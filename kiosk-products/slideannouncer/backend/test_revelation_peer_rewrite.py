"""open-presentation URL rewrite in the standalone revelation peer daemon:
the master builds URLs from its own origin (localhost:8000) and relies on the
peer to point them at the master's real address."""
import importlib
import importlib.util
import os
import sys
import types
from importlib.machinery import SourceFileLoader
from pathlib import Path
from urllib.parse import quote

import pytest

# run-tests.sh stages this file under backend/products/<name>/, so locate the
# product by PRODUCT_ROOT when set rather than relative to this file.
PRODUCT_DIR = Path(os.environ.get("PRODUCT_ROOT") or Path(__file__).resolve().parents[1])
SCRIPT = PRODUCT_DIR / "image/system/scripts/slide-announcer-revelation-peer"
# The daemon imports OS-image-only packages at module level; none are needed
# by the pure URL logic, so stub whichever are missing in a dev environment.
for _name in ("httpx", "socketio", "websocket", "zeroconf", "cryptography.exceptions",
              "cryptography.hazmat.primitives", "cryptography.hazmat.primitives.asymmetric"):
    try:
        importlib.import_module(_name)
    except ImportError:
        sys.modules[_name] = types.SimpleNamespace(
            ServiceBrowser=object, ServiceListener=object, Zeroconf=object, InvalidSignature=Exception,
            hashes=None, serialization=None, padding=None)

_loader = SourceFileLoader("revelation_peer_daemon", str(SCRIPT))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
peer = importlib.util.module_from_spec(_spec)
_loader.exec_module(peer)

MASTER = ("192.168.1.50", 8000)
PATH = "/presentations_k/slug/index.html?p=abc&remoteMultiplexId=u-1"


def rewrite(url, endpoint=MASTER, nat=False):
    return peer.rewrite_presentation_url(url, endpoint, nat)


def test_localhost_rewritten_to_master_host_and_port():
    assert rewrite("http://localhost:8000" + PATH) == "http://192.168.1.50:8000" + PATH
    assert rewrite("http://127.0.0.1:3000" + PATH) == "http://192.168.1.50:8000" + PATH


def test_private_url_already_matching_is_unchanged():
    url = "http://192.168.1.50:8000" + PATH
    assert rewrite(url) == url


def test_private_url_with_other_port_is_rewritten():
    assert rewrite("http://192.168.1.50:9000" + PATH) == "http://192.168.1.50:8000" + PATH


def test_nat_compatible_always_rewrites_private_hosts():
    url = "http://192.168.1.50:8000" + PATH
    assert rewrite(url, ("203.0.113.9", 8443), nat=True) == "http://203.0.113.9:8443" + PATH


def test_public_url_unchanged():
    url = "https://example.com/deck/index.html?p=1"
    assert rewrite(url) == url
    assert rewrite(url, nat=True) == url


def test_no_known_endpoint_unchanged():
    url = "http://localhost:8000" + PATH
    assert rewrite(url, endpoint=None) == url


def test_nested_src_rewritten_and_multiplex_id_kept():
    nested = "http://localhost:8000/presentations_k/slug/deck.md"
    url = f"http://localhost:8000/viewer.html?src={quote(nested, safe='')}&remoteMultiplexId=u-1"
    out = rewrite(url)
    expected = quote("http://192.168.1.50:8000/presentations_k/slug/deck.md", safe="")
    assert out == f"http://192.168.1.50:8000/viewer.html?src={expected}&remoteMultiplexId=u-1"


def test_ipv6_loopback_and_private_ranges():
    assert peer.is_private_or_local_host("::1")
    assert peer.is_private_or_local_host("[::1]")
    assert peer.is_private_or_local_host("10.1.2.3")
    assert peer.is_private_or_local_host("172.16.0.1") and peer.is_private_or_local_host("172.31.255.1")
    assert not peer.is_private_or_local_host("172.32.0.1")
    assert not peer.is_private_or_local_host("8.8.8.8")


@pytest.mark.parametrize("bad", [None, "", "not a url", "file:///etc/passwd", "javascript:alert(1)", "ftp://x/y"])
def test_invalid_urls_rejected(bad):
    assert rewrite(bad) is None


def test_handler_navigates_to_rewritten_url(monkeypatch):
    seen = []
    monkeypatch.setattr(peer, "cdp_navigate", seen.append)
    monkeypatch.setattr(peer, "read_display_settings", lambda: {})
    cmd = {"type": "open-presentation", "payload": {"url": "http://localhost:8000" + PATH}}
    peer.handle_peer_command(cmd, "192.168.1.50", 8000)
    assert seen == ["http://192.168.1.50:8000" + PATH]
    peer.handle_peer_command({"type": "open-presentation", "payload": {"url": "file:///x"}}, "192.168.1.50", 8000)
    assert len(seen) == 1


# --- address selection / verification hardening -----------------------------

def _iface(address, prefix=24, virtual=False):
    return {"address": address, "prefix": prefix, "virtual": virtual}


LOCALS = [_iface("172.17.0.1", 16, virtual=True), _iface("192.168.1.10")]


def test_candidates_prefer_shared_subnet_and_skip_own_addresses():
    got = peer.peer_host_candidates(
        ["172.17.0.1", "10.8.0.2", "169.254.9.9", "192.168.1.21", "127.0.0.1"],
        hint_host="192.168.1.99", interfaces=LOCALS)
    # 172.17.0.1 is our own docker bridge, 127.0.0.1 is loopback: both dropped.
    assert got == ["192.168.1.21", "10.8.0.2", "169.254.9.9", "192.168.1.99"]


def test_candidates_last_good_first_and_deduplicated():
    got = peer.peer_host_candidates(["192.168.1.21", "10.8.0.2"], "10.8.0.2", last_good="10.8.0.2",
                                    interfaces=LOCALS)
    assert got == ["10.8.0.2", "192.168.1.21"]


def test_candidates_fall_back_to_hint_when_nothing_advertised():
    assert peer.peer_host_candidates([], "192.168.1.50", interfaces=LOCALS) == ["192.168.1.50"]
    assert peer.peer_host_candidates([], None, interfaces=LOCALS) == []


def test_socket_url_host_replaced_with_verified_address():
    assert peer.socket_url_for("http://172.17.0.1:8000", "192.168.1.50") == "http://192.168.1.50:8000"
    assert peer.socket_url_for("https://m.local:8443/x", "192.168.1.50") == "https://192.168.1.50:8443/x"


class _Disc:
    def __init__(self, addresses, port=8000):
        self.entry = (addresses, port)

    def get(self, _id):
        return self.entry


PEER = {"instanceId": "m1", "name": "M", "peerPublicKey": "k", "pairingPortHint": 8000, "hostHint": None}


def _locate(bootstrap, addresses, last_good=None):
    return peer.locate_master(
        PEER, "me", _Disc(addresses), last_good, bootstrap=bootstrap,
        candidates_fn=lambda a, h, g: peer.peer_host_candidates(a, h, g, interfaces=LOCALS))


def test_locate_skips_dead_and_keeps_first_verified():
    calls = []

    def bootstrap(host, port, *a, timeout):
        calls.append((host, timeout))
        return None if host == "10.8.0.2" else {"socketUrl": "x"}

    host, port, info = _locate(bootstrap, ["10.8.0.2", "192.168.1.21"])
    assert host == "192.168.1.21" and port == 8000 and info
    assert calls[0] == ("192.168.1.21", peer.CANDIDATE_TIMEOUT_SECONDS)


def test_revoked_from_stray_address_does_not_repair_if_another_verifies():
    def bootstrap(host, *a, timeout):
        if host == "192.168.1.21":
            raise peer.RepairNeeded("not-paired")  # another Revelation instance
        return {"socketUrl": "x"}

    host, _, _ = _locate(bootstrap, ["192.168.1.21", "10.8.0.2"])
    assert host == "10.8.0.2"


def test_revoked_only_when_no_address_verifies():
    def bootstrap(host, *a, timeout):
        if host == "192.168.1.21":
            raise peer.RepairNeeded("not-paired")
        return None

    with pytest.raises(peer.RepairNeeded):
        _locate(bootstrap, ["192.168.1.21", "10.8.0.2"])


def test_no_candidates_or_none_verify_returns_none():
    assert _locate(lambda *a, **k: None, []) is None
    assert _locate(lambda *a, **k: None, ["192.168.1.21"]) is None
