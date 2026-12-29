"""Lightweight Unix-domain-socket IPC so external triggers (e.g. Wayland DE shortcuts)
can toggle the running AI Assistant with minimal latency.
"""

from __future__ import annotations

import logging
import os
import socket
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)


def socket_path() -> Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir and os.path.isdir(runtime_dir):
        return Path(runtime_dir) / "ai-assistant.sock"
    return Path(tempfile.gettempdir()) / f"ai-assistant-{os.getuid() if hasattr(os, 'getuid') else 'user'}.sock"


def send_toggle(timeout: float = 0.5) -> bool:
    """Ask a running AI Assistant instance to toggle its radial menu.

    Returns True if the command was delivered, False if no instance is listening.
    """
    if not hasattr(socket, "AF_UNIX"):
        return False
    path = socket_path()
    if not path.exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(path))
            client.sendall(b"toggle\n")
        return True
    except OSError:
        return False


class ToggleServer:
    """Background Unix-domain-socket listener that invokes ``callback`` on ``toggle``."""

    def __init__(self, callback: Callable[[], None]) -> None:
        self._callback = callback
        self._path = socket_path()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self) -> None:
        if not hasattr(socket, "AF_UNIX"):
            return
        self.stop()
        try:
            if self._path.exists():
                self._path.unlink()
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(str(self._path))
            os.chmod(self._path, 0o600)
            sock.listen(5)
            sock.settimeout(0.5)
        except OSError:
            logger.exception("Failed to bind toggle IPC socket at %s", self._path)
            return

        self._sock = sock
        self._running = True
        self._thread = threading.Thread(
            target=self._serve,
            name="ai-assistant-ipc",
            daemon=True,
        )
        self._thread.start()
        logger.info("Toggle IPC socket listening at %s", self._path)

    def _serve(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while self._running:
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    data = conn.recv(64).decode("utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if data == "toggle":
                    try:
                        self._callback()
                    except Exception:
                        logger.exception("Toggle IPC callback failed")

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._path.exists():
            try:
                self._path.unlink()
            except OSError:
                pass
