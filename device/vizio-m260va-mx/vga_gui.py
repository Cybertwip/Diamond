# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Mega adapter, TV service and firmware controls."""
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget

import flash
from flash_panel import FileLabel, Selector, button, card, divider, label, row


class VizioPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("panel")
        self.window = window
        self.image = flash.default_image()
        self.ports = None
        self.needs_port = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        def action(title, name, style=""):
            widget = button(title, lambda: self.start(name), style)
            if name not in ("check", "dry"):
                self.needs_port.append(widget)
            return widget

        connection = card(layout, True)
        connection.addWidget(label("Arduino Mega 2560", "title"))
        self.port = Selector()
        self.port.setMinimumContentsLength(18)
        self.port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.port.currentIndexChanged.connect(self.selected)
        connection.addWidget(self.port, 1)
        connection.addWidget(button("Rescan", lambda: self.scan(force=True)))
        connection.addWidget(action("Probe", "probe", "mint"))

        columns = QHBoxLayout()
        columns.setSpacing(14)
        layout.addLayout(columns)
        left, right = card(columns), card(columns)
        left.addWidget(label("01    ARDUINO ADAPTER", "eyebrow"))
        left.addWidget(label("M260VA.ino", "title"))
        left.addWidget(label("Disconnect VGA and any Magnos equipment before uploading the sketch.", wrap=True))
        row(left, action("Check build", "check"), action("Upload sketch…", "upload", "blue"))
        divider(left)
        row(left, label("02    TV CONNECTION", "eyebrow"), None, label("115200  ·  8N1"))
        left.addWidget(label("Listen with D18 and the output to the TV disconnected. Confirm TV RX before driving it.", wrap=True))
        row(left, action("Listen only", "listen", "blue"), action("Identify NOR", "identify"))
        right.addWidget(label("03    TV FIRMWARE", "eyebrow"))
        self.name = FileLabel()
        self.detail = label("")
        right.addWidget(self.name)
        right.addWidget(self.detail)
        self.show_image()
        row(right, button("Choose image…", self.choose, "blue"), action("Check image", "dry"))
        divider(right)
        right.addWidget(label("NOR SERVICE   /   8 MiB", "eyebrow"))
        row(right, action("Save backup…", "backup"), action("Verify TV", "verify"))
        right.addWidget(action("Back up and flash TV…", "flash", "peach"))
        window.warning.setText("Experimental VGA service  ·  Confirm the UART pins and isolation. Use stable power and independent recovery.")
        self.scan()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.scan)
        self.timer.start(1200)

    def scan(self, force=False):
        if self.window.busy:
            return
        try:
            names = flash.serial_ports()
        except (OSError, RuntimeError) as exc:
            self.window.status.setText(str(exc))
            names = []
        if self.ports == names and not force:
            return
        previous = self.port.currentData()
        self.ports = names
        self.port.blockSignals(True)
        self.port.clear()
        if len(names) != 1:
            self.port.addItem("Choose a serial port" if names else "No USB serial port")
        for name in names:
            self.port.addItem(name, name)
        if previous in names:
            self.port.setCurrentIndex(self.port.findData(previous))
        self.port.blockSignals(False)
        self.selected()
        if not names:
            self.window.status.setText("Waiting for USB. Check the data cable and connect the Mega directly. Scanning automatically.")
        else:
            self.window.status.setText("Probe checks the installed sketch. Use Upload sketch for a new adapter.")

    def selected(self):
        selected = self.port.currentData()
        for widget in self.needs_port:
            widget.setEnabled(bool(selected))
        if selected:
            self.window.state("PORT DETECTED", "#61e7be")
        else:
            self.window.state("SELECT PORT" if self.ports else "DISCONNECTED")

    def show_image(self):
        self.name.set_file(self.image, "No image selected")
        if not self.image:
            self.detail.setText("Choose a fitted P935 or an 8 MiB NOR backup.")
            return
        kind = "Diamond P935" if self.image.suffix.lower() == ".p935" else "NOR image"
        try:
            size = self.image.stat().st_size
        except OSError:
            self.detail.setText("File unavailable. Choose another image.")
        else:
            self.detail.setText(f"{kind}   ·   {size / 1048576:.2f} MiB")
        self.detail.setToolTip(str(self.image))

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select TV firmware",
            str(self.image.parent) if self.image else "", "TV images (*.p935 *.bin *.BIN);;All files (*)")
        if path:
            self.image = Path(path)
            self.show_image()
            self.window.status.setText(str(self.image))
        return bool(path)

    def start(self, action):
        if action in ("verify", "flash", "dry") and not self.image and not self.choose():
            return
        backup = None
        if action in ("backup", "flash"):
            path, _ = QFileDialog.getSaveFileName(self, "New backup for this TV", "", "NOR backup (*.bin)")
            if not path:
                return
            backup = Path(path)
        port, image, window = self.port.currentData(), self.image, self.window
        window.run(lambda: flash.execute("flash" if action == "dry" else action, port, image, backup,
            action == "dry", lambda line: window.report(line + "\n"), window.confirm))
