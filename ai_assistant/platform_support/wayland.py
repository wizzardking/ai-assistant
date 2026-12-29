"""Wayland integration helpers (live cursor position & global mouse buttons).

Under a Wayland compositor (such as Linux Mint Cinnamon's Muffin Wayland
session), running Qt via XWayland (``QT_QPA_PLATFORM=xcb``) has two classic
limitations whenever the pointer is over a native Wayland window:

1. ``QCursor.pos()`` queries XWayland's root pointer, which stays frozen at the
   last XWayland surface coordinate because Wayland does not send pointer motion
   events to XWayland while native Wayland clients hold pointer focus.
2. X11 ``XRecord`` mouse listeners (``pynput.mouse.Listener``) receive button
   events only when the pointer hovers over an XWayland window (such as the
   capture dialog itself), never over native Wayland windows.

When ``org.Cinnamon`` is available on the session D-Bus, we bridge both gaps
cleanly in userspace:
- Query ``global.get_pointer()`` + active monitor geometry over D-Bus (~1 ms)
  and map into Qt's ``QScreen`` coordinate space.
- Subscribe to ``Meta.CursorTracker``'s ``pointer-button`` signal inside
  Cinnamon, forwarding matching button presses via a unicast D-Bus signal tied
  to our connection's lifetime (auto-cleaned via ``Gio.bus_watch_name_on_connection``).
"""

from __future__ import annotations

import json
import logging
import math
import socket
import threading
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_CINNAMON_BUS_NAME = "org.Cinnamon"
_CINNAMON_OBJECT_PATH = "/org/Cinnamon"
_CINNAMON_INTERFACE = "org.Cinnamon"

_HOOK_OBJECT_PATH = "/io/github/ai_assistant/MouseHook"
_HOOK_INTERFACE = "io.github.ai_assistant.MouseHook"
_HOOK_SIGNAL = "ButtonPressed"

_POINTER_QUERY_JS = (
    "(() => {"
    " let [x, y] = global.get_pointer();"
    " let lm = imports.ui.main.layoutManager;"
    " let i = (lm && lm.findMonitorIndexAt) ? lm.findMonitorIndexAt(x, y) : -1;"
    " let m = (i >= 0 && lm.monitors) ? lm.monitors[i] : null;"
    " return m ? [x, y, m.x, m.y, m.width, m.height, i] : [x, y];"
    "})()"
)


@dataclass(frozen=True)
class CompositorPointerSample:
    x: float
    y: float
    monitor_rect: tuple[int, int, int, int] | None = None
    monitor_index: int = -1


def map_compositor_point_to_qt(
    sample: CompositorPointerSample,
    qt_screen_rects: Sequence[tuple[int, int, int, int]] | None = None,
) -> tuple[int, int]:
    """Map a compositor stage coordinate onto Qt's logical QScreen space."""
    if qt_screen_rects is None:
        qt_screen_rects = _current_qt_screen_rects()

    if sample.monitor_rect is not None and qt_screen_rects:
        mx, my, mw, mh = sample.monitor_rect
        if mw > 0 and mh > 0:
            if (mx, my, mw, mh) in qt_screen_rects:
                return round(sample.x), round(sample.y)

            if 0 <= sample.monitor_index < len(qt_screen_rects):
                target = qt_screen_rects[sample.monitor_index]
            elif len(qt_screen_rects) == 1:
                target = qt_screen_rects[0]
            else:
                target = min(
                    qt_screen_rects,
                    key=lambda r: (r[0] - mx) ** 2 + (r[1] - my) ** 2,
                )

            sx, sy, sw, sh = target
            if sw > 0 and sh > 0:
                qx = sx + ((sample.x - mx) / mw) * sw
                qy = sy + ((sample.y - my) / mh) * sh
                return round(qx), round(qy)

    return round(sample.x), round(sample.y)


def _current_qt_screen_rects() -> list[tuple[int, int, int, int]]:
    try:
        from PyQt6.QtGui import QGuiApplication

        if QGuiApplication.instance() is None:
            return []
        rects: list[tuple[int, int, int, int]] = []
        for screen in QGuiApplication.screens():
            g = screen.geometry()
            rects.append((g.x(), g.y(), g.width(), g.height()))
        return rects
    except Exception:
        return []


