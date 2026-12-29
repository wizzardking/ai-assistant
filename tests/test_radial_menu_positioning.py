from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtWidgets import QApplication

from ai_assistant.config import AppConfig, ModuleSettings
from ai_assistant.modules.registry import create_default_registry
from ai_assistant.platform_support.wayland import CompositorPointerSample
from ai_assistant.ui.layout_utils import compute_radial_layout
from ai_assistant.ui.radial_menu import RadialMenu


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class RadialMenuPlacementTests(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_qapp()

    def test_compute_placement_keeps_wheel_exact_on_cursor_within_label_reserve_zone(self) -> None:
        """Regression test: when the cursor is e.g. 160 px from the screen edge,
        the 128-px radial wheel fits with >30 px margin and must NOT be pushed
        away to 220 px just because of transparent hover-label canvas reserve.
        """
        layout = compute_radial_layout(8)  # icon_size=32, radius=112 -> extent=128
        wheel_extent = layout.radius + (layout.icon_size + 1) // 2
        width = height = (layout.radius + layout.icon_size + 56) * 2 + 40  # 440
        area = QRect(0, 0, 2560, 1400)

        cx, cy, win_x, win_y = RadialMenu.compute_placement(
            160, 160, width, height, wheel_extent, area
        )
        self.assertEqual((cx, cy), (160, 160))
        self.assertEqual((win_x, win_y), (0, 0))

    def test_compute_placement_clamps_near_all_edges_with_margin(self) -> None:
        layout = compute_radial_layout(8)  # extent=128
        wheel_extent = layout.radius + (layout.icon_size + 1) // 2
        width = height = 440
        area = QRect(0, 0, 2560, 1400)  # 40 px bottom panel
        clearance = wheel_extent + RadialMenu.SCREEN_EDGE_MARGIN  # 144

        # Top-left corner
        cx, cy, win_x, win_y = RadialMenu.compute_placement(
            5, 5, width, height, wheel_extent, area
        )
        self.assertEqual((cx, cy), (clearance, clearance))
        self.assertGreaterEqual(win_x, area.x())
        self.assertGreaterEqual(win_y, area.y())
        # Outermost left/top icon edge is >= SCREEN_EDGE_MARGIN from screen edge
        self.assertGreaterEqual(cx - wheel_extent, area.x() + RadialMenu.SCREEN_EDGE_MARGIN)
        self.assertGreaterEqual(cy - wheel_extent, area.y() + RadialMenu.SCREEN_EDGE_MARGIN)

        # Bottom-right corner near Cinnamon panel
        cx2, cy2, win_x2, win_y2 = RadialMenu.compute_placement(
            2555, 1398, width, height, wheel_extent, area
        )
        self.assertEqual((cx2, cy2), (2560 - clearance, 1400 - clearance))
        self.assertLessEqual(win_x2 + width, area.x() + area.width())
        self.assertLessEqual(win_y2 + height, area.y() + area.height())
        self.assertLessEqual(
            cx2 + wheel_extent,
            area.x() + area.width() - RadialMenu.SCREEN_EDGE_MARGIN,
        )
        self.assertLessEqual(
            cy2 + wheel_extent,
            area.y() + area.height() - RadialMenu.SCREEN_EDGE_MARGIN,
        )

        # Secondary monitor with non-zero origin
        area_right = QRect(2560, 120, 1920, 1040)
        cx3, cy3, win_x3, win_y3 = RadialMenu.compute_placement(
            2565, 125, width, height, wheel_extent, area_right
        )
        self.assertEqual((cx3, cy3), (2560 + clearance, 120 + clearance))
        self.assertGreaterEqual(win_x3, 2560)
        self.assertGreaterEqual(win_y3, 120)

    def test_show_at_places_all_hit_targets_inside_widget_and_screen(self) -> None:
        from PyQt6.QtGui import QGuiApplication

        menu = RadialMenu()
        registry = create_default_registry()
        modules = registry.all()
        screen = QGuiApplication.primaryScreen()
        assert screen is not None
        area = screen.availableGeometry()
        sw, sh = area.width(), area.height()

        # Test interior, label-reserve zone, and near-edge opens against actual screen
        for anchor_x, anchor_y in (
            (sw // 2, sh // 2),
            (150, 150),
            (sw - 5, sh - 5),
            (5, 5),
        ):
            menu.show_at(
                anchor_x,
                anchor_y,
                modules,
                lambda _mid, dp: ModuleSettings(prompt=dp),
            )
            self.assertEqual(menu.pos(), QPoint(menu._win_x, menu._win_y))
            for target in menu._hit_targets:
                tx, ty, tw, th = target.rect
                # Must lie completely inside the widget canvas
                self.assertGreaterEqual(tx, 0)
                self.assertGreaterEqual(ty, 0)
                self.assertLessEqual(tx + tw, menu.width())
                self.assertLessEqual(ty + th, menu.height())

                # Global icon rect must respect SCREEN_EDGE_MARGIN inside screen
                gx = menu._win_x + tx
                gy = menu._win_y + ty
                self.assertGreaterEqual(gx, area.x() + RadialMenu.SCREEN_EDGE_MARGIN - 1)
                self.assertGreaterEqual(gy, area.y() + RadialMenu.SCREEN_EDGE_MARGIN - 1)
                self.assertLessEqual(
                    gx + tw, area.x() + sw - RadialMenu.SCREEN_EDGE_MARGIN + 1
                )
                self.assertLessEqual(
                    gy + th, area.y() + sh - RadialMenu.SCREEN_EDGE_MARGIN + 1
                )
            menu.close_menu()


class AppControllerPositioningTests(unittest.TestCase):
    def test_controller_opens_at_live_wayland_cursor_and_sample_coordinates(self) -> None:
        app = _ensure_qapp()
        from ai_assistant.app_controller import AppController

        with (
            patch("ai_assistant.app_controller.load_config", return_value=AppConfig()),
            patch("ai_assistant.app_controller.ToggleServer") as mock_toggle_cls,
            patch("ai_assistant.app_controller.HotkeyListener") as mock_hk_cls,
            patch("ai_assistant.app_controller.ClipboardCaptureWorker") as mock_worker_cls,
            patch("ai_assistant.app_controller.get_cursor_position", return_value=(612, 334)) as mock_pos,
        ):
            mock_toggle_cls.return_value = MagicMock()
            mock_hk_cls.return_value = MagicMock()
            worker = MagicMock()
            mock_worker_cls.return_value = worker

            ctrl = AppController(app)
            try:
                with patch.object(ctrl._radial_menu, "show_at") as mock_show:
                    # 1) Keyboard / --toggle path uses live get_cursor_position()
                    ctrl._open_menu()
                    mock_pos.assert_called_once()
                    self.assertEqual(mock_show.call_args[0][0], 612)
                    self.assertEqual(mock_show.call_args[0][1], 334)

                # 2) Wayland mouse button sample path uses exact click coordinates
                from PyQt6.QtGui import QGuiApplication

                scr = QGuiApplication.primaryScreen()
                assert scr is not None
                g = scr.geometry()
                sample = CompositorPointerSample(
                    x=445.0,
                    y=278.0,
                    monitor_rect=(g.x(), g.y(), g.width(), g.height()),
                    monitor_index=0,
                )
                with patch.object(ctrl._radial_menu, "show_at") as mock_show2:
                    ctrl._open_menu_from_sample(sample)
                    self.assertEqual(mock_show2.call_args[0][0], 445)
                    self.assertEqual(mock_show2.call_args[0][1], 278)
            finally:
                ctrl.shutdown()


if __name__ == "__main__":
    unittest.main()
