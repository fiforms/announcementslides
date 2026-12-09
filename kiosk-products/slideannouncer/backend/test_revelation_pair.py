"""pair() must check the target's identity against what the scan advertised
before it sends the PIN: a stale or typed address can be another machine."""
import asyncio

import pytest

from products.slideannouncer import revelation


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


def _fake_client(posts, identity):
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return _Resp(200, identity)

        async def post(self, url, json=None):
            posts.append((url, json))
            return _Resp(400, {"code": "invalid-pin"})

    return Client


@pytest.fixture
def posts(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(revelation, "PEER_PRIVATE_KEY_FILE", tmp_path / "k.pem")
    monkeypatch.setattr(revelation, "PEER_PUBLIC_KEY_FILE", tmp_path / "k.pub.pem")
    monkeypatch.setattr(revelation, "INSTANCE_ID_FILE", tmp_path / "id")
    identity = {"instanceId": "m1", "hostname": "church-pc", "peerProtocol": revelation.PEER_PROTOCOL,
                "publicKey": "x"}
    monkeypatch.setattr(revelation.httpx, "AsyncClient", _fake_client(sent, identity))
    return sent


def _pair(**kw):
    return asyncio.run(revelation.pair("192.168.1.5", 8000, "1234", **kw))


def test_instance_mismatch_refused_before_pin_sent(posts):
    with pytest.raises(revelation.RevelationPeerError, match="different Revelation instance"):
        _pair(expected_instance_id="other")
    assert posts == []


def test_hostname_mismatch_refused_before_pin_sent(posts):
    with pytest.raises(revelation.RevelationPeerError, match="different computer"):
        _pair(expected_hostname="other-pc")
    assert posts == []


def test_matching_identity_proceeds_to_pin(posts):
    with pytest.raises(revelation.RevelationPeerError, match="Incorrect pairing PIN"):
        _pair(expected_instance_id="m1", expected_hostname="church-pc")
    assert len(posts) == 1 and posts[0][1]["pin"] == "1234"


def test_no_expectation_still_pairs_by_address(posts):
    with pytest.raises(revelation.RevelationPeerError, match="Incorrect pairing PIN"):
        _pair()
    assert len(posts) == 1
