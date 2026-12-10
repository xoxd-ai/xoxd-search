# SPDX-License-Identifier: AGPL-3.0-or-later
"""A hung Valkey costs a search or a typeahead call about a second (TIN-9053).

A Valkey node that dies leaves its Service endpoint for some 40 to 50 seconds,
and a connect to it gets no answer. valkey-py 6.1.1 then waits its default 5
seconds on each connect and each read. searx/valkeydb.py gives the client a
1 second connect and read timeout, and after a failed reconnect it does not
dial again for a pause. Every caller treats a timeout as "Valkey unavailable".

valkey-py is not in the test environment. The stub below opens real sockets
with the timeouts it is given, as valkey-py does, against a peer that accepts
the TCP handshake and never answers.
"""

from __future__ import annotations

import importlib.util
import socket
import sys
import time
import types
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parent))

from fakes import FakeDB  # noqa: E402

from xoxd_search import clients, runtime, suggest, vectors  # noqa: E402
from xoxd_search.config import Config  # noqa: E402

ROOT = Path(__file__).absolute().parents[1]
SEARX = ROOT / "third_party" / "searxng" / "searx"
# A margin for thread start-up and a loaded test host.
SLACK = 0.5


class HungPeer:
    """Accepts connections into the listen backlog and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.url = f"redis://127.0.0.1:{self.sock.getsockname()[1]}/0"

    def close(self):
        self.sock.close()


def _stub_valkey():
    mod = types.ModuleType("valkey")
    exc = types.ModuleType("valkey.exceptions")

    class ValkeyError(Exception):
        pass

    class ConnectionError(ValkeyError):  # pylint: disable=redefined-builtin
        pass

    class TimeoutError(ValkeyError):  # pylint: disable=redefined-builtin
        pass

    exc.ValkeyError, exc.ConnectionError, exc.TimeoutError = ValkeyError, ConnectionError, TimeoutError

    class Valkey:
        """from_url and ping as valkey-py 6.1.1 has them, on real sockets."""

        made: list[dict] = []

        # valkey-py 6.1.1: from_url builds Connections whose socket_timeout
        # defaults to 5 and socket_connect_timeout to socket_timeout.
        def __init__(self, host, port, socket_timeout=5.0, socket_connect_timeout=None):
            self.host, self.port = host, port
            self.socket_timeout = socket_timeout
            self.socket_connect_timeout = socket_connect_timeout or socket_timeout

        @classmethod
        def from_url(cls, url, **kwargs):
            parts = urllib.parse.urlsplit(url)
            cls.made.append(dict(kwargs))
            return cls(parts.hostname, parts.port, **kwargs)

        def _round_trip(self, payload: bytes) -> bytes:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.socket_connect_timeout)
            except socket.timeout as e:
                raise TimeoutError("Timeout connecting to server") from e
            except OSError as e:
                raise ConnectionError(str(e)) from e
            with sock:
                sock.settimeout(self.socket_timeout)
                sock.sendall(payload)
                try:
                    return sock.recv(64)
                except socket.timeout as e:
                    raise TimeoutError("Timeout reading from socket") from e

        def ping(self):
            if not self._round_trip(b"*1\r\n$4\r\nPING\r\n").startswith(b"+PONG"):
                raise ConnectionError("no PONG")
            return True

        # Every command the fork sends, each one round trip to the peer.
        def _command(self, *args, **kwargs):
            self._round_trip(b"*1\r\n$4\r\nPING\r\n")
            raise ConnectionError("unexpected reply")

        get = set = setex = incr = expire = pfadd = pfcount = _command

        def get_connection_kwargs(self):
            return {"host": self.host, "port": self.port, "socket_timeout": self.socket_timeout}

    mod.Valkey = Valkey
    mod.exceptions = exc
    return mod


@pytest.fixture
def valkeydb(monkeypatch):
    """searx/valkeydb.py over the stub valkey and a stub searx."""
    stub = _stub_valkey()
    monkeypatch.setitem(sys.modules, "valkey", stub)
    monkeypatch.setitem(sys.modules, "valkey.exceptions", stub.exceptions)
    searx = types.ModuleType("searx")
    searx.SETTINGS = {}
    searx.get_setting = lambda name, default=None: searx.SETTINGS.get(name, default)
    monkeypatch.setitem(sys.modules, "searx", searx)
    for key in ("XOXD_VALKEY_CONNECT_TIMEOUT", "XOXD_VALKEY_TIMEOUT", "XOXD_VALKEY_RETRY_PAUSE"):
        monkeypatch.delenv(key, raising=False)
    runtime.reset()
    spec = importlib.util.spec_from_file_location("valkeydb_under_test", SEARX / "valkeydb.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.stub, mod.searx = stub, searx
    peer = HungPeer()
    mod.peer = peer
    yield mod
    peer.close()
    runtime.reset()


def timed(fn, *args, **kwargs):
    start = time.monotonic()
    out = fn(*args, **kwargs)
    return out, time.monotonic() - start


# --- the client and its timeouts ----------------------------------------------


def test_every_valkey_client_gets_a_one_second_connect_and_read_timeout(valkeydb):
    valkeydb._connect(valkeydb.peer.url)
    assert valkeydb.stub.Valkey.made[-1] == {"socket_connect_timeout": 1.0, "socket_timeout": 1.0}


def test_the_timeouts_and_the_pause_read_the_env():
    env = {"XOXD_VALKEY_CONNECT_TIMEOUT": "0.25", "XOXD_VALKEY_TIMEOUT": "0.5", "XOXD_VALKEY_RETRY_PAUSE": "0"}
    cfg = Config.from_env(env)
    assert (cfg.valkey_connect_timeout, cfg.valkey_timeout, cfg.valkey_retry_pause) == (0.25, 0.5, 0.0)
    cfg = Config.from_env({})
    assert (cfg.valkey_connect_timeout, cfg.valkey_timeout, cfg.valkey_retry_pause) == (1.0, 1.0, 5.0)
    # 0 would mean no timeout at all in the client.
    for key in ("XOXD_VALKEY_CONNECT_TIMEOUT", "XOXD_VALKEY_TIMEOUT"):
        with pytest.raises(ValueError, match=key):
            Config.from_env({key: "0"})
    with pytest.raises(ValueError, match="XOXD_VALKEY_RETRY_PAUSE"):
        Config.from_env({"XOXD_VALKEY_RETRY_PAUSE": "-1"})


def test_the_vendored_file_builds_its_one_client_with_the_timeouts():
    # The fork builds a Valkey client in one place. xoxd_search gets it from
    # searx.valkeydb.client() and builds none. The valkey_server engine has a
    # client of its own and is not in the settings.
    src = (SEARX / "valkeydb.py").read_text()
    assert "valkey.Valkey.from_url(valkey_url, **_timeouts())" in src
    for path in (ROOT / "xoxd_search").glob("*.py"):
        text = path.read_text()
        assert "from_url" not in text and "Valkey(" not in text, path.name


def test_a_hung_valkey_at_start_stays_inside_the_startup_probe(valkeydb, monkeypatch):
    valkeydb.searx.SETTINGS["valkey.url"] = valkeydb.peer.url
    monkeypatch.setattr(valkeydb, "_RETRY_DELAY", 0)
    ok, took = timed(valkeydb.initialize)
    assert ok is False and valkeydb._CLIENT is None
    # Five tries, each one read that times out after 1 second.
    assert 5 * 1.0 - SLACK < took < 5 * 1.0 + 2 * SLACK, took
    # Worst case at the defaults: each try waits a full connect and a full
    # read, with the retry delay between tries. The startup probe allows 180
    # seconds.
    cfg = Config()
    worst = valkeydb._MAX_RETRIES * (cfg.valkey_connect_timeout + cfg.valkey_timeout) + (
        valkeydb._MAX_RETRIES - 1
    ) * valkeydb._RETRY_DELAY
    assert worst <= 20 < 180


def test_a_valkey_that_hangs_costs_one_call_a_bounded_wait_then_none(valkeydb, monkeypatch):
    monkeypatch.setenv("XOXD_VALKEY_RETRY_PAUSE", "0.5")
    runtime.reset()
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._CLIENT = valkeydb.stub.Valkey.from_url(valkeydb.peer.url, **valkeydb._timeouts())
    # The ping of the old client times out, then the reconnect's ping does.
    got, took = timed(valkeydb.client)
    assert got is None and took < 2 * 1.0 + SLACK, took
    # Inside the pause no call dials Valkey.
    made = len(valkeydb.stub.Valkey.made)
    got, took = timed(valkeydb.client)
    assert got is None and took < 0.05, took
    assert len(valkeydb.stub.Valkey.made) == made
    # After it, the next call tries again, once.
    time.sleep(0.6)
    got, took = timed(valkeydb.client)
    assert got is None and took < 1.0 + SLACK, took
    assert len(valkeydb.stub.Valkey.made) == made + 1


def test_a_refused_connection_is_unavailable_too(valkeydb):
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    url = f"redis://127.0.0.1:{free.getsockname()[1]}/0"
    free.close()  # nothing listens there now
    assert valkeydb._connect(url) is False and valkeydb._CLIENT is None


# --- the callers fail open on a timeout ----------------------------------------


def hung_client(valkeydb):
    """A client that passed its ping, then Valkey hung."""
    return valkeydb.stub.Valkey.from_url(valkeydb.peer.url, **valkeydb._timeouts())


def test_suggest_without_valkey_answers_at_once(valkeydb):
    # /suggest: client() is None, so no rate limit and no Valkey list.
    valkeydb._VALKEY_URL = valkeydb.peer.url
    valkeydb._PAUSED_UNTIL = time.monotonic() + 60
    valkey, took = timed(valkeydb.client)
    assert valkey is None and took < 0.05
    assert runtime.suggest_allowed(valkey, "203.0.113.7") is False
    assert suggest.Suggester(Config(), pool=FakeDB(), valkey=valkey).suggest("rust", "en") == []


def test_the_rate_limit_and_the_asker_count_fail_inside_one_timeout(valkeydb):
    vk = hung_client(valkeydb)
    allowed, took = timed(clients.RateLimiter(vk, per_minute=60).allow, "203.0.113.7")
    assert allowed is False and took < 1.0 + SLACK, took
    counter = clients.ClientCounter(vk)
    _, took = timed(counter.record, "rust async", "203.0.113.7")
    assert took < 1.0 + SLACK, took
    counts, took = timed(counter.counts, ["rust async", "rust book"])
    assert counts == [0, 0] and took < 1.0 + SLACK, took


def test_the_query_vector_cache_fails_open_inside_one_timeout(valkeydb):
    cache = vectors.VectorCache(hung_client(valkeydb), "bge-m3-q8_0", 1024, ttl=900)
    got, took = timed(cache.get, "rust async")
    assert got is None and took < 1.0 + SLACK, took
    _, took = timed(cache.put, "rust async", [0.0] * 1024)
    assert took < 1.0 + SLACK, took


def test_the_autocompleter_merge_returns_the_backend_list_when_valkey_hangs(valkeydb):
    # /autocompleter with a client that hung after its ping: the merged list
    # skips the Valkey list and still has the autocomplete backend's words.
    s = suggest.Suggester(Config(), pool=FakeDB(), valkey=hung_client(valkeydb))
    items, took = timed(s.suggest, "rust", "en", 0, upstream=lambda text, locale: ["rust lang", "rust book"])
    assert items == ["rust lang", "rust book"]
    # The Valkey get, the sources' shared deadline and the Valkey setex.
    assert took < 1.0 + 1.0 + Config().suggest_upstream_timeout + 0.2 + SLACK, took
