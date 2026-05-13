import sys

from PySide6.QtWidgets import QApplication

from paintora.ui import MainWindow, run_app


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        app = QApplication([])
        MainWindow()
        sys.exit(0)
    run_app()
