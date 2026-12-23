# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Diamond's desktop panel. Only the GUI imports Qt."""
import os
from pathlib import Path
from queue import Empty, Queue
import signal
import sys
from threading import Thread

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from flash_gui import BOARDS, J13, J36, PIXI, VIZIO, board_args, run_cli

ICON = Path(__file__).with_name("flash-icon.svg")
STYLE = """
QWidget {background:#0e151e; color:#e7f0f7; font-size:15px;}
QFrame#card {background:#17212e; border:1px solid #304051; border-radius:12px;}
QLabel, QCheckBox, QWidget#panel {background:transparent;}
QLabel#brand {font-size:27px; font-weight:700;}
QLabel#title {font-size:18px; font-weight:650;}
QLabel#muted {color:#a1b4c7; font-size:14px;}
QLabel#eyebrow {font: bold 12px monospace; color:#87c1ff; letter-spacing:1px;}
QLabel#warning {color:#ffa17e; font-size:14px;}
QLabel#state {font: bold 12px monospace; letter-spacing:1px; color:#a1b4c7;}
QFrame#line {background:#304051; max-height:1px; min-height:1px;}
QPushButton {background:#304051; font-weight:600; border:1px solid transparent; border-radius:7px;
             min-height:36px; padding:0 14px;}
QPushButton#mint {background:#61e7be; color:#0e151e;}
QPushButton#blue {background:#87c1ff; color:#0e151e;}
QPushButton#peach {background:#ffa17e; color:#0e151e;}
QPushButton:hover, QPushButton:focus {border:1px solid #e7f0f7;}
QPushButton:pressed {padding-top:2px;}
QPushButton:disabled,QPushButton#mint:disabled,QPushButton#blue:disabled,QPushButton#peach:disabled
 {background:#263343; color:#879aaf; border-color:#304051;}
QLineEdit,QComboBox,QPlainTextEdit {border:1px solid #304051; border-radius:7px; background:#0e151e;
                                   min-height:36px; padding:0 10px; selection-background-color:#23567e;}
QLineEdit:focus, QComboBox:hover, QComboBox:focus {border-color:#87c1ff;}
QComboBox::drop-down {width:25px; border:0;}
QComboBox QAbstractItemView {background:#17212e; color:#e7f0f7; padding:5px; selection-background-color:#23567e;}
QComboBox#board {background:#17212e; font-weight:600; padding-right:24px;}
QPlainTextEdit {font:13px monospace; padding:10px;}
QCheckBox {spacing:9px; min-height:25px;}
QCheckBox::indicator {width:15px; height:15px; border:1px solid #87a2bf; border-radius:4px; background:#0e151e;}
QCheckBox::indicator:checked {background:#61e7be; border:3px solid #24564e; width:11px; height:11px;}
QCheckBox:disabled, QLineEdit:disabled {color:#8599af;}
QProgressBar {background:#304051; border:0; max-height:4px; border-radius:2px;}
QProgressBar::chunk {background:#61e7be;}
"""


class Selector(QComboBox):
    """Keep the dropdown affordance visible with the dark palette on macOS."""
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#a1b4c7"), 2))
        x, y = self.width()-18, self.height()//2
        painter.drawPolyline([QPoint(x-5, y-2), QPoint(x, y+3), QPoint(x+5, y-2)])
        painter.end()


def label(text, style="muted", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(style)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, style=""):
    widget = QPushButton(text)
    widget.setObjectName(style)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(lambda: callback())
    return widget


def row(layout, *items):
    line = QHBoxLayout()
    line.setSpacing(10)
    for item in items:
        if item is None:
            line.addStretch()
        else:
            line.addWidget(item)
    layout.addLayout(line)
    return line


def card(parent, horizontal=False):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QHBoxLayout(frame) if horizontal else QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)
    parent.addWidget(frame, 1 if isinstance(parent, QHBoxLayout) else 0)
    return layout


def divider(layout):
    line = QFrame()
    line.setObjectName("line")
    layout.addWidget(line)


class FileLabel(QLabel):
    """Elide long filenames visually and retain the full path on hover."""
    def __init__(self):
        super().__init__()
        self.setObjectName("title")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_file(self, value, fallback):
        self.setToolTip(str(value or ""))
        self.title = Path(value).name if value else fallback
        self.refresh()

    def refresh(self):
        self.setText(self.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideMiddle, self.width()))

    def resizeEvent(self, event):
        self.refresh()
        super().resizeEvent(event)


