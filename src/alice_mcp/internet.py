"""Whether the internet is there at all, or another host. That is asked only once something there
did not answer."""

from __future__ import annotations

import contextlib
import queue
import socket
import threading

HOSTS = ("one.one.one.one", 443), ("dns.google", 443)  # One of them always answers.
LOST = "Нет связи с интернетом."


def reached(*hosts: tuple[str, int], seconds: float = 1.0) -> bool:
    """Whether one of these takes a connection. That is known soon: a name server that says nothing
    would keep whoever asks it for much longer."""
    found = queue.SimpleQueue[bool]()

    def reach(host: tuple[str, int]) -> None:
        reached = False
        with contextlib.suppress(OSError), socket.create_connection(host, seconds):
            reached = True
        found.put(reached)

    for host in hosts:
        threading.Thread(target=reach, args=(host,), daemon=True).start()
    with contextlib.suppress(queue.Empty):
        return any(found.get(timeout=seconds) for _ in hosts)
    return False


def there() -> bool:
    return reached(*HOSTS)