def _parse_pointer_eval_payload(raw_json: str) -> CompositorPointerSample | None:
    if not raw_json:
        return None
    try:
        data = json.loads(raw_json)
        if isinstance(data, str):
            data = json.loads(data)
    except Exception:
        return None

    if not isinstance(data, list) or len(data) < 2:
        return None

    try:
        x = float(data[0])
        y = float(data[1])
    except (TypeError, ValueError):
        return None

    if not (math.isfinite(x) and math.isfinite(y)):
        return None

    if len(data) >= 6:
        try:
            mx, my, mw, mh = int(data[2]), int(data[3]), int(data[4]), int(data[5])
            mon_idx = int(data[6]) if len(data) >= 7 else -1
            mon_rect = (mx, my, mw, mh) if mw > 0 and mh > 0 else None
            return CompositorPointerSample(
                x=x, y=y, monitor_rect=mon_rect, monitor_index=mon_idx
            )
        except (TypeError, ValueError):
            pass

    return CompositorPointerSample(x=x, y=y)


class _CinnamonEvalClient:
    """Reusable session-bus client for fast (<2 ms) ``org.Cinnamon.Eval`` calls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conn = None

    def eval_js(self, script: str, timeout: float = 0.15) -> tuple[bool, str] | None:
        try:
            from jeepney import DBusAddress, MessageType, new_method_call
            from jeepney.io.blocking import open_dbus_connection
        except Exception:
            return None

        addr = DBusAddress(
            _CINNAMON_OBJECT_PATH,
            bus_name=_CINNAMON_BUS_NAME,
            interface=_CINNAMON_INTERFACE,
        )

        with self._lock:
            for attempt in range(2):
                if self._conn is None:
                    try:
                        self._conn = open_dbus_connection("SESSION")
                    except Exception:
                        self._conn = None
                        return None
                try:
                    msg = new_method_call(addr, "Eval", "s", (script,))
                    reply = self._conn.send_and_get_reply(msg, timeout=timeout)
                    if reply.header.message_type != MessageType.method_return:
                        return None
                    body = reply.body
                    if (
                        isinstance(body, tuple)
                        and len(body) == 2
                        and isinstance(body[0], bool)
                    ):
                        return body[0], str(body[1])
                    return None
                except (OSError, EOFError, TimeoutError):
                    try:
                        self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if attempt == 1:
                        return None
                except Exception:
                    return None
        return None


_eval_client = _CinnamonEvalClient()


def query_cinnamon_pointer(timeout: float = 0.15) -> CompositorPointerSample | None:
    """Query Cinnamon's compositor for the live Wayland pointer coordinates."""
    res = _eval_client.eval_js(_POINTER_QUERY_JS, timeout=timeout)
    if res is None:
        return None
    ok, payload = res
    if not ok:
        return None
    return _parse_pointer_eval_payload(payload)


def get_wayland_cursor_position() -> tuple[int, int] | None:
    """Return live ``(x, y)`` in Qt global screen coordinates if available."""
    sample = query_cinnamon_pointer()
    if sample is None:
        return None
    return map_compositor_point_to_qt(sample)