class BoardPanel(QWidget):
    def __init__(self, window, board):
        super().__init__()
        self.setObjectName("panel")
        self.window, self.board = window, board
        self.package = self.image = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        connection = card(layout, True)
        connection.addWidget(label(BOARDS[board][1].split("  ·")[0], "title"))
        self.device = QLineEdit()
        self.device.setPlaceholderText("Device ID  ·  automatic")
        if board == J36 and sys.platform == "darwin":
            self.device.setPlaceholderText("Connect one J36")
            self.device.setEnabled(False)
        connection.addWidget(self.device, 1)
        connection.addWidget(button("Inspect recovery" if board == J13 else "List devices",
                                    lambda: self.start("list"), "blue"))
        if board == J13:
            connection.addWidget(button("Save backup…", lambda: self.start("backup")))
        else:
            connection.addWidget(button("Reboot only…", lambda: self.start("reboot")))

        columns = QHBoxLayout()
        columns.setSpacing(14)
        layout.addLayout(columns)
        source, actions = card(columns), card(columns)
        source.addWidget(label("SOURCE", "eyebrow"))
        self.folder, self.file = FileLabel(), FileLabel()
        self.choose_image = button("Choose image…", self.pick_image, "blue")
        row(source, self.folder, button("Package…", self.pick_package))
        divider(source)
        row(source, self.file, self.choose_image)
        source.addWidget(label("Use the local build or select a package directory. An image override applies to one component.", wrap=True))
        source.addStretch()
        source.addWidget(button("Use local build", self.reset))
        actions.addWidget(label("INSTALLATION", "eyebrow"))
        self.component = Selector()
        self.component.addItems(["diamond", "apps", "splash"] + (["diagnostic"] if board == PIXI else []))
        actions.addWidget(self.component)
        self.verify = QCheckBox("Verify after writing")
        self.verify.setChecked(True)
        actions.addWidget(self.verify)
        self.reboot = QCheckBox("Reboot after success")
        if board != J13:
            actions.addWidget(self.reboot)
        actions.addStretch()
        row(actions, button("Check offline", lambda: self.start("check"), "blue"),
            button("Flash…", lambda: self.start("write"), "mint"))
        self.component.currentIndexChanged.connect(self.update_part)
        self.reset()
        self.update_part()
        window.state("READY")

    def reset(self):
        self.package = self.image = ""
        self.refresh()

    def pick_image(self):
        selected, _ = QFileDialog.getOpenFileName(self, "Select firmware image")
        if selected:
            self.image = selected
            if self.board == J13:
                self.package = ""
            self.refresh()

    def pick_package(self):
        selected = QFileDialog.getExistingDirectory(self, "Select release directory")
        if selected:
            self.package = selected
            if self.board == J13:
                self.image = ""
            self.refresh()

    def refresh(self):
        self.folder.set_file(self.package, "Local build")
        self.file.set_file(self.image, "Package image")

    def update_part(self):
        self.image = ""
        self.refresh()
        part = self.component.currentText()
        self.choose_image.setEnabled(part != "diagnostic" and (self.board != J13 or part == "apps"))
        self.verify.setEnabled(part != "diagnostic")
        if part == "diagnostic":
            self.verify.setChecked(True)
        hint = BOARDS[self.board][1].split("  ·  ")[-1]
        if self.board == J36 and part == "apps":
            hint = "Expanded apps overwrite stock CACHE and USERDATA without backup."
        self.window.warning.setText(hint)

    def start(self, operation):
        backup = ""
        if operation == "backup":
            backup, _ = QFileDialog.getSaveFileName(self, "New recovery backup directory")
            if not backup:
                return
        if operation == "reboot" and not self.window.approve("Request a normal reboot on the selected board?"):
            return
        args = board_args(self.board, operation, component=self.component.currentText(), package=self.package,
                          image=self.image, device=self.device.text().strip(), verify=self.verify.isChecked(),
                          reboot=self.reboot.isChecked(), backup=backup)
        w = self.window
        w.append("\nflash " + " ".join(args) + "\n")
        w.run(lambda: run_cli(w.exe, args, w.report, w.confirm, lambda p: w.events.put(("wait", p))))


