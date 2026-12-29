"""Platform-specific backends (clipboard, etc.).

Importing this package returns the appropriate backend factories for the
current operating system. Linux uses ``xclip`` for X11 clipboards, while
Windows and macOS rely on the Qt clipboard.
"""

from __future__ import annotations

import os
import sys

from .base import ClipboardBackend, NullClipboardBackend  # noqa: F401


def get_clipboard_backend() -> ClipboardBackend:
    if sys.platform.startswith("win"):
        from .windows import WindowsClipboardBackend
        return WindowsClipboardBackend()
    if sys.platform == "darwin":
        from .macos import MacClipboardBackend
        return MacClipboardBackend()
    from .linux import LinuxClipboardBackend
    return LinuxClipboardBackend()


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def is_wayland() -> bool:
    if not is_linux():
        return False
    session = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    return session == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def get_cursor_position() -> tuple[int, int]:
    """Return the live global cursor position in Qt logical screen coordinates.

    Under Wayland + XWayland, ``QCursor.pos()`` stays frozen while the pointer
    moves over native Wayland windows, so we query the Wayland compositor first
    and fall back to ``QCursor.pos()`` otherwise.
    """
    if is_wayland():
        from .wayland import get_wayland_cursor_position

        pos = get_wayland_cursor_position()
        if pos is not None:
            return pos

    from PyQt6.QtGui import QCursor

    qpos = QCursor.pos()
    return qpos.x(), qpos.y()
