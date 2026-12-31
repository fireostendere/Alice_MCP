"""Whether the internet is there: known soon, whatever is wrong with it."""

import socket
import time
from typing import Any

import pytest

from alice_mcp import internet


def test_one_of_them_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.create_server(("localhost", 0)) as server, socket.socket() as closed:
        closed.bind(("localhost", 0))  # Nobody listens there.
        away, here = closed.getsockname()[:2], server.getsockname()[:2]
        monkeypatch.setattr(internet, "HOSTS", (away, here))
        assert internet.there()
        monkeypatch.setattr(internet, "HOSTS", (away, away))
        assert not internet.there()


def test_a_name_server_that_says_nothing_is_not_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def waits(*_: Any) -> Any:
        time.sleep(1)
        raise OSError

    monkeypatch.setattr(internet.socket, "create_connection", waits)
    began = time.monotonic()
    assert not internet.reached(*internet.HOSTS, seconds=0.1)
    assert time.monotonic() - began < 0.8
