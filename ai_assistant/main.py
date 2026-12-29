from __future__ import annotations

import logging
import os
import sys
import traceback

from ai_assistant.ipc import send_toggle
from ai_assistant.platform_support import is_wayland


def main() -> None:
    if "--toggle" in sys.argv[1:]:
        ok = send_toggle()
        sys.exit(0 if ok else 1)

    # On Wayland, native Qt Wayland cannot query global cursor coordinates or
    # position frameless popups at the cursor. Running via XWayland (xcb)
    # preserves cursor-anchored radial menus and primary-selection access.
    if is_wayland() and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"

    from PyQt6.QtWidgets import QApplication

    from ai_assistant.app_controller import AppController

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    logger = logging.getLogger(__name__)

    def _global_exception_hook(exc_type, exc_value, exc_tb) -> None:
        """Log uncaught exceptions but keep the application running."""
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.error(
            "Uncaught exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )

    sys.excepthook = _global_exception_hook

    app = QApplication(sys.argv)
    app.setApplicationName("AI Assistant")
    app.setQuitOnLastWindowClosed(False)

    controller = AppController(app)
    app.aboutToQuit.connect(controller.shutdown)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
