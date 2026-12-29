from __future__ import annotations

import os
import types
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from ai_assistant.hotkey import (
    HotkeyListener,
    format_hotkey,
    mouse_button_hotkey_for_number,
    parse_mouse_button,
    parse_mouse_button_number,
)
from ai_assistant.platform_support import get_cursor_position
from ai_assistant.platform_support.wayland import (
    CinnamonWaylandMouseListener,
    CompositorPointerSample,
    _CINNAMON_BUS_NAME,
    _build_install_hook_js,
    _parse_pointer_eval_payload,
    map_compositor_point_to_qt,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class MouseButtonParsingTests(unittest.TestCase):
    def test_parse_mouse_button_numbers(self) -> None:
        self.assertEqual(parse_mouse_button_number("mouse:button11"), 11)
        self.assertEqual(parse_mouse_button_number("mouse:11"), 11)
        self.assertEqual(parse_mouse_button_number("mouse:button8"), 8)
        self.assertEqual(parse_mouse_button_number("mouse:back"), 8)
        self.assertEqual(parse_mouse_button_number("mouse:x1"), 8)
        self.assertEqual(parse_mouse_button_number("mouse:forward"), 9)
        self.assertEqual(parse_mouse_button_number("mouse:x2"), 9)
        self.assertEqual(parse_mouse_button_number("mouse:button10"), 10)
        self.assertEqual(parse_mouse_button_number("mouse:button12"), 12)
        self.assertEqual(parse_mouse_button_number("mouse:middle"), 2)
        self.assertIsNone(parse_mouse_button_number("<ctrl>+<space>"))
        self.assertIsNone(parse_mouse_button_number("mouse:"))

    def test_mouse_button_hotkey_for_number_filters_disallowed_buttons(self) -> None:
        self.assertIsNone(mouse_button_hotkey_for_number(0))
        self.assertIsNone(mouse_button_hotkey_for_number(1))  # left
        self.assertIsNone(mouse_button_hotkey_for_number(3))  # right
        for scroll_btn in (4, 5, 6, 7):
            self.assertIsNone(mouse_button_hotkey_for_number(scroll_btn))

        self.assertEqual(mouse_button_hotkey_for_number(2), "mouse:middle")
        self.assertEqual(mouse_button_hotkey_for_number(8), "mouse:button8")
        self.assertEqual(mouse_button_hotkey_for_number(11), "mouse:button11")
        self.assertEqual(mouse_button_hotkey_for_number(12), "mouse:button12")

    def test_format_hotkey_mouse11(self) -> None:
        self.assertEqual(format_hotkey("mouse:button11"), "Maus: Maustaste 11")
        self.assertEqual(format_hotkey("mouse:11"), "Maus: Maustaste 11")
        btn = parse_mouse_button("mouse:button11")
        if btn is not None:
            self.assertEqual(getattr(btn, "value", None), 11)


class CompositorCoordinateMappingTests(unittest.TestCase):
    def test_parse_pointer_eval_payload(self) -> None:
        sample = _parse_pointer_eval_payload("[1420, 880, 0, 0, 2560, 1440, 0]")
        self.assertEqual(
            sample,
            CompositorPointerSample(
                x=1420.0,
                y=880.0,
                monitor_rect=(0, 0, 2560, 1440),
                monitor_index=0,
            ),
        )
        # Double-encoded JSON string resilience
        sample2 = _parse_pointer_eval_payload('"[512.4, 300.6]"')
        self.assertEqual(sample2, CompositorPointerSample(x=512.4, y=300.6))
        self.assertIsNone(_parse_pointer_eval_payload(""))
        self.assertIsNone(_parse_pointer_eval_payload("{}"))

    def test_map_compositor_point_direct_and_scaled_multimonitor(self) -> None:
        # Exact match with Qt screen (e.g. Cinnamon 2560x1440 -> Qt 2560x1440)
        direct = CompositorPointerSample(
            x=1910.2,
            y=412.7,
            monitor_rect=(0, 0, 2560, 1440),
            monitor_index=0,
        )
        self.assertEqual(
            map_compositor_point_to_qt(direct, [(0, 0, 2560, 1440)]),
            (1910, 413),
        )

        # Multi-monitor where monitor 1 has a different logical scale in Qt
        scaled = CompositorPointerSample(
            x=2560.0 + 1920.0,  # midpoint of 3840-wide compositor monitor 1
            y=1080.0,           # midpoint of 2160-high compositor monitor 1
            monitor_rect=(2560, 0, 3840, 2160),
            monitor_index=1,
        )
        qt_screens = [(0, 0, 2560, 1440), (2560, 0, 1920, 1080)]
        self.assertEqual(
            map_compositor_point_to_qt(scaled, qt_screens),
            (2560 + 960, 540),
        )

    def test_get_cursor_position_prefers_wayland_live_query(self) -> None:
        _ensure_qapp()
        with (
            patch("ai_assistant.platform_support.is_wayland", return_value=True),
            patch(
                "ai_assistant.platform_support.wayland.get_wayland_cursor_position",
                return_value=(1777, 933),
            ),
            patch("PyQt6.QtGui.QCursor.pos") as mock_qcursor,
        ):
            self.assertEqual(get_cursor_position(), (1777, 933))
            mock_qcursor.assert_not_called()


class WaylandMouseListenerTests(unittest.TestCase):
    def test_install_js_encodes_allowed_buttons_and_capture_mode(self) -> None:
        js_filtered = _build_install_hook_js("hook_1", ":1.99", {11, 8})
        self.assertIn("[8, 11]", js_filtered)
        self.assertIn('":1.99"', js_filtered)

        js_capture = _build_install_hook_js("hook_2", ":1.99", None)
        self.assertIn("const allowed = null;", js_capture)

    def test_dispatch_message_triggers_callback_and_handles_cinnamon_restart(self) -> None:
        received: list[tuple[int, CompositorPointerSample]] = []
        listener = CinnamonWaylandMouseListener(
            {11},
            lambda btn, sample: received.append((btn, sample)),
        )
        hook_id = listener._hook_id

        # Matching ButtonPressed signal
        msg = types.SimpleNamespace(
            body=(hook_id, 11, 1640, 920, 0, 0, 0, 2560, 1440)
        )
        listener._dispatch_message(MagicMock(), msg)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0][0], 11)
        self.assertEqual(received[0][1].x, 1640.0)
        self.assertEqual(received[0][1].y, 920.0)
        self.assertEqual(received[0][1].monitor_rect, (0, 0, 2560, 1440))

        # Foreign hook_id must be ignored
        foreign = types.SimpleNamespace(
            body=("other_hook", 11, 100, 100, 0, 0, 0, 2560, 1440)
        )
        listener._dispatch_message(MagicMock(), foreign)
        self.assertEqual(len(received), 1)

        # Cinnamon restart (NameOwnerChanged) re-installs hook
        with patch.object(listener, "_install_on_conn", return_value=True) as mock_install:
            restart_msg = types.SimpleNamespace(
                body=(_CINNAMON_BUS_NAME, ":1.10", ":1.55")
            )
            fake_conn = MagicMock()
            listener._dispatch_message(fake_conn, restart_msg)
            mock_install.assert_called_once_with(fake_conn)

    def test_hotkey_listener_uses_wayland_mouse_listener_without_pynput_duplicate(self) -> None:
        samples: list[CompositorPointerSample] = []
        plain_calls: list[int] = []

        with (
            patch("ai_assistant.hotkey.is_wayland", return_value=True),
            patch("ai_assistant.hotkey.CinnamonWaylandMouseListener") as mock_wl_cls,
            patch("ai_assistant.hotkey.mouse.Listener") as mock_pynput_mouse,
            patch("ai_assistant.hotkey.keyboard.GlobalHotKeys") as mock_global_kb,
        ):
            wl_instance = MagicMock()
            wl_instance.start.return_value = True
            mock_wl_cls.return_value = wl_instance

            kb_instance = MagicMock()
            mock_global_kb.return_value = kb_instance

            hk = HotkeyListener(
                ["<ctrl>+<shift>+<cmd>+<space>", "mouse:button11"],
                callback=lambda: plain_calls.append(1),
                sample_callback=samples.append,
            )
            hk.start()

            mock_wl_cls.assert_called_once()
            self.assertEqual(mock_wl_cls.call_args[0][0], {11})
            mock_pynput_mouse.assert_not_called()

            # Simulate Maustaste 11 press coming from Cinnamon Wayland
            on_wl_click = mock_wl_cls.call_args[0][1]
            sample = CompositorPointerSample(
                x=1234.0, y=567.0, monitor_rect=(0, 0, 2560, 1440), monitor_index=0
            )
            on_wl_click(11, sample)
            self.assertEqual(samples, [sample])
            self.assertEqual(plain_calls, [])

            # Non-configured button is ignored
            on_wl_click(8, sample)
            self.assertEqual(len(samples), 1)

            hk.stop()
            wl_instance.stop.assert_called_once()
            kb_instance.stop.assert_called_once()

    def test_hotkey_capture_dialog_captures_mouse11_on_wayland(self) -> None:
        _ensure_qapp()
        from ai_assistant.ui.hotkey_capture_dialog import HotkeyCaptureDialog

        with (
            patch("ai_assistant.ui.hotkey_capture_dialog.is_wayland", return_value=True),
            patch("ai_assistant.ui.hotkey_capture_dialog.CinnamonWaylandMouseListener") as mock_wl_cls,
            patch("ai_assistant.ui.hotkey_capture_dialog.mouse.Listener") as mock_pynput_mouse,
            patch("ai_assistant.ui.hotkey_capture_dialog.keyboard.Listener") as mock_kb,
        ):
            wl_instance = MagicMock()
            wl_instance.start.return_value = True
            mock_wl_cls.return_value = wl_instance
            mock_kb.return_value = MagicMock()

            dlg = HotkeyCaptureDialog()
            mock_pynput_mouse.assert_not_called()
            on_wl_click = mock_wl_cls.call_args[0][1]

            # Left click (1) must be ignored so OK/Cancel remain clickable
            on_wl_click(1, CompositorPointerSample(100, 100))
            self.assertEqual(dlg.hotkey(), "")

            # Button 11 is captured as mouse:button11
            on_wl_click(11, CompositorPointerSample(400, 300))
            QApplication.processEvents()
            self.assertEqual(dlg.hotkey(), "mouse:button11")

            dlg.reject()
            wl_instance.stop.assert_called()


if __name__ == "__main__":
    unittest.main()