class Window(QWidget):
    def __init__(self, exe, initial):
        super().__init__()
        self.exe, self.events = exe, Queue()
        self.busy, self.process = False, None
        self.setWindowTitle("Diamond Flash")
        self.setMinimumWidth(850)
        self.resize(940, 650)
        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        outer.setContentsMargins(22, 20, 22, 18)
        self.content = QWidget()
        self.content.setMaximumWidth(1160)
        self.content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        outer.addWidget(self.content)
        self.stack = QVBoxLayout(self.content)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setSpacing(14)
        logo = label("")
        logo.setPixmap(QIcon(str(ICON)).pixmap(48, 48))
        self.badge = label("", "state")
        self.select = Selector()
        self.select.setObjectName("board")
        self.select.setMinimumWidth(262)
        for board in BOARDS if exe else (VIZIO,):
            self.select.addItem(BOARDS[board][0], board)
        self.select.setCurrentIndex(self.select.findData(initial))
        row(self.stack, logo, label("Diamond Flash", "brand"), None, self.badge, self.select)
        self.warning = label("", "warning", True)
        self.stack.addWidget(self.warning)
        divider(self.stack)
        self.status = label("", "muted", True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.cancel = button("Cancel wait", self.cancel_wait)
        self.cancel.hide()
        self.toggle = button("Show log", self.toggle_log)
        row(self.stack, self.status, self.cancel, self.toggle)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.stack.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2500)
        self.log.setMinimumHeight(110)
        self.log.setMaximumHeight(280)
        self.log.hide()
        self.stack.addWidget(self.log)
        self.panel = None
        self.change_board()
        self.select.currentIndexChanged.connect(self.change_board)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(60)

    def change_board(self, *, spi=False):
        board = self.select.currentData()
        if self.panel:
            self.stack.removeWidget(self.panel)
            self.panel.hide()
            self.panel.deleteLater()
        self.status.setText("Ready for an offline check.")
        self.append("\n" + BOARDS[board][0] + "\n")
        if board == VIZIO:
            from vga_gui import VizioPanel
            self.panel = VizioPanel(self, spi=spi)
        else:
            self.panel = BoardPanel(self, board)
        self.stack.insertWidget(1, self.panel)

    def state(self, name, color="#a1b4c7"):
        self.badge.setText("●  " + name + "  ")
        self.badge.setStyleSheet(f"color:{color}")

    def toggle_log(self):
        reveal = self.log.isHidden()
        self.log.setVisible(reveal)
        self.toggle.setText("Hide log" if reveal else "Show log")
        if not self.isMaximized() and not self.isFullScreen():
            self.resize(self.width(), max(650, self.sizeHint().height()))

    def append(self, text):
        self.log.moveCursor(QTextCursor.MoveOperation.End)
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def report(self, text):
        self.events.put(("log", text))

    def approve(self, message):
        return QMessageBox.question(self, "Confirm operation", message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def confirm(self, message):
        answer = Queue()
        self.events.put(("ask", (message, answer)))
        if not answer.get():
            raise ValueError("Cancelled before writing.")

    def cancel_wait(self):
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            self.cancel.hide()

    def run(self, task):
        if self.busy:
            return
        self.busy = True
        self.panel.setEnabled(False)
        self.select.setEnabled(False)
        self.status.setText("Working… Keep USB and power connected.")
        self.progress.show()

        def work():
            try:
                task()
                self.events.put(("done", ""))
            except Exception as exc:
                self.events.put(("error", str(exc)))

        Thread(target=work).start()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "ask":
                    message, answer = value
                    answer.put(self.approve(message))
                elif kind == "wait":
                    self.process = value
                    self.cancel.setVisible(value is not None)
                elif kind == "log":
                    self.append(value)
                    if value.strip():
                        self.status.setText(value.strip().splitlines()[-1][:140])
                else:
                    self.busy = False
                    self.process = None
                    self.cancel.hide()
                    self.progress.hide()
                    self.panel.setEnabled(True)
                    self.select.setEnabled(True)
                    if kind == "error":
                        self.status.setText("Stopped. " + value[:130])
                        self.append("Stopped. " + value + "\n")
                    else:
                        self.status.setText("Complete   ·   " + self.status.text())
        except Empty:
            pass

    def closeEvent(self, event):
        if self.busy:
            QMessageBox.information(self, "Operation in progress", "Wait for the current operation before closing.")
            event.ignore()
        else:
            event.accept()


def open_window(exe, initial):
    app = QApplication(["Diamond Flash"])
    app.setApplicationName("Diamond Flash")
    app.setWindowIcon(QIcon(str(ICON)))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE.replace("monospace", "Menlo") if sys.platform == "darwin" else STYLE)
    window = Window(exe, initial)
    window.show()
    app.exec()
