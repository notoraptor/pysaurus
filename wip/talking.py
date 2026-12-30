import dataclasses
import json
import socket
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Any


def get_random_unused_port():
    # **NB**: Currently unused

    # Create a new socket
    # AF_INET refers to the IPv4 address family
    # SOCK_STREAM refers to the TCP protocol
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        # Bind to an empty host and port 0
        # The OS will pick a random, available port (ephemeral port)
        s.bind(("", 0))
        # Get the port number assigned by the OS
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port = s.getsockname()[1]
        # The port is held by the socket until the 'with' block is exited (closing the socket)
        # This prevents a race condition where another process immediately grabs the port
        return port


def _get_sentinel_path() -> Path:
    file_title = f".{Path(__file__).resolve().stem}"
    return Path(f"./{file_title}.sentinel").resolve()


@dataclass(slots=True)
class _Config:
    address: str = "localhost"
    port: int = 6000

    def to_tuple(self) -> tuple[str, int]:
        return (self.address, self.port)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


def _get_config() -> _Config:
    file_title = f".{Path(__file__).resolve().stem}"
    config_path = Path(f"./{file_title}.config.json").resolve()
    if config_path.is_file():
        with open(config_path, mode="r", encoding="utf-8") as f:
            config_dict = json.load(f)
            config = _Config(**config_dict)
    else:
        config = _Config()
        with open(config_path, mode="w", encoding="utf-8") as f:
            json.dump(config.to_dict(), f)
    return config


__sentinel__ = _get_sentinel_path()
__address__ = _get_config().to_tuple()


class _Monitoring:
    __monitor__ = None

    @classmethod
    def _create_sentinel(cls):
        with open(__sentinel__, mode="w"):
            pass

    @classmethod
    def _remove_sentinel(cls):
        if __sentinel__.exists():
            __sentinel__.unlink()

    def __init__(self):
        self._handler = None
        self._listener = None
        self._thread = None
        self.set_handler(None)

    def set_handler(self, handler: Callable[[Any], None] | None):
        """Set message handler. Default is print."""
        self._handler = handler or print

    def __enter__(self):
        if self._thread is None:
            self._listener = Listener(address=__address__)
            self._create_sentinel()
            self._thread = threading.Thread(target=self._monitor)
            self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        assert self._thread is not None
        Talk.notify(None)
        self._thread.join()
        self._listener.close()
        self._listener = None
        self._thread = None

    def _monitor(self):
        print("Monitoring...")
        try:
            while True:
                with self._listener.accept() as conn:
                    message = conn.recv()
                    if message is None:
                        break
                    self._handler(message)
        finally:
            self._remove_sentinel()
            print("... Monitored")


class Talk:
    @classmethod
    def listen(cls, handler: Callable[[Any], None] | None = None) -> _Monitoring:
        if _Monitoring.__monitor__ is None:
            _Monitoring.__monitor__ = _Monitoring()
        monitor = _Monitoring.__monitor__
        monitor.set_handler(handler)
        return monitor

    @classmethod
    def notify(cls, message: Any):
        """
        Generate a notification.

        This function uses only global variables,
        which are basical easy-to-pick variables.
        So, using this function in a process is pickle-safe,
        as no complex unpickable variable will be shared.
        """
        if __sentinel__.exists():
            try:
                with Client(address=__address__) as conn:
                    conn.send(message)
            except ConnectionRefusedError:
                cls._fallback(message)
        else:
            cls._fallback(message)

    @classmethod
    def _fallback(cls, message: Any):
        print("[talk]", message)
