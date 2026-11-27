import platform
import json
import subprocess
import time
from datetime import datetime, timedelta
import psutil
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QObject, QRunnable, QThreadPool, Signal, QSize, QFileInfo
from PySide6.QtGui import QPainter, QPen, QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QFrame, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QGridLayout, QStackedWidget, QMessageBox, QProgressBar,
    QTextEdit, QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit, QComboBox,
    QListWidget, QListWidgetItem, QFileDialog, QInputDialog, QFileIconProvider, QScrollArea
)
from PySide6.QtCore import QSettings
from .system_info import get_system_snapshot, get_gpu_snapshot, gb
from .optimizer import analyze_temp_files, clean_old_temp_files
from .processes import get_process_snapshot, mb

STYLESHEET = """
QMainWindow, QWidget#root { background: #0a0c13; color: #edf0fa; }
QWidget { color: #edf0fa; font-family: Segoe UI, Arial; font-size: 10pt; }
QFrame#sidebar { background: #101421; border-right: 1px solid #242b40; }
QFrame#card { background: #141a2a; border: 1px solid #29314a; border-radius: 15px; }
QLabel#brand { color: #a78bfa; font-size: 18pt; font-weight: 900; letter-spacing: 1px; }
QLabel#muted { color: #929db6; }
QLabel#title { font-size: 23pt; font-weight: 800; }
QLabel#metric { font-size: 24pt; font-weight: 800; }
QPushButton { background: #202941; border: 1px solid #34405d; border-radius: 9px;
 padding: 10px 14px; color: #f4f2ff; }
QPushButton:hover { background: #2b3654; border-color: #9275f5; }
QPushButton#nav { background: transparent; border: 0; text-align: left; padding: 12px; color: #aeb8cf; }
QPushButton#nav:hover { background: #1d263b; }
QPushButton#primary { background: #7957ed; border: 0; font-weight: 700; }
QPushButton#primary:hover { background: #8c70f5; }
QProgressBar { background: #242d43; border: 0; border-radius: 5px; height: 9px; }
QProgressBar::chunk { background: #9b7cff; border-radius: 5px; }
QTextEdit { background: #101625; border: 1px solid #29314a; border-radius: 10px; padding: 10px; }
QLineEdit, QComboBox { background: #101625; border: 1px solid #29314a; border-radius: 9px; padding: 10px 12px; color: #edf0fa; selection-background-color: #7957ed; }
QLineEdit:focus, QComboBox:focus { border-color: #8b72f6; }
QTableWidget { background: #101625; alternate-background-color: #151d2e; border: 0; gridline-color: #252e43; border-radius: 10px; selection-background-color: #35275f; selection-color: #ffffff; }
QTableWidget::item { padding: 8px 10px; border-bottom: 1px solid #202a3e; }
QListWidget { background: transparent; border: 0; outline: 0; padding: 5px; }
QListWidget::item { background: #101625; border: 1px solid #29314a; border-radius: 12px; color: #edf0fa; padding: 12px; margin: 5px; }
QListWidget::item:hover { background: #192238; border: 1px solid #6755b8; }
QListWidget::item:selected { background: #252044; border: 1px solid #9275f5; color: #ffffff; }
QHeaderView::section { background: #1a2235; color: #aeb8cf; border: 0; border-bottom: 1px solid #303a54; padding: 11px 10px; font-weight: 700; }
QScrollBar:vertical { background: #0e1421; width: 10px; margin: 2px; border-radius: 5px; }
QScrollBar::handle:vertical { background: #394360; min-height: 28px; border-radius: 5px; }
QScrollBar::handle:vertical:hover { background: #7957ed; }
"""



class WorkerSignals(QObject):
    finished = Signal(str, object, str)


class TaskWorker(QRunnable):
    """Run potentially slow system operations outside the GUI thread."""
    def __init__(self, task_name, function):
        super().__init__()
        self.task_name = task_name
        self.function = function
        self.signals = WorkerSignals()

    def run(self):
        try:
            result = self.function()
            self.signals.finished.emit(self.task_name, result, "")
        except Exception as exc:
            self.signals.finished.emit(self.task_name, None, str(exc))