def _build_install_hook_js(
    hook_id: str,
    owner_name: str,
    buttons: set[int] | None,
) -> str:
    hook_lit = json.dumps(hook_id)
    owner_lit = json.dumps(owner_name)
    allowed_lit = json.dumps(sorted(buttons)) if buttons is not None else "null"
    path_lit = json.dumps(_HOOK_OBJECT_PATH)
    iface_lit = json.dumps(_HOOK_INTERFACE)
    sig_lit = json.dumps(_HOOK_SIGNAL)

    return (
        "(() => {"
        " const Gio = imports.gi.Gio;"
        " const GLib = imports.gi.GLib;"
        " const Meta = imports.gi.Meta;"
        f" const hookId = {hook_lit};"
        f" const owner = {owner_lit};"
        f" const allowed = {allowed_lit};"
        " if (!global.__aiAssistantMouseHooks) { global.__aiAssistantMouseHooks = {}; }"
        " const prev = global.__aiAssistantMouseHooks[hookId];"
        " if (prev && prev.cleanup) { try { prev.cleanup(); } catch (e) {} }"
        " const tracker = Meta.CursorTracker.get_for_display(global.display);"
        " if (!tracker) { return false; }"
        " let cleaned = false;"
        " let sigId = 0;"
        " let watchId = 0;"
        " const cleanup = () => {"
        "   if (cleaned) return;"
        "   cleaned = true;"
        "   if (sigId) { try { tracker.disconnect(sigId); } catch (e) {} sigId = 0; }"
        "   if (watchId) { try { Gio.bus_unwatch_name(watchId); } catch (e) {} watchId = 0; }"
        "   if (global.__aiAssistantMouseHooks) { delete global.__aiAssistantMouseHooks[hookId]; }"
        " };"
        " sigId = tracker.connect('pointer-button', (_t, btn, pressed) => {"
        "   if (!pressed) return;"
        "   if (allowed !== null) {"
        "     if (allowed.indexOf(btn) === -1) return;"
        "   } else {"
        "     if (btn < 1 || btn === 1 || btn === 3 || (btn >= 4 && btn <= 7)) return;"
        "   }"
        "   try {"
        "     let [x, y] = global.get_pointer();"
        "     let lm = imports.ui.main.layoutManager;"
        "     let idx = (lm && lm.findMonitorIndexAt) ? lm.findMonitorIndexAt(x, y) : -1;"
        "     let m = (idx >= 0 && lm.monitors) ? lm.monitors[idx] : null;"
        "     let mx = m ? m.x : 0;"
        "     let my = m ? m.y : 0;"
        "     let mw = m ? m.width : 0;"
        "     let mh = m ? m.height : 0;"
        "     Gio.DBus.session.emit_signal("
        f"       owner, {path_lit}, {iface_lit}, {sig_lit},"
        "       new GLib.Variant('(siiiiiiii)', ["
        "         hookId, btn, Math.round(x), Math.round(y), idx, mx, my, mw, mh"
        "       ])"
        "     );"
        "   } catch (e) {}"
        " });"
        " watchId = Gio.bus_watch_name_on_connection("
        "   Gio.DBus.session, owner, Gio.BusNameWatcherFlags.NONE, null, () => cleanup()"
        " );"
        " global.__aiAssistantMouseHooks[hookId] = { cleanup };"
        " return true;"
        "})()"
    )


def _build_cleanup_hook_js(hook_id: str) -> str:
    hook_lit = json.dumps(hook_id)
    return (
        "(() => {"
        f" const h = global.__aiAssistantMouseHooks && global.__aiAssistantMouseHooks[{hook_lit}];"
        " if (h && h.cleanup) { h.cleanup(); return true; }"
        " return false;"
        "})()"
    )


