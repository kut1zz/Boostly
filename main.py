import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from pathlib import Path
from boostly.ui import BoostlyWindow

def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Boostly")
    app.setOrganizationName("Boostly")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "boostly.ico")))
    app.setStyle("Fusion")
    window = BoostlyWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