class HistoryChart(QWidget):
    """Small dependency-free line chart for recent CPU/RAM samples."""
    def __init__(self, title, color, parent=None):
        super().__init__(parent)
        self.title = title
        self.line_color = QColor(color)
        self.values = []
        self.setMinimumHeight(175)

    def sizeHint(self):
        return QSize(420, 190)

    def add_value(self, value):
        self.values.append(max(0.0, min(100.0, float(value))))
        self.values = self.values[-60:]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor('#141a2a'))
        painter.setPen(QColor('#aeb8cf'))
        painter.setFont(QFont('Segoe UI', 9, QFont.Bold))
        painter.drawText(14, 22, self.title)
        left, right, top, bottom = 34, self.width() - 14, 38, self.height() - 25
        if right <= left or bottom <= top:
            return
        painter.setPen(QPen(QColor('#29314a'), 1, Qt.DashLine))
        for pct in (0, 25, 50, 75, 100):
            y = bottom - (bottom - top) * pct / 100
            painter.drawLine(left, int(y), right, int(y))
            painter.setPen(QColor('#7f8aa5'))
            painter.drawText(3, int(y + 4), f'{pct}')
            painter.setPen(QPen(QColor('#29314a'), 1, Qt.DashLine))
        if not self.values:
            painter.setPen(QColor('#7f8aa5'))
            painter.drawText(left + 8, top + 28, 'Collecting performance data…')
            return
        points = []
        count = max(2, len(self.values))
        for i, value in enumerate(self.values):
            x = left + (right - left) * i / (count - 1)
            y = bottom - (bottom - top) * value / 100
            points.append((int(x), int(y)))
        painter.setPen(QPen(self.line_color, 2.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for a, b in zip(points, points[1:]):
            painter.drawLine(a[0], a[1], b[0], b[1])
        painter.setPen(QColor('#edf0fa'))
        painter.drawText(right - 52, 22, f'{self.values[-1]:.0f}%')
        painter.end()



class GameStatsChart(QWidget):
    """Compact horizontal bar chart of locally tracked playtime per game."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.games = []
        self.setMinimumHeight(150)

    def sizeHint(self):
        return QSize(480, 180)

    def set_games(self, games):
        self.games = sorted(
            [(str(g.get("name", "Game")), max(0, int(g.get("total_seconds", 0)))) for g in games],
            key=lambda item: item[1], reverse=True
        )[:5]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor('#141a2a'))
        painter.setPen(QColor('#edf0fa'))
        painter.setFont(QFont('Segoe UI', 9, QFont.Bold))
        painter.drawText(12, 20, 'TOP GAMES BY TRACKED PLAYTIME')
        rows = [(name, seconds) for name, seconds in self.games if seconds > 0]
        if not rows:
            painter.setPen(QColor('#929db6'))
            painter.drawText(12, 55, 'Playtime statistics will appear here after a game session.')
            painter.end()
            return
        max_seconds = max(seconds for _, seconds in rows) or 1
        row_height = 25
        top = 34
        bar_left = min(190, max(110, self.width() // 2))
        bar_right = self.width() - 65
        for i, (name, seconds) in enumerate(rows):
            y = top + i * row_height
            painter.setPen(QColor('#cbd5e1'))
            painter.drawText(12, y + 15, painter.fontMetrics().elidedText(name, Qt.ElideRight, bar_left - 22))
            width = max(2, int((bar_right - bar_left) * seconds / max_seconds))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#8b72f6'))
            painter.drawRoundedRect(bar_left, y + 3, width, 12, 5, 5)
            hours, rem = divmod(seconds, 3600)
            minutes = rem // 60
            label = f'{hours}h {minutes}m' if hours else f'{minutes}m'
            painter.setPen(QColor('#aeb8cf'))
            painter.drawText(bar_right + 7, y + 14, label)
        painter.end()

def card(title, value="—", detail=""):
    frame = QFrame()
    frame.setObjectName("card")
    frame.setMinimumHeight(132)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(17, 15, 17, 15)
    layout.setSpacing(7)
    name = QLabel(title.upper())
    name.setObjectName("muted")
    name.setWordWrap(True)
    number = QLabel(value)
    number.setObjectName("metric")
    number.setWordWrap(True)
    number.setMinimumHeight(36)
    number.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    note = QLabel(detail)
    note.setObjectName("muted")
    note.setWordWrap(True)
    note.setMinimumHeight(30)
    note.setAlignment(Qt.AlignLeft | Qt.AlignTop)
    layout.addWidget(name)
    layout.addWidget(number)
    layout.addWidget(note, 1)
    return frame, number, note

class BoostlyWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Boostly 0.13.0")
        self.setWindowIcon(QIcon(str(Path(__file__).resolve().parent.parent / "assets" / "boostly.ico")))
        self.resize(1120, 740)
        self.setMinimumSize(940, 640)
        self.setStyleSheet(STYLESHEET)
        self.thread_pool = QThreadPool.globalInstance()
        self._tasks_running = set()
        self._workers = []
        self.profile_settings = QSettings("Boostly", "Boostly")
        self.game_library = self._load_game_library()
        self._active_game_key = None
        self._game_session_previous_profile = None
        self._pending_game_key = None
        self._pending_game_until = 0.0
        self._active_game_started_at = None
        self._icon_provider = QFileIconProvider()

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 24, 18, 18)
        side.setSpacing(8)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(9)
        brand_icon = QLabel()
        brand_icon.setFixedSize(38, 38)
        brand_pixmap = QPixmap(str(Path(__file__).resolve().parent.parent / "assets" / "boostly-icon.png"))
        if not brand_pixmap.isNull():
            brand_icon.setPixmap(brand_pixmap.scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        brand_row.addWidget(brand_icon)
        brand = QLabel("BOOSTLY")
        brand.setObjectName("brand")
        brand.setMinimumWidth(126)
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        side.addLayout(brand_row)
        tagline = QLabel("SMART PC OPTIMIZER")
        tagline.setObjectName("muted")
        side.addWidget(tagline)
        side.addSpacing(28)

        self.stack = QStackedWidget()
        self.pages = [
            self.dashboard_page(),
            self.optimize_page(),
            self.monitor_page(),
            self.processes_page(),
            self.game_mode_page(),
            self.game_library_page(),
            self.about_page(),
            self.settings_page(),
        ]
        for page in self.pages:
            self.stack.addWidget(page)

        self.nav = []
        for i, text in enumerate(["⌂   Dashboard", "⚡   One-click Boost", "▥   Monitor", "▤   Processes", "🎮   Game Mode", "🎯   Game Library", "ⓘ   About", "⚙   Settings"]):
            button = QPushButton(text)
            button.setObjectName("nav")
            button.clicked.connect(lambda checked=False, index=i: self.go(index))
            side.addWidget(button)
            self.nav.append(button)

        side.addStretch()
        footer = QLabel("VERSION 0.13.0\nLocal • No account • No server")
        footer.setObjectName("muted")
        side.addWidget(footer)

        outer.addWidget(sidebar)
        outer.addWidget(self.stack, 1)
        self.go(0)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.refresh_interval_ms = 2000
        self.timer.start(self.refresh_interval_ms)
        self.process_timer = QTimer(self)
        self.process_timer.timeout.connect(self.refresh_processes)
        self.process_timer.start(6000)
        self.game_watch_timer = QTimer(self)
        self.game_watch_timer.timeout.connect(self.check_running_games)
        self.game_watch_timer.start(2500)
        saved_profile = self.profile_settings.value("profile", "balanced")
        if saved_profile not in ("gaming", "balanced", "monitoring"):
            saved_profile = "balanced"
        self.apply_profile(saved_profile, announce=False)
        self.refresh()

    def update_dashboard_game_stats(self):
        if not hasattr(self, "dashboard_game_count"):
            return
        games = getattr(self, "game_library", [])
        launches = sum(max(0, int(game.get("launches", 0))) for game in games)
        seconds = sum(max(0, int(game.get("total_seconds", 0))) for game in games)
        if getattr(self, "_active_game_key", None) and getattr(self, "_active_game_started_at", None) is not None:
            seconds += max(0, int(time.monotonic() - self._active_game_started_at))
        hours, remainder = divmod(seconds, 3600)
        minutes = remainder // 60
        playtime = f"{hours}h {minutes}m" if hours else f"{minutes}m"
        self.dashboard_game_count.setText(str(len(games)))
        self.dashboard_launch_count.setText(str(launches))
        self.dashboard_playtime.setText(playtime)
        self.dashboard_game_chart.set_games(games)

    def shell(self, title, subtitle):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 27, 30, 25)
        layout.setSpacing(16)
        heading = QLabel(title)
        heading.setObjectName("title")
        sub = QLabel(subtitle)
        sub.setObjectName("muted")
        layout.addWidget(heading)
        layout.addWidget(sub)
        return page, layout

    def dashboard_page(self):
        page, layout = self.shell("Dashboard", "Your PC at a glance. Live readings update automatically.")

        # Dashboard uses the same page shell, card surfaces, spacing and typography
        # as Processes and Monitor. A single scroll area keeps the layout stable.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea::viewport { background: transparent; border: none; }"
        )
        content = QWidget()
        content.setObjectName("dashboardContent")
        content.setStyleSheet("QWidget#dashboardContent { background: transparent; }")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 4, 4)
        content_layout.setSpacing(16)

        # System metrics panel: consistent with the summary cards on Processes.
        system_panel = QFrame()
        system_panel.setObjectName("card")
        system_layout = QVBoxLayout(system_panel)
        system_layout.setContentsMargins(16, 14, 16, 16)
        system_layout.setSpacing(12)
        system_heading = QLabel("SYSTEM OVERVIEW")
        system_heading.setStyleSheet("font-weight: 800; color: #c4b5fd; letter-spacing: 1px;")
        system_layout.addWidget(system_heading)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.cpu_card, self.cpu_value, self.cpu_note = card("CPU load")
        self.ram_card, self.ram_value, self.ram_note = card("Memory")
        self.disk_card, self.disk_value, self.disk_note = card("System drive")
        self.os_card, self.os_value, self.os_note = card("Windows", platform.system())
        self.os_value.setStyleSheet("font-size: 15pt; font-weight: 800;")
        for widget, position in [
            (self.cpu_card, (0, 0)), (self.ram_card, (0, 1)),
            (self.disk_card, (1, 0)), (self.os_card, (1, 1)),
        ]:
            grid.addWidget(widget, *position)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        system_layout.addLayout(grid)
        content_layout.addWidget(system_panel)

        # Primary action follows the same card treatment as other pages.
        callout = QFrame()
        callout.setObjectName("card")
        col = QVBoxLayout(callout)
        col.setContentsMargins(18, 16, 18, 16)
        col.setSpacing(9)
        label = QLabel("READY TO IMPROVE YOUR PC?")
        label.setStyleSheet("font-weight: 800; color: #c4b5fd; letter-spacing: 1px;")
        message = QLabel("Run One-click Boost to check your user temporary folder and safely remove old temporary files.")
        message.setObjectName("muted")
        message.setWordWrap(True)
        action = QPushButton("Open One-click Boost  →")
        action.setObjectName("primary")
        action.clicked.connect(lambda: self.go(1))
        col.addWidget(label)
        col.addWidget(message)
        col.addWidget(action, alignment=Qt.AlignLeft)
        content_layout.addWidget(callout)

        # Gaming statistics are presented in a matching panel, not a separate page style.
        game_panel = QFrame()
        game_panel.setObjectName("card")
        game_box = QVBoxLayout(game_panel)
        game_box.setContentsMargins(18, 16, 18, 16)
        game_box.setSpacing(12)
        game_heading = QLabel("GAMING OVERVIEW")
        game_heading.setStyleSheet("font-weight: 800; color: #c4b5fd; letter-spacing: 1px;")
        game_box.addWidget(game_heading)
        game_metrics = QGridLayout()
        game_metrics.setHorizontalSpacing(20)
        game_metrics.setVerticalSpacing(8)
        self.dashboard_game_count = QLabel("0")
        self.dashboard_game_count.setObjectName("metric")
        self.dashboard_launch_count = QLabel("0")
        self.dashboard_launch_count.setObjectName("metric")
        self.dashboard_playtime = QLabel("0m")
        self.dashboard_playtime.setObjectName("metric")
        for index, (caption, value_label) in enumerate([
            ("LIBRARY GAMES", self.dashboard_game_count),
            ("TOTAL LAUNCHES", self.dashboard_launch_count),
            ("TRACKED PLAYTIME", self.dashboard_playtime),
        ]):
            metric_col = QVBoxLayout()
            caption_label = QLabel(caption)
            caption_label.setObjectName("muted")
            metric_col.addWidget(caption_label)
            metric_col.addWidget(value_label)
            game_metrics.addLayout(metric_col, 0, index)
            game_metrics.setColumnStretch(index, 1)
        game_box.addLayout(game_metrics)
        self.dashboard_game_chart = GameStatsChart()
        game_box.addWidget(self.dashboard_game_chart)
        game_action = QPushButton("Open Game Library  →")
        game_action.clicked.connect(lambda: self.go(5))
        game_box.addWidget(game_action, alignment=Qt.AlignLeft)
        content_layout.addWidget(game_panel)

        self.update_dashboard_game_stats()
        content_layout.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        return page

    def optimize_page(self):
        page, layout = self.shell("One-click Boost", "A conservative cleanup of old files in your Windows user temp folder.")
        info = QFrame()
        info.setObjectName("card")
        col = QVBoxLayout(info)
        col.setContentsMargins(18, 18, 18, 18)
        title = QLabel("What Boostly will do")
        title.setStyleSheet("font-size: 14pt; font-weight: 800;")
        body = QLabel(
            "• Scan your current Windows user temporary folder.\n"
            "• Find regular files older than 14 days.\n"
            "• Skip locked files and symbolic links.\n"
            "• Delete only eligible files after your confirmation.\n\n"
            "Boostly will NOT kill apps, change the Registry, disable services, "
            "modify Windows security, or delete files from Downloads/Desktop."
        )
        body.setWordWrap(True)
        body.setObjectName("muted")
        col.addWidget(title)
        col.addWidget(body)
        layout.addWidget(info)

        self.scan_summary = QLabel("No scan performed yet.")
        self.scan_summary.setObjectName("muted")
        self.scan_summary.setWordWrap(True)
        layout.addWidget(self.scan_summary)

        buttons = QHBoxLayout()
        scan = QPushButton("1. Analyze")
        scan.setObjectName("primary")
        scan.clicked.connect(self.run_scan)
        self.boost_button = QPushButton("2. Apply safe cleanup")
        self.boost_button.setObjectName("primary")
        self.boost_button.setEnabled(False)
        self.boost_button.clicked.connect(self.apply_boost)
        buttons.addWidget(scan)
        buttons.addWidget(self.boost_button)
        layout.addLayout(buttons)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(130)
        self.log.setPlaceholderText("Scan and optimization results will appear here.")
        layout.addWidget(self.log)
        layout.addStretch()
        self.last_scan = None
        return page

    def monitor_page(self):
        page, layout = self.shell("Performance Monitor", "Live CPU and RAM history. Samples are kept only while Boostly is open.")
        self.monitor_cpu_card, self.monitor_cpu_value, self.monitor_cpu_note = card("CPU")
        self.monitor_ram_card, self.monitor_ram_value, self.monitor_ram_note = card("RAM")
        self.monitor_disk_card, self.monitor_disk_value, self.monitor_disk_note = card("System drive")
        metrics = QHBoxLayout()
        metrics.addWidget(self.monitor_cpu_card)
        metrics.addWidget(self.monitor_ram_card)
        metrics.addWidget(self.monitor_disk_card)
        layout.addLayout(metrics)
        charts = QGridLayout()
        self.cpu_chart = HistoryChart("CPU UTILIZATION", "#a78bfa")
        self.ram_chart = HistoryChart("MEMORY UTILIZATION", "#38bdf8")
        charts.addWidget(self.cpu_chart, 0, 0)
        charts.addWidget(self.ram_chart, 0, 1)
        layout.addLayout(charts)
        note = QLabel("Charts show the latest 60 samples. GPU load and temperatures are not shown because reliable sensor access varies by hardware.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        gpu_panel = QFrame()
        gpu_panel.setObjectName("card")
        gpu_layout = QVBoxLayout(gpu_panel)
        gpu_layout.setContentsMargins(18, 14, 18, 14)
        gpu_layout.setSpacing(8)
        gpu_title = QLabel("GPU TELEMETRY")
        gpu_title.setStyleSheet("font-weight: 800; color: #c4b5fd;")
        gpu_layout.addWidget(gpu_title)
        self.monitor_gpu_name = QLabel("Checking optional GPU sensor support…")
        self.monitor_gpu_name.setWordWrap(True)
        self.monitor_gpu_name.setObjectName("muted")
        gpu_layout.addWidget(self.monitor_gpu_name)
        gpu_metrics = QHBoxLayout()
        self.monitor_gpu_load = QLabel("Load: —")
        self.monitor_gpu_temp = QLabel("Temperature: —")
        self.monitor_gpu_memory = QLabel("VRAM: —")
        for label in (self.monitor_gpu_load, self.monitor_gpu_temp, self.monitor_gpu_memory):
            label.setObjectName("muted")
            label.setWordWrap(True)
            gpu_metrics.addWidget(label, 1)
        gpu_layout.addLayout(gpu_metrics)
        layout.addWidget(gpu_panel)

        details = QFrame()
        details.setObjectName("card")
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(18, 16, 18, 16)
        details_layout.setSpacing(10)
        details_title = QLabel("HARDWARE & SYSTEM DETAILS")
        details_title.setStyleSheet("font-weight: 800; color: #c4b5fd;")
        details_layout.addWidget(details_title)
        details_grid = QGridLayout()
        details_grid.setHorizontalSpacing(24)
        details_grid.setVerticalSpacing(10)
        self.monitor_cpu_model = QLabel("Detecting…")
        self.monitor_cpu_model.setWordWrap(True)
        self.monitor_cpu_cores = QLabel("—")
        self.monitor_architecture = QLabel("—")
        self.monitor_uptime = QLabel("—")
        for label in (self.monitor_cpu_model, self.monitor_cpu_cores,
                      self.monitor_architecture, self.monitor_uptime):
            label.setObjectName("muted")
        details_grid.addWidget(QLabel("Processor"), 0, 0)
        details_grid.addWidget(self.monitor_cpu_model, 0, 1)
        details_grid.addWidget(QLabel("Cores / threads"), 1, 0)
        details_grid.addWidget(self.monitor_cpu_cores, 1, 1)
        details_grid.addWidget(QLabel("Architecture"), 2, 0)
        details_grid.addWidget(self.monitor_architecture, 2, 1)
        details_grid.addWidget(QLabel("System uptime"), 3, 0)
        details_grid.addWidget(self.monitor_uptime, 3, 1)
        details_layout.addLayout(details_grid)
        layout.addWidget(details)
        layout.addStretch()
        return page

    def game_mode_page(self):
        page, layout = self.shell(
            "Game Mode",
            "Choose how much monitoring Boostly performs while you use your PC."
        )
        info = QFrame()
        info.setObjectName("card")
        col = QVBoxLayout(info)
        col.setContentsMargins(18, 18, 18, 18)
        heading = QLabel("Lightweight profiles")
        heading.setStyleSheet("font-size: 14pt; font-weight: 800;")
        description = QLabel(
            "Gaming Mode reduces Boostly's own background activity. It does not change game settings, "
            "Windows services, power plans, drivers, security, or other running applications. "
            "It cannot guarantee higher FPS."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        col.addWidget(heading)
        col.addWidget(description)
        layout.addWidget(info)

        self.profile_status = QLabel("Current profile: Balanced")
        self.profile_status.setObjectName("muted")
        layout.addWidget(self.profile_status)

        profiles = QGridLayout()
        profiles.setSpacing(12)
        profile_data = [
            ("gaming", "🎮  Gaming", "5-second system refresh; automatic process polling paused."),
            ("balanced", "⚖  Balanced", "2-second system refresh; process list refreshes every 6 seconds when open."),
            ("monitoring", "📊  Monitoring", "1-second system refresh; process list refreshes every 6 seconds when open."),
        ]
        for index, (key, title, detail) in enumerate(profile_data):
            panel = QFrame()
            panel.setObjectName("card")
            box = QVBoxLayout(panel)
            box.setContentsMargins(16, 15, 16, 15)
            name = QLabel(title)
            name.setStyleSheet("font-size: 13pt; font-weight: 800;")
            note = QLabel(detail)
            note.setObjectName("muted")
            note.setWordWrap(True)
            button = QPushButton("Activate profile")
            button.setObjectName("primary")
            button.clicked.connect(lambda checked=False, profile=key: self.apply_profile(profile))
            box.addWidget(name)
            box.addWidget(note)
            box.addWidget(button, alignment=Qt.AlignLeft)
            profiles.addWidget(panel, index // 2, index % 2)
        layout.addLayout(profiles)
        warning = QLabel(
            "Tip: Gaming Mode only reduces Boostly's monitoring frequency. For game-specific graphics "
            "and performance settings, use the game's own options and your GPU manufacturer's software."
        )
        warning.setObjectName("muted")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        layout.addStretch()
        return page

    def apply_profile(self, profile, announce=True):
        profiles = {
            "gaming": (5000, False, "Gaming"),
            "balanced": (2000, True, "Balanced"),
            "monitoring": (1000, True, "Monitoring"),
        }
        if profile not in profiles:
            profile = "balanced"
        interval, process_polling, label = profiles[profile]
        self.refresh_interval_ms = interval
        self.timer.setInterval(interval)
        if process_polling:
            self.process_timer.start(6000)
        else:
            self.process_timer.stop()
        self.profile_settings.setValue("profile", profile)
        self.active_profile = profile
        if hasattr(self, "profile_status"):
            self.profile_status.setText(f"Current profile: {label}")
        if hasattr(self, "settings_status"):
            self.settings_status.setText(
                f"Active profile: {label}. Refresh interval: {interval // 1000} second(s)."
            )
        if announce:
            self.statusBar().showMessage(f"{label} profile activated", 3000)

    def _load_game_library(self):
        """Load user-defined game entries from local Qt settings."""
        raw = self.profile_settings.value("game_library", "[]")
        try:
            entries = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(entries, list):
                return []
            valid = []
            for entry in entries:
                if (isinstance(entry, dict) and isinstance(entry.get("name"), str)
                        and isinstance(entry.get("exe"), str)
                        and entry.get("profile") in ("gaming", "balanced", "monitoring")):
                    valid.append({
                        "name": entry["name"],
                        "exe": entry["exe"],
                        "profile": entry["profile"],
                        "launches": max(0, int(entry.get("launches", 0) or 0)),
                        "total_seconds": max(0, int(entry.get("total_seconds", 0) or 0)),
                        "last_launched": str(entry.get("last_launched", "")),
                    })
            return valid
        except (TypeError, ValueError):
            return []

    def _save_game_library(self):
        self.profile_settings.setValue("game_library", json.dumps(self.game_library, ensure_ascii=False))

    def game_library_page(self):
        page, layout = self.shell(
            "Game Library",
            "Your games, launch shortcuts and local playtime — all in one place."
        )

        # Library header and search controls
        header = QFrame()
        header.setObjectName("card")
        header_box = QVBoxLayout(header)
        header_box.setContentsMargins(18, 16, 18, 16)
        header_box.setSpacing(12)
        top = QHBoxLayout()
        intro = QVBoxLayout()
        heading = QLabel("YOUR COLLECTION")
        heading.setStyleSheet("font-size: 14pt; font-weight: 900; color: #f4f2ff;")
        description = QLabel("Select a game to view its stats or launch it directly.")
        description.setObjectName("muted")
        intro.addWidget(heading)
        intro.addWidget(description)
        top.addLayout(intro, 1)
        self.game_count_label = QLabel("0 GAMES")
        self.game_count_label.setObjectName("muted")
        self.game_count_label.setStyleSheet("color: #a78bfa; font-weight: 800; padding: 8px 12px; background: #211b3c; border-radius: 9px;")
        top.addWidget(self.game_count_label, 0, Qt.AlignRight | Qt.AlignVCenter)
        header_box.addLayout(top)
        self.game_search = QLineEdit()
        self.game_search.setPlaceholderText("Search your library...")
        self.game_search.textChanged.connect(self._filter_game_list)
        header_box.addWidget(self.game_search)
        layout.addWidget(header)

        # Game collection
        collection = QFrame()
        collection.setObjectName("card")
        collection_box = QVBoxLayout(collection)
        collection_box.setContentsMargins(14, 14, 14, 14)
        collection_box.setSpacing(8)
        collection_title = QLabel("INSTALLED SHORTCUTS")
        collection_title.setStyleSheet("font-size: 10pt; font-weight: 800; color: #aeb8cf; letter-spacing: 1px;")
        collection_box.addWidget(collection_title)
        self.game_list = QListWidget()
        self.game_list.setMinimumHeight(260)
        self.game_list.setViewMode(QListWidget.IconMode)
        self.game_list.setFlow(QListWidget.LeftToRight)
        self.game_list.setResizeMode(QListWidget.Adjust)
        self.game_list.setMovement(QListWidget.Static)
        self.game_list.setWrapping(True)
        self.game_list.setWordWrap(True)
        self.game_list.setIconSize(QSize(42, 42))
        self.game_list.setGridSize(QSize(205, 112))
        self.game_list.setSpacing(4)
        self.game_list.currentRowChanged.connect(self._show_selected_game_stats)
        collection_box.addWidget(self.game_list)
        self.game_empty_label = QLabel("Your library is empty. Add a game executable to get started.")
        self.game_empty_label.setObjectName("muted")
        self.game_empty_label.setAlignment(Qt.AlignCenter)
        self.game_empty_label.setMinimumHeight(54)
        collection_box.addWidget(self.game_empty_label)
        layout.addWidget(collection)

        # Selected game details and actions
        details = QFrame()
        details.setObjectName("card")
        details_box = QVBoxLayout(details)
        details_box.setContentsMargins(18, 15, 18, 15)
        details_box.setSpacing(10)
        details_heading = QLabel("GAME DETAILS")
        details_heading.setStyleSheet("font-size: 10pt; font-weight: 800; color: #aeb8cf; letter-spacing: 1px;")
        details_box.addWidget(details_heading)
        self.game_status = QLabel("No library game detected")
        self.game_status.setStyleSheet("color: #a78bfa; font-weight: 700;")
        self.game_status.setWordWrap(True)
        details_box.addWidget(self.game_status)
        self.game_stats = QLabel("Select a game to see its launch statistics.")
        self.game_stats.setObjectName("muted")
        self.game_stats.setWordWrap(True)
        self.game_stats.setTextInteractionFlags(Qt.TextSelectableByMouse)
        details_box.addWidget(self.game_stats)
        buttons = QHBoxLayout()
        add = QPushButton("＋  Add game")
        add.setObjectName("primary")
        add.clicked.connect(self.add_game)
        play = QPushButton("▶  Play")
        play.setObjectName("primary")
        play.clicked.connect(self.launch_selected_game)
        activate = QPushButton("Activate profile")
        activate.clicked.connect(self.activate_game_profile)
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_game)
        buttons.addWidget(add)
        buttons.addStretch(1)
        buttons.addWidget(play)
        buttons.addWidget(activate)
        buttons.addWidget(remove)
        details_box.addLayout(buttons)
        layout.addWidget(details)
        note = QLabel("Boostly stores this library locally. Game profiles only change Boostly's own monitoring frequency; they do not modify game files or settings.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._refresh_game_list()
        layout.addStretch()
        return page

    def _refresh_game_list(self):
        if not hasattr(self, "game_list"):
            return
        selected_exe = None
        current = self.game_list.currentRow()
        if 0 <= current < self.game_list.count():
            selected_exe = self.game_list.item(current).data(Qt.UserRole)
        self.game_list.clear()
        for game in self.game_library:
            profile = game["profile"].capitalize()
            total_seconds = int(game.get("total_seconds", 0))
            hours, remainder = divmod(total_seconds, 3600)
            minutes = remainder // 60
            playtime = f"{hours}h {minutes}m" if hours else f"{minutes}m"
            item = QListWidgetItem(
                self._icon_provider.icon(QFileInfo(game["exe"])),
                f'{game["name"]}\n{profile}  •  {playtime}'
            )
            item.setData(Qt.UserRole, game["exe"])
            item.setToolTip(f'{game["exe"]}\nLaunches: {game.get("launches", 0)}')
            self.game_list.addItem(item)
        if hasattr(self, "game_count_label"):
            count = len(self.game_library)
            self.game_count_label.setText(f"{count} GAME" if count == 1 else f"{count} GAMES")
        if hasattr(self, "game_empty_label"):
            self.game_empty_label.setVisible(not self.game_library)
        self._filter_game_list(self.game_search.text() if hasattr(self, "game_search") else "")
        if selected_exe:
            for row in range(self.game_list.count()):
                if self.game_list.item(row).data(Qt.UserRole) == selected_exe:
                    self.game_list.setCurrentRow(row)
                    break
        if self.game_library and self.game_list.currentRow() < 0:
            self.game_list.setCurrentRow(0)
        elif not self.game_library and hasattr(self, "game_stats"):
            self.game_stats.setText("Add a game to start tracking its sessions.")

    def _filter_game_list(self, query):
        if not hasattr(self, "game_list"):
            return
        query = query.strip().casefold()
        visible = 0
        for row in range(self.game_list.count()):
            item = self.game_list.item(row)
            game = self.game_library[row] if row < len(self.game_library) else {}
            matches = not query or query in str(game.get("name", "")).casefold() or query in str(game.get("profile", "")).casefold()
            item.setHidden(not matches)
            visible += int(matches)
        if hasattr(self, "game_empty_label"):
            if not self.game_library:
                self.game_empty_label.setText("Your library is empty. Add a game executable to get started.")
                self.game_empty_label.setVisible(True)
            elif visible == 0:
                self.game_empty_label.setText("No games match your search.")
                self.game_empty_label.setVisible(True)
            else:
                self.game_empty_label.setVisible(False)

    def _show_selected_game_stats(self, index):
        if not hasattr(self, "game_stats") or index < 0 or index >= len(self.game_library):
            return
        game = self.game_library[index]
        seconds = int(game.get("total_seconds", 0))
        hours, remainder = divmod(seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours:
            playtime = f"{hours}h {minutes}m"
        elif minutes:
            playtime = f"{minutes}m {secs}s"
        else:
            playtime = f"{secs}s"
        last = game.get("last_launched") or "Never"
        if last != "Never":
            try:
                last = datetime.fromisoformat(last).astimezone().strftime("%d %b %Y, %H:%M")
            except (ValueError, TypeError):
                pass
        self.game_stats.setText(
            f'Launches: {game.get("launches", 0)}    •    Total playtime: {playtime}\n'
            f'Last launched: {last}\nExecutable: {game["exe"]}'
        )

    def add_game(self):
        name, accepted = QInputDialog.getText(self, "Add game", "Game name:")
        if not accepted or not name.strip():
            return
        exe, _ = QFileDialog.getOpenFileName(
            self, "Select game executable", "", "Applications (*.exe);;All files (*)"
        )
        if not exe:
            return
        choices = ["Gaming", "Balanced", "Monitoring"]
        profile, accepted = QInputDialog.getItem(
            self, "Choose profile", "Boostly monitoring profile:", choices, 0, False
        )
        if not accepted:
            return
        self.game_library.append({
            "name": name.strip(),
            "exe": str(Path(exe)),
            "profile": profile.casefold(),
        })
        self._save_game_library()
        self._refresh_game_list()
        self.update_dashboard_game_stats()
        self.statusBar().showMessage(f'Added {name.strip()} to Game Library', 3000)

    def _selected_game(self):
        index = self.game_list.currentRow()
        if index < 0 or index >= len(self.game_library):
            QMessageBox.information(self, "Game Library", "Select a game first.")
            return None
        return self.game_library[index]

    @staticmethod
    def _game_key(exe_path):
        return str(Path(exe_path).resolve()).casefold()

    @staticmethod
    def _find_running_game(entries):
        """Return the first library index whose executable is currently running."""
        targets = {}
        for index, entry in enumerate(entries):
            exe = str(entry.get("exe", ""))
            targets.setdefault(Path(exe).name.casefold(), []).append((index, exe.casefold()))
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                info = proc.info
                process_name = (info.get("name") or "").casefold()
                candidates = targets.get(process_name, [])
                if not candidates:
                    continue
                process_exe = (info.get("exe") or "").casefold()
                for index, target_exe in candidates:
                    if process_exe and process_exe == target_exe:
                        return index
                    # If Windows denies access to the process path, fall back to its exact exe name.
                    if not process_exe:
                        return index
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
                continue
        return None

    def launch_selected_game(self):
        game = self._selected_game()
        if game is None:
            return
        exe = Path(game["exe"])
        if not exe.is_file() or exe.suffix.casefold() != ".exe":
            QMessageBox.warning(
                self, "Game executable not found",
                "The saved .exe file cannot be found. Use Add game again to select its current location."
            )
            return
        key = self._game_key(exe)
        try:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), shell=False)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could not launch game", str(exc))
            return

        game["launches"] = int(game.get("launches", 0)) + 1
        game["last_launched"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self._save_game_library()
        self._refresh_game_list()
        self.update_dashboard_game_stats()
        self.game_list.setCurrentRow(self.game_library.index(game))

        if self._active_game_key is None:
            self._game_session_previous_profile = self.active_profile
        self._active_game_key = key
        self._pending_game_key = key
        self._pending_game_until = time.monotonic() + 15.0
        self.apply_profile(game["profile"], announce=False)
        self.game_status.setText(f'Launching {game["name"]} • {game["profile"].capitalize()} profile')
        self.statusBar().showMessage(f'Launching {game["name"]}', 4000)

    def check_running_games(self):
        if not self.game_library:
            if self._active_game_key is not None:
                self._restore_profile_after_game()
            return
        entries = [dict(game) for game in self.game_library]
        self._start_task("game_watch", lambda: self._find_running_game(entries))

    def _apply_game_detection(self, index):
        if index is None:
            if self._active_game_key is not None and time.monotonic() >= self._pending_game_until:
                self._restore_profile_after_game()
            elif self._active_game_key is None and hasattr(self, "game_status"):
                self.game_status.setText("No library game detected")
            return

        if index < 0 or index >= len(self.game_library):
            return
        game = self.game_library[index]
        key = self._game_key(game["exe"])
        if self._active_game_key != key:
            if self._active_game_key is None:
                self._game_session_previous_profile = self.active_profile
            # If the game was started outside Boostly, count that launch too.
            if self._pending_game_key != key:
                game["launches"] = int(game.get("launches", 0)) + 1
                game["last_launched"] = datetime.now().astimezone().isoformat(timespec="seconds")
                self._save_game_library()
                self._refresh_game_list()
                self.update_dashboard_game_stats()
                self.game_list.setCurrentRow(index)
            self._active_game_key = key
            self.apply_profile(game["profile"], announce=False)
        if self._active_game_started_at is None:
            self._active_game_started_at = time.monotonic()
        self._pending_game_key = None
        self._pending_game_until = 0.0
        if hasattr(self, "game_status"):
            self.game_status.setText(f'Running: {game["name"]} • {game["profile"].capitalize()} profile active')

    def _restore_profile_after_game(self):
        previous = self._game_session_previous_profile or "balanced"
        active_key = self._active_game_key
        if active_key and self._active_game_started_at is not None:
            elapsed = max(0, int(time.monotonic() - self._active_game_started_at))
            for game in self.game_library:
                if self._game_key(game["exe"]) == active_key:
                    game["total_seconds"] = int(game.get("total_seconds", 0)) + elapsed
                    break
            self._save_game_library()
            self._refresh_game_list()
            self._show_selected_game_stats(self.game_list.currentRow())
        self._active_game_key = None
        self._active_game_started_at = None
        self._pending_game_key = None
        self._pending_game_until = 0.0
        self._game_session_previous_profile = None
        self.apply_profile(previous, announce=False)
        self.update_dashboard_game_stats()
        if hasattr(self, "game_status"):
            self.game_status.setText(f'Game closed • Restored {previous.capitalize()} profile')
        self.statusBar().showMessage(f'Game closed • restored {previous.capitalize()} profile', 4000)

    def activate_game_profile(self):
        index = self.game_list.currentRow()
        if index < 0 or index >= len(self.game_library):
            QMessageBox.information(self, "Game Library", "Select a game first.")
            return
        game = self.game_library[index]
        self.apply_profile(game["profile"])
        self.statusBar().showMessage(
            f'{game["name"]}: {game["profile"].capitalize()} profile activated', 4000
        )

    def remove_game(self):
        index = self.game_list.currentRow()
        if index < 0 or index >= len(self.game_library):
            QMessageBox.information(self, "Game Library", "Select a game to remove.")
            return
        removed_game = self.game_library[index]
        name = removed_game["name"]
        if self._active_game_key == self._game_key(removed_game["exe"]):
            self._restore_profile_after_game()
        del self.game_library[index]
        self._save_game_library()
        self._refresh_game_list()
        self.update_dashboard_game_stats()
        self.statusBar().showMessage(f'Removed {name} from Game Library', 3000)

    def settings_page(self):
        page, layout = self.shell("Settings", "Adjust how often Boostly refreshes system information.")
        panel = QFrame()
        panel.setObjectName("card")
        col = QVBoxLayout(panel)
        col.setContentsMargins(18, 18, 18, 18)
        heading = QLabel("Monitoring refresh rate")
        heading.setStyleSheet("font-size: 14pt; font-weight: 800;")
        description = QLabel("A shorter interval updates the dashboard more often and may use slightly more CPU.")
        description.setObjectName("muted")
        description.setWordWrap(True)
        self.interval_combo = QComboBox()
        self.interval_combo.addItem("1 second", 1000)
        self.interval_combo.addItem("2 seconds (recommended)", 2000)
        self.interval_combo.addItem("3 seconds", 3000)
        self.interval_combo.addItem("5 seconds", 5000)
        self.interval_combo.setCurrentIndex(1)
        apply = QPushButton("Apply settings")
        apply.setObjectName("primary")
        apply.clicked.connect(self.apply_settings)
        self.settings_status = QLabel("Current interval: 2 seconds")
        self.settings_status.setObjectName("muted")
        col.addWidget(heading)
        col.addWidget(description)
        col.addWidget(self.interval_combo)
        col.addWidget(apply, alignment=Qt.AlignLeft)
        col.addWidget(self.settings_status)
        layout.addWidget(panel)
        layout.addStretch()
        return page

    def apply_settings(self):
        interval = int(self.interval_combo.currentData())
        self.refresh_interval_ms = interval
        self.timer.setInterval(interval)
        self.process_timer.start(6000)
        self.active_profile = "custom"
        self.profile_settings.setValue("profile", "balanced")
        self.settings_status.setText(f"Custom refresh interval applied: {interval // 1000} second(s). Process polling is enabled when the Processes page is open.")
        if hasattr(self, "profile_status"):
            self.profile_status.setText("Current profile: Custom settings")

    def processes_page(self):
        page, layout = self.shell(
            "Processes",
            "A clear overview of running apps and their current resource usage. Read-only monitoring."
        )

        # Summary row uses the same metric-card system as the Dashboard.
        summary = QGridLayout()
        summary.setSpacing(13)
        self.process_count_card, self.process_count_value, self.process_count_note = card(
            "Visible processes", "—", "Processes in the current list"
        )
        self.process_cpu_card, self.process_cpu_value, self.process_cpu_note = card(
            "Combined CPU", "—", "Sum of reported process usage"
        )
        self.process_memory_card, self.process_memory_value, self.process_memory_note = card(
            "Process memory", "—", "Memory used by listed processes"
        )
        for widget, pos in [
            (self.process_count_card, (0, 0)),
            (self.process_cpu_card, (0, 1)),
            (self.process_memory_card, (0, 2)),
        ]:
            summary.addWidget(widget, *pos)
        for column in range(3):
            summary.setColumnStretch(column, 1)
        layout.addLayout(summary)

        toolbar = QFrame()
        toolbar.setObjectName("card")
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(14, 12, 14, 12)
        toolbar_layout.setSpacing(10)
        self.process_search = QLineEdit()
        self.process_search.setPlaceholderText("Search by application name or PID…")
        self.process_search.textChanged.connect(self.filter_processes)
        toolbar_layout.addWidget(self.process_search, 1)
        self.process_result_note = QLabel("Loading processes…")
        self.process_result_note.setObjectName("muted")
        self.process_result_note.setMinimumWidth(175)
        self.process_result_note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        toolbar_layout.addWidget(self.process_result_note)
        refresh_button = QPushButton("↻  Refresh")
        refresh_button.setObjectName("primary")
        refresh_button.clicked.connect(self.refresh_processes)
        toolbar_layout.addWidget(refresh_button)
        layout.addWidget(toolbar)

        table_panel = QFrame()
        table_panel.setObjectName("card")
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(12, 12, 12, 12)
        table_layout.setSpacing(8)
        table_heading = QLabel("RUNNING APPLICATIONS")
        table_heading.setStyleSheet("font-weight: 800; color: #c4b5fd; letter-spacing: 1px;")
        table_layout.addWidget(table_heading)
        self.process_table = QTableWidget(0, 5)
        self.process_table.setHorizontalHeaderLabels(["Application", "PID", "CPU", "Memory", "Status"])
        self.process_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.process_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.process_table.setSelectionMode(QTableWidget.SingleSelection)
        self.process_table.setAlternatingRowColors(True)
        self.process_table.setShowGrid(False)
        self.process_table.verticalHeader().setVisible(False)
        self.process_table.verticalHeader().setDefaultSectionSize(42)
        self.process_table.horizontalHeader().setMinimumSectionSize(70)
        header = self.process_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.process_table.setMinimumHeight(220)
        table_layout.addWidget(self.process_table)
        layout.addWidget(table_panel, 1)

        note = QLabel(
            "Monitoring only: Boostly does not terminate processes. Some Windows processes are essential; "
            "use Windows Task Manager if you need to manage an application."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.process_cache = []
        self.refresh_processes()
        return page

    def _start_task(self, task_name, function):
        if task_name in self._tasks_running:
            return
        self._tasks_running.add(task_name)
        worker = TaskWorker(task_name, function)
        worker.signals.finished.connect(self._task_finished)
        self._workers.append(worker)
        self.thread_pool.start(worker)

    def _task_finished(self, task_name, result, error):
        self._tasks_running.discard(task_name)
        self._workers = [w for w in self._workers if w.task_name != task_name]
        if error:
            if task_name == "processes":
                self.statusBar().showMessage(f"Could not refresh process list: {error}", 5000)
            elif task_name == "scan":
                self.last_scan = None
                self.scan_summary.setText(f"Analysis failed: {error}")
                self.log.append(f"ERROR: {error}")
            elif task_name == "cleanup":
                QMessageBox.warning(self, "Cleanup error", error)
            elif task_name == "system":
                self.cpu_note.setText(f"Could not read system stats: {error}")
            elif task_name == "game_watch" and hasattr(self, "game_status"):
                self.game_status.setText(f"Game detection unavailable: {error}")
            return

        if task_name == "game_watch":
            self._apply_game_detection(result)
        elif task_name == "processes":
            self.process_cache = result
            self.filter_processes()
        elif task_name == "system":
            self._apply_system_snapshot(result)
        elif task_name == "gpu":
            self._apply_gpu_snapshot(result)
        elif task_name == "scan":
            self.last_scan = result
            size_mb = result["bytes"] / (1024 * 1024)
            self.scan_summary.setText(
                f'Found {result["files"]} eligible files ({size_mb:.1f} MB), '
                f'older than {result["age_days"]} days.\n'
                f'Location: {result["temp_dir"]}\n'
                f'Inaccessible or skipped entries: {result["skipped"]}.'
            )
            self.boost_button.setEnabled(result["files"] > 0)
            self.log.append(f'Analysis complete: {result["files"]} files, {size_mb:.1f} MB eligible.')
        elif task_name == "cleanup":
            freed = result["removed_bytes"] / (1024 * 1024)
            self.log.append(
                f'Cleanup finished: removed {result["removed_files"]} files, '
                f'freed approximately {freed:.1f} MB; skipped {result["skipped"]}.'
            )
            self.scan_summary.setText(
                f'Cleanup complete. Removed {result["removed_files"]} files '
                f'({freed:.1f} MB). Skipped: {result["skipped"]}.'
            )
            self.last_scan = None
            self.boost_button.setEnabled(False)
            self.refresh()

    def refresh_processes(self):
        if not hasattr(self, "process_table") or self.stack.currentIndex() != 3:
            return
        self.process_result_note.setText("Updating process list…")
        self._start_task("processes", get_process_snapshot)

    def filter_processes(self):
        if not hasattr(self, "process_table"):
            return
        query = self.process_search.text().strip().casefold()
        rows = [row for row in self.process_cache
                if query in row["name"].casefold() or query in str(row["pid"])]
        self.process_table.setUpdatesEnabled(False)
        self.process_table.setRowCount(len(rows))
        for row_index, process in enumerate(rows):
            values = [process["name"], str(process["pid"]),
                      f'{process["cpu"]:.1f}%', mb(process["memory"]), process["status"]]
            for column, value in enumerate(values):
                self.process_table.setItem(row_index, column, QTableWidgetItem(value))
        self.process_table.setUpdatesEnabled(True)
        total_cpu = sum(float(item.get("cpu", 0.0)) for item in rows)
        total_memory = sum(int(item.get("memory", 0)) for item in rows)
        self.process_count_value.setText(str(len(rows)))
        self.process_cpu_value.setText(f"{total_cpu:.1f}%")
        self.process_memory_value.setText(mb(total_memory))
        if hasattr(self, "process_result_note"):
            self.process_result_note.setText(
                f"Showing {len(rows)} of {len(self.process_cache)} processes"
                + (f" • Filter: {query}" if query else "")
            )

    def about_page(self):
        page, layout = self.shell("About Boostly", "A local-first utility for Windows gaming PCs.")
        box = QFrame()
        box.setObjectName("card")
        col = QVBoxLayout(box)
        col.setContentsMargins(18, 18, 18, 18)
        for text in [
            "Boostly 0.13.0",
            "Built with Python, PySide6 and psutil.",
            "No login, telemetry, paid API or server required.",
            "Includes safe user-temp cleanup, live CPU/RAM history charts, monitoring profiles, a local Game Library with game launching, automatic profile switching, game icons, local session statistics and a Dashboard gaming overview, configurable refresh rate and read-only process inspection.",
            "No FPS improvement is guaranteed. Results depend on the PC and workload."
        ]:
            label = QLabel(text)
            label.setObjectName("muted")
            label.setWordWrap(True)
            col.addWidget(label)
        layout.addWidget(box)
        layout.addStretch()
        return page

    def go(self, index):
        self.stack.setCurrentIndex(index)
        if index == 3:
            self.refresh_processes()
        if index == 5:
            self._refresh_game_list()
        for i, button in enumerate(self.nav):
            button.setStyleSheet(
                "background:#292344;color:#c4b5fd;border-left:3px solid #9b7cff;"
                if i == index else ""
            )

    def refresh(self):
        self._start_task("system", get_system_snapshot)
        if self.stack.currentIndex() == 2:
            self._start_task("gpu", get_gpu_snapshot)
        self.update_dashboard_game_stats()

    def _apply_gpu_snapshot(self, data):
        if not hasattr(self, "monitor_gpu_name"):
            return
        if not data or not data.get("available"):
            reason = (data or {}).get("reason", "GPU sensor data is unavailable.")
            self.monitor_gpu_name.setText(reason)
            self.monitor_gpu_load.setText("Load: —")
            self.monitor_gpu_temp.setText("Temperature: —")
            self.monitor_gpu_memory.setText("VRAM: —")
            return
        self.monitor_gpu_name.setText(data.get("name", "NVIDIA GPU"))
        load = data.get("utilization")
        temp = data.get("temperature")
        used, total = data.get("memory_used"), data.get("memory_total")
        self.monitor_gpu_load.setText(f"Load: {load}%" if load is not None else "Load: unavailable")
        self.monitor_gpu_temp.setText(f"Temperature: {temp}°C" if temp is not None else "Temperature: unavailable")
        if used is not None and total:
            self.monitor_gpu_memory.setText(f"VRAM: {gb(used)} / {gb(total)}")
        else:
            self.monitor_gpu_memory.setText("VRAM: unavailable")

    def _apply_system_snapshot(self, data):
        cpu = data["cpu_percent"]
        ram = data["ram_percent"]
        self.cpu_value.setText(f"{cpu:.0f}%")
        self.cpu_note.setText("Current processor utilization")
        self.ram_value.setText(f"{ram:.0f}%")
        self.ram_note.setText(f'{gb(data["ram_used"])} used / {gb(data["ram_total"])}')
        self.disk_value.setText(gb(data["disk_free"]))
        self.disk_note.setText(f'free on system drive / {gb(data["disk_total"])} total')
        self.os_value.setText(data["os"])
        self.os_note.setText(data["cpu"] or "Processor information")
        self.monitor_cpu_value.setText(f"{cpu:.0f}%")
        self.cpu_chart.add_value(cpu)
        self.ram_chart.add_value(ram)
        self.monitor_cpu_note.setText("Current processor utilization")
        self.monitor_ram_value.setText(f"{ram:.0f}%")
        self.monitor_ram_note.setText(f'{gb(data["ram_used"])} / {gb(data["ram_total"])}')
        used_pct = (data["disk_used"] / data["disk_total"] * 100) if data["disk_total"] else 0
        self.monitor_disk_value.setText(f"{used_pct:.0f}% used")
        self.monitor_disk_note.setText(f'{gb(data["disk_free"])} free')
        self.monitor_cpu_model.setText(data.get("cpu") or "Unknown processor")
        self.monitor_cpu_cores.setText(
            f'{data.get("cpu_cores", 0)} cores / {data.get("cpu_threads", 0)} threads'
        )
        self.monitor_architecture.setText(data.get("architecture", "Unknown"))
        uptime = max(0, int(data.get("uptime_seconds", 0)))
        days, remainder = divmod(uptime, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes = remainder // 60
        self.monitor_uptime.setText(f"{days}d {hours}h {minutes}m")

    def run_scan(self):
        self.scan_summary.setText("Analyzing user temporary files in background…")
        self.boost_button.setEnabled(False)
        self._start_task("scan", analyze_temp_files)

    def apply_boost(self):
        if not self.last_scan or self.last_scan["files"] <= 0:
            return
        size_mb = self.last_scan["bytes"] / (1024 * 1024)
        answer = QMessageBox.question(
            self,
            "Confirm safe cleanup",
            f"Delete files older than {self.last_scan['age_days']} days from this user temp folder?\n\n"
            f"Estimated: {self.last_scan['files']} files / {size_mb:.1f} MB\n\n"
            "Some applications may use temporary files. Close your apps first if possible. "
            "Deleted files cannot be restored by Boostly.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.scan_summary.setText("Cleaning eligible temporary files in background…")
        self.boost_button.setEnabled(False)
        self._start_task("cleanup", clean_old_temp_files)
    def showEvent(self, event):
        super().showEvent(event)
        self._apply_windows_dark_frame()

    def _apply_windows_dark_frame(self):
        """Ask Windows to render the native title bar and borders in Boostly's dark theme."""
        if platform.system() != "Windows":
            return
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = wintypes.HWND(int(self.winId()))
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD]
            dwm.DwmSetWindowAttribute.restype = wintypes.HRESULT
            enabled = ctypes.c_int(1)
            # 20 is the current attribute; 19 is supported by older Windows 10 builds.
            result = dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
            if result != 0:
                dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(enabled), ctypes.sizeof(enabled))
            # Subtle violet border, near-black caption and light caption text (COLORREF values).
            for attribute, color in ((34, 0x00ED5780), (35, 0x00130C0A), (36, 0x00FAF0ED)):
                value = ctypes.c_uint(color)
                dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            # The app remains fully usable if a Windows build does not expose these attributes.
            pass