class CinnamonWaylandMouseListener:
    """Global mouse-button listener on Cinnamon Wayland via ``Meta.CursorTracker``."""

    def __init__(
        self,
        buttons: set[int] | None,
        on_button: Callable[[int, CompositorPointerSample], None],
    ) -> None:
        self._buttons = set(buttons) if buttons is not None else None
        self._on_button = on_button
        self._hook_id = f"ai_assistant_{uuid.uuid4().hex}"
        self._conn = None
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self) -> bool:
        self.stop()
        if self._buttons is not None and not self._buttons:
            return False

        try:
            from jeepney import MatchRule
            from jeepney.bus_messages import message_bus
            from jeepney.io.blocking import Proxy, open_dbus_connection
        except Exception:
            logger.debug("jeepney unavailable; cannot use Cinnamon Wayland mouse hook")
            return False

        try:
            conn = open_dbus_connection("SESSION")
        except Exception:
            logger.debug("Could not open session D-Bus connection for mouse hook")
            return False

        button_rule = MatchRule(
            type="signal",
            interface=_HOOK_INTERFACE,
            member=_HOOK_SIGNAL,
            path=_HOOK_OBJECT_PATH,
        )
        owner_rule = MatchRule(
            type="signal",
            sender="org.freedesktop.DBus",
            interface="org.freedesktop.DBus",
            member="NameOwnerChanged",
            path="/org/freedesktop/DBus",
        )
        owner_rule.add_arg_condition(0, _CINNAMON_BUS_NAME)

        queue: deque = deque(maxlen=128)
        btn_filter = conn.filter(button_rule, queue=queue)
        owner_filter = conn.filter(owner_rule, queue=queue)
        btn_filter.__enter__()
        owner_filter.__enter__()

        try:
            Proxy(message_bus, conn, timeout=0.5).AddMatch(owner_rule)
        except Exception:
            pass

        if not self._install_on_conn(conn):
            try:
                owner_filter.__exit__(None, None, None)
                btn_filter.__exit__(None, None, None)
                conn.close()
            except Exception:
                pass
            return False

        self._conn = conn
        self._running = True
        self._thread = threading.Thread(
            target=self._serve,
            args=(conn, queue, btn_filter, owner_filter),
            name=f"cinnamon-mouse-{self._hook_id[:16]}",
            daemon=True,
        )
        self._thread.start()
        return True

    def _install_on_conn(self, conn) -> bool:
        from jeepney import DBusAddress, MessageType, new_method_call

        owner = getattr(conn, "unique_name", None)
        if not owner:
            return False
        script = _build_install_hook_js(self._hook_id, owner, self._buttons)
        addr = DBusAddress(
            _CINNAMON_OBJECT_PATH,
            bus_name=_CINNAMON_BUS_NAME,
            interface=_CINNAMON_INTERFACE,
        )
        try:
            reply = conn.send_and_get_reply(
                new_method_call(addr, "Eval", "s", (script,)),
                timeout=0.5,
            )
            if reply.header.message_type != MessageType.method_return:
                return False
            ok, payload = reply.body
            return bool(ok and payload == "true")
        except Exception:
            logger.debug("Cinnamon mouse hook Eval failed", exc_info=True)
            return False

    def _serve(self, conn, queue: deque, btn_filter, owner_filter) -> None:
        try:
            while self._running:
                try:
                    msg = conn.recv_until_filtered(queue, timeout=0.5)
                except TimeoutError:
                    continue
                except (OSError, EOFError, ValueError):
                    break
                except Exception:
                    logger.debug("Wayland mouse hook receive error", exc_info=True)
                    break

                if not self._running:
                    break

                self._dispatch_message(conn, msg)
        finally:
            try:
                owner_filter.__exit__(None, None, None)
            except Exception:
                pass
            try:
                btn_filter.__exit__(None, None, None)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    def _dispatch_message(self, conn, msg) -> None:
        body = getattr(msg, "body", None)
        if not isinstance(body, tuple):
            return

        # NameOwnerChanged(name, old_owner, new_owner) -> re-install after Cinnamon restart
        if len(body) == 3 and body[0] == _CINNAMON_BUS_NAME:
            new_owner = body[2]
            if new_owner:
                logger.info("Cinnamon D-Bus owner changed; re-installing mouse hook")
                self._install_on_conn(conn)
            return

        # ButtonPressed(hookId, btn, x, y, idx, mx, my, mw, mh)
        if len(body) == 9 and body[0] == self._hook_id:
            _, btn, x, y, mon_idx, mx, my, mw, mh = body
            mon_rect = (int(mx), int(my), int(mw), int(mh)) if mw > 0 and mh > 0 else None
            sample = CompositorPointerSample(
                x=float(x),
                y=float(y),
                monitor_rect=mon_rect,
                monitor_index=int(mon_idx),
            )
            try:
                self._on_button(int(btn), sample)
            except Exception:
                logger.exception("Wayland mouse button callback failed")

    def stop(self) -> None:
        was_running = self._running
        self._running = False
        conn = self._conn
        self._conn = None

        if conn is not None:
            sock = getattr(conn, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            try:
                conn.close()
            except Exception:
                pass

        if was_running:
            _eval_client.eval_js(_build_cleanup_hook_js(self._hook_id), timeout=0.15)

        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
