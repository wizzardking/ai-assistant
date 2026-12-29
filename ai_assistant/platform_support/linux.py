"""Linux clipboard backend (wl-clipboard on Wayland when available, xclip otherwise)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from ai_assistant.platform_support import is_wayland

logger = logging.getLogger(__name__)


def _find_xclip() -> str | None:
    system = shutil.which("xclip")
    if system:
        return system
    project_root = Path(__file__).resolve().parents[2]
    local = project_root / ".local-lib" / "usr" / "bin" / "xclip"
    if local.is_file():
        return str(local)
    return None


def _xclip_env(xclip_path: str) -> dict[str, str]:
    env = os.environ.copy()
    local_lib = Path(xclip_path).resolve().parents[1] / "lib" / "x86_64-linux-gnu"
    if local_lib.is_dir():
        existing = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{local_lib}:{existing}" if existing else str(local_lib)
    env.setdefault("DISPLAY", ":0")
    return env


class LinuxClipboardBackend:
    """Linux clipboard backend supporting both X11 and Wayland sessions."""

    def __init__(self) -> None:
        self._wayland = is_wayland()
        self._wl_paste = shutil.which("wl-paste") if self._wayland else None
        self._wl_copy = shutil.which("wl-copy") if self._wayland else None
        self._xclip = _find_xclip()
        self._env = _xclip_env(self._xclip) if self._xclip else None
        if self._wl_paste and self._wl_copy:
            logger.info("Using wl-clipboard on Wayland")
        elif self._xclip:
            logger.info("Using xclip at %s", self._xclip)
        else:
            logger.warning("No clipboard CLI found – falling back to Qt clipboard")

    def _qt_clipboard(self):
        from PyQt6.QtWidgets import QApplication
        return QApplication.clipboard()

    def _run_xclip_read(self, selection: str) -> str | None:
        if not self._xclip:
            return None
        try:
            result = subprocess.run(
                [self._xclip, "-selection", selection, "-o"],
                capture_output=True,
                env=self._env,
                timeout=2,
            )
            if result.returncode == 0:
                return result.stdout.decode("utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            logger.warning("xclip (%s) read timeout", selection)
        except Exception:
            logger.exception("xclip (%s) read failed", selection)
        return None

    def read_primary(self) -> str:
        """Read the X11/Wayland primary selection (currently highlighted text)."""
        if self._wl_paste:
            try:
                result = subprocess.run(
                    [self._wl_paste, "--primary", "--no-newline"],
                    capture_output=True,
                    timeout=2,
                )
                if result.returncode == 0:
                    return result.stdout.decode("utf-8", errors="replace")
            except subprocess.TimeoutExpired:
                logger.warning("wl-paste primary read timeout")
            except Exception:
                logger.exception("wl-paste primary read failed")
        text = self._run_xclip_read("primary")
        if text is not None:
            return text
        cb = self._qt_clipboard()
        if cb is not None and cb.supportsSelection():
            from PyQt6.QtGui import QClipboard
            return cb.text(QClipboard.Mode.Selection) or ""
        return ""

    def read_text(self) -> str:
        if self._wl_paste:
            try:
                result = subprocess.run(
                    [self._wl_paste, "--no-newline"],
                    capture_output=True,
                    timeout=2,
                )
                if result.returncode == 0:
                    return result.stdout.decode("utf-8", errors="replace")
            except subprocess.TimeoutExpired:
                logger.warning("wl-paste read timeout")
            except Exception:
                logger.exception("wl-paste read failed")
        text = self._run_xclip_read("clipboard")
        if text is not None:
            return text
        cb = self._qt_clipboard()
        return cb.text() if cb is not None else ""

    def write_text(self, text: str) -> None:
        if self._wl_copy:
            try:
                proc = subprocess.Popen(
                    [self._wl_copy],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                proc.communicate(input=text.encode("utf-8"), timeout=2)
                return
            except subprocess.TimeoutExpired:
                logger.warning("wl-copy write timeout")
            except Exception:
                logger.exception("wl-copy write failed")
        if self._xclip:
            try:
                proc = subprocess.Popen(
                    [self._xclip, "-selection", "clipboard", "-i"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=self._env,
                )
                proc.communicate(input=text.encode("utf-8"), timeout=2)
                return
            except subprocess.TimeoutExpired:
                logger.warning("xclip write timeout")
            except Exception:
                logger.exception("xclip write failed")
        cb = self._qt_clipboard()
        if cb is not None:
            cb.setText(text)
