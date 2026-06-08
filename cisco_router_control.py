import sys
import os
import json
import time
from dataclasses import dataclass
from pathlib import Path

import paramiko
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QGridLayout,
    QCheckBox,
    QSizePolicy,
    QScrollArea,
)


# ==========================================================
# HARDCODED DEFAULTS
# You can change these values if all routers use same SSH login.
# For better production security, use encrypted local storage instead.
# ==========================================================
DEFAULT_SSH_USERNAME = os.getenv("CISCO_SSH_USERNAME", "admin")
DEFAULT_SSH_PASSWORD = os.getenv("CISCO_SSH_PASSWORD", "")
DEFAULT_ENABLE_PASSWORD = os.getenv("CISCO_ENABLE_PASSWORD", "")  # leave empty if router opens directly in privileged mode

# Detect only the primary Cellular interfaces for EHWIC 0 and EHWIC 1.
# Do NOT include child/secondary interfaces such as Cellular0/0/1 or Cellular0/1/1.
PRIMARY_CELLULAR_INTERFACES = ["Cellular0/0/0", "Cellular0/1/0"]
CELLULAR_STATUS_LABEL = ", ".join(PRIMARY_CELLULAR_INTERFACES)

DEFAULT_GIGABIT_INTERFACE = "GigabitEthernet0/0"

ROUTERS_FILE = Path(__file__).with_name("routers.json")


@dataclass
class RouterInfo:
    name: str
    ip: str
    status: str = "Unknown"


class CiscoSshWorker(QThread):
    output = pyqtSignal(str)
    finished = pyqtSignal(bool, str, dict)

    def __init__(
        self,
        router: RouterInfo,
        commands,
        username=DEFAULT_SSH_USERNAME,
        password=DEFAULT_SSH_PASSWORD,
        enable_password=DEFAULT_ENABLE_PASSWORD,
        port=22,
        timeout=10,
    ):
        super().__init__()
        self.router = router
        self.commands = commands
        self.username = username
        self.password = password
        self.enable_password = enable_password
        self.port = port
        self.timeout = timeout

    def run(self):
        client = None
        collected_output = ""

        try:
            self.output.emit(f"[INFO] Connecting to {self.router.name} ({self.router.ip})...\n")

            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(
                hostname=self.router.ip,
                port=self.port,
                username=self.username,
                password=self.password,
                look_for_keys=False,
                allow_agent=False,
                timeout=self.timeout,
                banner_timeout=self.timeout,
                auth_timeout=self.timeout,
            )

            shell = client.invoke_shell()
            time.sleep(0.8)
            collected_output += self._read(shell)

            self._send(shell, "terminal length 0")

            if self.enable_password.strip():
                self._send(shell, "enable")
                self._send(shell, self.enable_password)

            for cmd in self.commands:
                collected_output += self._send(shell, cmd)

            parsed = self._parse_status(collected_output)
            self.finished.emit(True, "Command completed successfully.", parsed)

        except Exception as exc:
            self.output.emit(f"\n[ERROR] {exc}\n")
            self.finished.emit(False, str(exc), {})

        finally:
            if client:
                client.close()

    def _send(self, shell, command):
        self.output.emit(f"> {command}\n")
        shell.send(command + "\n")
        time.sleep(0.9)
        output = self._read(shell)
        if output.strip():
            self.output.emit(output)
        return output

    def _read(self, shell):
        output = ""
        time.sleep(0.25)
        while shell.recv_ready():
            output += shell.recv(65535).decode(errors="ignore")
            time.sleep(0.15)
        return output

    def _parse_status(self, output):
        result = {
            "cellular_interfaces": {},
        }

        for line in output.splitlines():
            clean = " ".join(line.split())
            if not clean:
                continue

            parts = clean.split()
            interface_name = parts[0]

            # Exact match only.
            # This detects Cellular0/0/0 and Cellular0/1/0,
            # but ignores Cellular0/0/1 and Cellular0/1/1.
            if interface_name in PRIMARY_CELLULAR_INTERFACES:
                if len(parts) >= 6:
                    result["cellular_interfaces"][interface_name] = {
                        "line": clean,
                        "ip": parts[1],
                        "status": parts[-2],
                        "protocol": parts[-1],
                    }

            if interface_name == DEFAULT_GIGABIT_INTERFACE:
                result["gigabit_line"] = clean
                if len(parts) >= 6:
                    result["gigabit_ip"] = parts[1]
                    result["gigabit_status"] = parts[-2]
                    result["gigabit_protocol"] = parts[-1]

        cellular_interfaces = result.get("cellular_interfaces", {})

        if cellular_interfaces:
            statuses = [
                info.get("status", "unknown").lower()
                for info in cellular_interfaces.values()
            ]

            if any(status == "up" for status in statuses):
                result["cellular_status"] = "up"
            elif all(status in ["down", "administratively"] for status in statuses):
                result["cellular_status"] = "down"
            else:
                result["cellular_status"] = statuses[0]

            result["cellular_line"] = " | ".join(
                f"{name}: {info['status']}/{info['protocol']}"
                for name, info in cellular_interfaces.items()
            )
        else:
            result["cellular_status"] = "not found"
            result["cellular_line"] = "No primary Cellular interface found"

        return result


class StatusPill(QLabel):
    def __init__(self, text="Unknown", color="gray"):
        super().__init__(text)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumWidth(78)
        self.setFixedHeight(26)
        self.set_status(text, color)

    def set_status(self, text, color):
        self.setText(text)
        palette = {
            "green": ("#DCFCE7", "#15803D", "#86EFAC"),
            "red": ("#FEE2E2", "#B91C1C", "#FCA5A5"),
            "orange": ("#FFEDD5", "#C2410C", "#FDBA74"),
            "blue": ("#DBEAFE", "#1D4ED8", "#93C5FD"),
            "gray": ("#F1F5F9", "#475569", "#CBD5E1"),
        }
        bg, fg, border = palette.get(color, palette["gray"])
        self.setStyleSheet(f"""
            QLabel {{
                background: {bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 13px;
                font-weight: 700;
                padding: 2px 10px;
            }}
        """)


class Card(QFrame):
    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("""
            QFrame {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 14px;
            }
        """)


class ActionCard(Card):
    def __init__(self, number, title, subtitle, button_text, accent, callback):
        super().__init__()
        self.accent = accent

        # Prevent action card from becoming too short
        self.setMinimumHeight(185)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        title_label = QLabel(f"{number}. {title}")
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setFont(QFont("Segoe UI", 16, QFont.Bold))
        title_label.setStyleSheet(f"color: {accent}; border: none; background: transparent;")

        icon = QLabel(self._icon_for(title))
        icon.setAlignment(Qt.AlignCenter)
        icon.setFont(QFont("Segoe UI", 34, QFont.Bold))
        icon.setStyleSheet(f"color: {accent}; border: none; background: transparent;")

        subtitle_label = QLabel(subtitle)
        subtitle_label.setAlignment(Qt.AlignCenter)
        subtitle_label.setFont(QFont("Segoe UI", 10))
        subtitle_label.setStyleSheet("color: #334155; border: none; background: transparent;")

        self.button = QPushButton(button_text)
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setFixedHeight(42)
        self.button.clicked.connect(callback)
        self.button.setStyleSheet(f"""
            QPushButton {{
                background: {accent};
                color: white;
                border: none;
                border-radius: 8px;
                font-weight: 700;
                font-size: 14px;
            }}
            QPushButton:hover {{
                background: {self._darken(accent)};
            }}
            QPushButton:disabled {{
                background: #CBD5E1;
                color: #64748B;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        layout.addWidget(icon)
        layout.addWidget(title_label)
        layout.addWidget(subtitle_label)
        layout.addStretch()
        layout.addWidget(self.button)

    def _icon_for(self, title):
        lower = title.lower()
        if "restart" in lower:
            return "↻"
        if "disable" in lower:
            return "⊘"
        if "enable" in lower:
            return "▶"
        if "activate" in lower:
            return "⚡"
        return "●"

    def _darken(self, hex_color):
        color = QColor(hex_color)
        color = color.darker(115)
        return color.name()


class CiscoRouterControl(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.routers = self.load_routers()
        self.selected_router = self.routers[0] if self.routers else None
        self.last_cellular_interfaces = None

        self.setWindowTitle("Cisco Router Control")
        self.resize(1450, 850)
        self.setMinimumSize(1100, 700)

        self.setStyleSheet("""
            QWidget {
                background: #F8FAFC;
                color: #0F172A;
                font-family: Segoe UI;
                font-size: 14px;
            }
            QLabel {
                background: transparent;
            }
            QLineEdit {
                background: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 8px;
                padding: 10px 12px;
            }
            QLineEdit:focus {
                border: 1px solid #2563EB;
            }
            QListWidget {
                background: #FFFFFF;
                border: none;
                outline: none;
            }
            QListWidget::item {
                padding: 14px;
                margin: 6px 0;
                border-radius: 10px;
                color: #0F172A;
            }
            QListWidget::item:selected {
                background: #EFF6FF;
                border: 1px solid #3B82F6;
            }
            QTextEdit {
                background: #FFFFFF;
                color: #0F172A;
                border: 1px solid #CBD5E1;
                border-radius: 10px;
                font-family: Consolas;
                font-size: 13px;
                padding: 10px;
            }
            QCheckBox {
                spacing: 8px;
                color: #334155;
            }
        """)

        self.build_ui()
        self.populate_router_list()
        self.refresh_selected_router_ui()

    def load_routers(self):
        if not ROUTERS_FILE.exists():
            default_data = {
                "routers": [
                    {"name": "ALLS231RTR01", "ip": "192.168.231.1", "status": "Unknown"},
                    {"name": "ALLS231RTR02", "ip": "192.168.231.2", "status": "Unknown"},
                    {"name": "ALLS231RTR03", "ip": "192.168.231.3", "status": "Unknown"},
                ]
            }
            ROUTERS_FILE.write_text(json.dumps(default_data, indent=2), encoding="utf-8")

        data = json.loads(ROUTERS_FILE.read_text(encoding="utf-8"))
        return [RouterInfo(**item) for item in data.get("routers", [])]

    def save_routers(self):
        data = {
            "routers": [
                {"name": r.name, "ip": r.ip, "status": r.status}
                for r in self.routers
            ]
        }
        ROUTERS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        header = self.build_header()
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(14)

        self.sidebar = self.build_sidebar()
        body.addWidget(self.sidebar, 0)

        # Right-side content panel
        self.content = self.build_content()

        # Put right-side content inside a scroll area
        # This prevents action buttons from being cut when window is smaller
        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.content_scroll.setWidget(self.content)

        body.addWidget(self.content_scroll, 1)

        root.addLayout(body, 1)

        footer = QHBoxLayout()

        self.ready_label = QLabel("● Ready")
        self.ready_label.setStyleSheet("color: #16A34A; font-weight: 600;")

        version = QLabel("Version 1.0.0")
        version.setStyleSheet("color: #475569;")

        footer.addWidget(self.ready_label)
        footer.addStretch()
        footer.addWidget(version)

        root.addLayout(footer)

    def build_header(self):
        card = Card()
        card.setFixedHeight(64)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(18, 10, 18, 10)

        title = QLabel("Cisco Router Control")
        title.setFont(QFont("Segoe UI", 18, QFont.Bold))
        title.setStyleSheet("border: none; background: transparent;")

        self.top_router_label = QLabel("")
        self.top_router_label.setStyleSheet("color: #475569; border: none; background: transparent;")

        layout.addWidget(title)
        layout.addSpacing(18)
        layout.addWidget(self.top_router_label)
        layout.addStretch()

        self.top_status_pill = StatusPill("Unknown", "gray")
        layout.addWidget(self.top_status_pill)

        return card

    def build_sidebar(self):
        card = Card()
        card.setFixedWidth(360)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("Select Router")
        title.setFont(QFont("Segoe UI", 15, QFont.Bold))
        title.setStyleSheet("border: none; background: transparent;")

        refresh_btn = QPushButton("↻")
        refresh_btn.setFixedSize(38, 34)
        refresh_btn.clicked.connect(self.check_status)
        refresh_btn.setStyleSheet(self.secondary_button_style())

        add_btn = QPushButton("+ Add Router")
        add_btn.setMinimumHeight(34)
        add_btn.clicked.connect(self.add_router)
        add_btn.setStyleSheet(self.secondary_button_style())

        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(refresh_btn)
        title_row.addWidget(add_btn)
        layout.addLayout(title_row)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search router by name or IP")
        self.search_input.textChanged.connect(self.populate_router_list)
        layout.addWidget(self.search_input)

        self.router_list = QListWidget()
        self.router_list.currentRowChanged.connect(self.on_router_changed)
        layout.addWidget(self.router_list, 1)

        manage_btn = QPushButton("⚙ Manage Router List")
        manage_btn.setMinimumHeight(40)
        manage_btn.clicked.connect(self.show_manage_router_help)
        manage_btn.setStyleSheet(self.secondary_button_style())
        layout.addWidget(manage_btn)

        return card

    def build_content(self):
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(16)

        top_row = QHBoxLayout()

        router_box = QVBoxLayout()
        self.router_name_label = QLabel("")
        self.router_name_label.setFont(QFont("Segoe UI", 18, QFont.Bold))
        self.router_ip_label = QLabel("")
        self.router_ip_label.setStyleSheet("color: #334155;")
        router_box.addWidget(self.router_name_label)
        router_box.addWidget(self.router_ip_label)

        self.refresh_btn = QPushButton("↻ Refresh Status")
        self.refresh_btn.setMinimumHeight(40)
        self.refresh_btn.clicked.connect(self.check_status)
        self.refresh_btn.setStyleSheet(self.secondary_button_style())

        top_row.addLayout(router_box)
        top_row.addStretch()
        top_row.addWidget(self.refresh_btn)
        layout.addLayout(top_row)

        self.info_grid = QGridLayout()
        self.info_grid.setSpacing(12)

        self.reachable_pill = StatusPill("Unknown", "gray")
        self.last_updated_label = QLabel("-")
        self.response_time_label = QLabel("-")

        self.info_grid.addWidget(self.small_info_card("Reachability", self.reachable_pill), 0, 0)
        self.info_grid.addWidget(self.small_info_card("Last Updated", self.last_updated_label), 0, 1)
        self.info_grid.addWidget(self.small_info_card("Response Time", self.response_time_label), 0, 2)
        layout.addLayout(self.info_grid)

        action_title = QLabel("Actions")
        action_title.setFont(QFont("Segoe UI", 15, QFont.Bold))
        layout.addWidget(action_title)

        action_grid = QGridLayout()
        action_grid.setSpacing(14)

        self.restart_card = ActionCard(
            "1",
            "Restart Both Cellular",
            "Restart Cellular0/0/0\nand Cellular0/1/0",
            "Restart Both",
            "#2563EB",
            self.restart_cellular,
        )
        self.restart_cell_000_card = ActionCard(
            "1A",
            "Restart Cell 0/0/0",
            "Restart only\nCellular0/0/0",
            "Restart 0/0/0",
            "#0EA5E9",
            self.restart_cellular_000,
        )
        self.restart_cell_010_card = ActionCard(
            "1B",
            "Restart Cell 0/1/0",
            "Restart only\nCellular0/1/0",
            "Restart 0/1/0",
            "#6366F1",
            self.restart_cellular_010,
        )
        self.activate_cell_000_card = ActionCard(
            "A",
            "Activate Cellular",
            "Try no shutdown on\nCellular0/0/0",
            "Activate Cellular",
            "#16A34A",
            self.activate_cellular_000,
        )
        self.activate_cell_010_card = ActionCard(
            "A",
            "Activate Cell 0/1/0",
            "No shutdown\nCellular0/1/0",
            "Activate 0/1/0",
            "#16A34A",
            self.activate_cellular_010,
        )
        self.disable_card = ActionCard(
            "2",
            "Disable G0/0",
            "Shutdown\nGigabitEthernet0/0",
            "Disable G0/0",
            "#EA580C",
            self.disable_g0,
        )
        self.enable_card = ActionCard(
            "3",
            "Enable G0/0",
            "No shutdown\nGigabitEthernet0/0",
            "Enable G0/0",
            "#16A34A",
            self.enable_g0,
        )

        action_grid.addWidget(self.restart_card, 0, 0)
        action_grid.addWidget(self.restart_cell_000_card, 0, 1)
        action_grid.addWidget(self.restart_cell_010_card, 0, 2)
        action_grid.addWidget(self.activate_cell_000_card, 1, 0)
        action_grid.addWidget(self.activate_cell_010_card, 1, 1)
        action_grid.addWidget(self.disable_card, 2, 0)
        action_grid.addWidget(self.enable_card, 2, 1)
        layout.addLayout(action_grid)

        status_title = QLabel("Interface Status")
        status_title.setFont(QFont("Segoe UI", 15, QFont.Bold))
        layout.addWidget(status_title)

        status_row = QHBoxLayout()
        self.cellular_000_status_pill = StatusPill("Unknown", "gray")
        self.cellular_010_status_pill = StatusPill("Unknown", "gray")
        self.gigabit_status_pill = StatusPill("Unknown", "gray")
        self.router_reachability_pill = StatusPill("Unknown", "gray")

        status_row.addWidget(
            self.interface_status_card(
                "Cellular EHWIC 0",
                "Cellular0/0/0",
                self.cellular_000_status_pill
            )
        )
        status_row.addWidget(
            self.interface_status_card(
                "Cellular EHWIC 1",
                "Cellular0/1/0",
                self.cellular_010_status_pill
            )
        )
        status_row.addWidget(self.interface_status_card("Gigabit Interface", DEFAULT_GIGABIT_INTERFACE, self.gigabit_status_pill))
        status_row.addWidget(self.interface_status_card("Router Reachability", "Reachable", self.router_reachability_pill))

        check_btn = QPushButton("⌁ Check Status")
        check_btn.setMinimumHeight(46)
        check_btn.clicked.connect(self.check_status)
        check_btn.setStyleSheet(self.secondary_button_style())
        status_row.addWidget(check_btn)
        layout.addLayout(status_row)

        output_header = QHBoxLayout()
        output_title = QLabel("Command Output")
        output_title.setFont(QFont("Segoe UI", 15, QFont.Bold))
        clear_btn = QPushButton("🗑 Clear")
        clear_btn.clicked.connect(lambda: self.output_box.clear())
        clear_btn.setStyleSheet(self.secondary_button_style())
        output_header.addWidget(output_title)
        output_header.addStretch()
        output_header.addWidget(clear_btn)
        layout.addLayout(output_header)

        self.output_box = QTextEdit()
        self.output_box.setMinimumHeight(140)
        layout.addWidget(self.output_box, 1)

        self.save_config_checkbox = QCheckBox("Save configuration after action using write memory")
        self.save_config_checkbox.setChecked(False)
        layout.addWidget(self.save_config_checkbox)

        return card

    def small_info_card(self, label_text, value_widget):
        card = Card()
        card.setMinimumHeight(72)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(18, 12, 18, 12)

        text_box = QVBoxLayout()
        label = QLabel(label_text)
        label.setStyleSheet("color: #475569; border: none; background: transparent;")
        text_box.addWidget(label)
        text_box.addWidget(value_widget)
        layout.addLayout(text_box)
        return card

    def interface_status_card(self, title, subtitle, pill):
        card = Card()
        card.setMinimumHeight(78)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)

        text_box = QVBoxLayout()
        title_label = QLabel(title)
        title_label.setStyleSheet("color: #475569; border: none; background: transparent;")
        sub_label = QLabel(subtitle)
        sub_label.setFont(QFont("Segoe UI", 10, QFont.Bold))
        sub_label.setStyleSheet("color: #0F172A; border: none; background: transparent;")
        text_box.addWidget(title_label)
        text_box.addWidget(sub_label)

        layout.addLayout(text_box)
        layout.addStretch()
        layout.addWidget(pill)
        return card

    def secondary_button_style(self):
        return """
            QPushButton {
                background: #FFFFFF;
                color: #2563EB;
                border: 1px solid #93C5FD;
                border-radius: 8px;
                font-weight: 700;
                padding: 8px 14px;
            }
            QPushButton:hover {
                background: #EFF6FF;
            }
            QPushButton:disabled {
                color: #94A3B8;
                border-color: #CBD5E1;
            }
        """

    def populate_router_list(self):
        if not hasattr(self, "router_list"):
            return

        query = self.search_input.text().lower().strip() if hasattr(self, "search_input") else ""

        self.router_list.blockSignals(True)
        self.router_list.clear()

        selected_index = 0

        for index, router in enumerate(self.routers):
            if query and query not in router.name.lower() and query not in router.ip.lower():
                continue

            item = QListWidgetItem(f"{router.name}\n{router.ip}     ● {router.status}")
            item.setData(Qt.UserRole, router.ip)
            self.router_list.addItem(item)

            if self.selected_router and router.ip == self.selected_router.ip:
                selected_index = self.router_list.count() - 1

        if self.router_list.count() > 0:
            self.router_list.setCurrentRow(selected_index)

        self.router_list.blockSignals(False)

    def on_router_changed(self, row):
        if row < 0:
            return

        item = self.router_list.item(row)
        if not item:
            return

        ip = item.data(Qt.UserRole)
        for router in self.routers:
            if router.ip == ip:
                self.selected_router = router
                break

        self.last_cellular_interfaces = None
        self.refresh_selected_router_ui()

    def refresh_selected_router_ui(self):
        router = self.selected_router
        if not router:
            return

        self.router_name_label.setText(router.name)
        self.router_ip_label.setText(router.ip)
        self.top_router_label.setText(f"{router.name} | {router.ip}")

        color = self.status_color(router.status)
        self.top_status_pill.set_status(router.status, color)
        self.reachable_pill.set_status(router.status, color)
        self.router_reachability_pill.set_status(router.status, color)

        if hasattr(self, "restart_card"):
            if self.last_cellular_interfaces is None:
                self.set_default_cellular_action_visibility()
            else:
                self.update_cellular_action_visibility(self.last_cellular_interfaces)

    def set_default_cellular_action_visibility(self):
        # Before status check, show restart options and hide activate options.
        self.restart_card.setVisible(True)
        self.restart_cell_000_card.setVisible(True)
        self.restart_cell_010_card.setVisible(True)
        self.activate_cell_000_card.setVisible(False)
        self.activate_cell_010_card.setVisible(False)

    def update_cellular_action_visibility(self, cellular_interfaces):
        found_interfaces = set(cellular_interfaces.keys())

        has_cell_000 = "Cellular0/0/0" in found_interfaces
        has_cell_010 = "Cellular0/1/0" in found_interfaces
        found_count = int(has_cell_000) + int(has_cell_010)

        # Correct rule:
        # - If both exist: show Restart Both + Restart 0/0/0 + Restart 0/1/0.
        # - If only Cellular0/0/0 exists: show Restart 0/0/0 only.
        # - If only Cellular0/1/0 exists: show Restart 0/1/0 only.
        # - If none exist: show Activate Cellular only.
        #
        # IMPORTANT:
        # A missing primary interface such as Cellular0/1/0 means the router
        # does not have that module/interface. Do not show Activate 0/1/0,
        # because "no shutdown" cannot create a missing hardware interface.
        self.restart_card.setVisible(found_count == 2)
        self.restart_cell_000_card.setVisible(has_cell_000)
        self.restart_cell_010_card.setVisible(has_cell_010)

        show_activate = found_count == 0
        self.activate_cell_000_card.setVisible(show_activate)
        self.activate_cell_010_card.setVisible(False)

    def status_color(self, status):
        status = (status or "").lower()
        if status in ["online", "connected", "reachable"]:
            return "green"
        if status in ["offline", "failed", "unreachable"]:
            return "red"
        if status in ["unknown"]:
            return "orange"
        return "gray"

    def current_router_or_warn(self):
        if not self.selected_router:
            QMessageBox.warning(self, "No Router Selected", "Please select a router first.")
            return None
        return self.selected_router

    def base_status_commands(self):
        return [
            "show clock",
            "show ip interface brief",
        ]

    def restart_cellular(self):
        router = self.current_router_or_warn()
        if not router:
            return

        commands = ["configure terminal"]

        # Restart both supported primary Cellular interfaces.
        # Child/secondary interfaces Cellular0/0/1 and Cellular0/1/1 are intentionally ignored.
        for cellular_interface in PRIMARY_CELLULAR_INTERFACES:
            commands.extend([
                f"interface {cellular_interface}",
                "shutdown",
                "no shutdown",
            ])

        commands.append("end")

        if self.save_config_checkbox.isChecked():
            commands.append("write memory")

        commands.extend(self.base_status_commands())
        self.run_commands(commands)

    def restart_cellular_000(self):
        self.restart_specific_cellular("Cellular0/0/0")

    def restart_cellular_010(self):
        self.restart_specific_cellular("Cellular0/1/0")

    def restart_specific_cellular(self, cellular_interface):
        router = self.current_router_or_warn()
        if not router:
            return

        if cellular_interface not in PRIMARY_CELLULAR_INTERFACES:
            QMessageBox.warning(
                self,
                "Unsupported Cellular Interface",
                f"{cellular_interface} is not allowed.\n\n"
                "Only Cellular0/0/0 and Cellular0/1/0 are supported."
            )
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Cellular Restart",
            f"Restart {cellular_interface} on:\n\n"
            f"{router.name} ({router.ip})\n\n"
            "Continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if confirm != QMessageBox.Yes:
            return

        commands = [
            "configure terminal",
            f"interface {cellular_interface}",
            "shutdown",
            "no shutdown",
            "end",
        ]

        if self.save_config_checkbox.isChecked():
            commands.append("write memory")

        commands.extend(self.base_status_commands())
        self.run_commands(commands)

    def activate_cellular_000(self):
        self.activate_specific_cellular("Cellular0/0/0")

    def activate_cellular_010(self):
        self.activate_specific_cellular("Cellular0/1/0")

    def activate_specific_cellular(self, cellular_interface):
        router = self.current_router_or_warn()
        if not router:
            return

        if cellular_interface not in PRIMARY_CELLULAR_INTERFACES:
            QMessageBox.warning(
                self,
                "Unsupported Cellular Interface",
                f"{cellular_interface} is not allowed.\n\n"
                "Only Cellular0/0/0 and Cellular0/1/0 are supported."
            )
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Cellular Activation",
            f"Activate {cellular_interface} on:\n\n"
            f"{router.name} ({router.ip})\n\n"
            "This will run 'no shutdown' on the selected interface.\n\n"
            "Continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if confirm != QMessageBox.Yes:
            return

        commands = [
            "configure terminal",
            f"interface {cellular_interface}",
            "no shutdown",
            "end",
        ]

        if self.save_config_checkbox.isChecked():
            commands.append("write memory")

        commands.extend(self.base_status_commands())
        self.run_commands(commands)

    def disable_g0(self):
        router = self.current_router_or_warn()
        if not router:
            return

        confirm = QMessageBox.question(
            self,
            "Confirm Disable G0/0",
            f"You are about to disable {DEFAULT_GIGABIT_INTERFACE} on:\n\n"
            f"{router.name} ({router.ip})\n\n"
            "If SSH uses this interface, the connection will disconnect immediately.\n\n"
            "Continue?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )

        if confirm != QMessageBox.Yes:
            return

        commands = [
            "configure terminal",
            f"interface {DEFAULT_GIGABIT_INTERFACE}",
            "shutdown",
            "end",
        ]

        if self.save_config_checkbox.isChecked():
            commands.append("write memory")

        commands.extend(self.base_status_commands())
        self.run_commands(commands)

    def enable_g0(self):
        router = self.current_router_or_warn()
        if not router:
            return

        commands = [
            "configure terminal",
            f"interface {DEFAULT_GIGABIT_INTERFACE}",
            "no shutdown",
            "end",
        ]

        if self.save_config_checkbox.isChecked():
            commands.append("write memory")

        commands.extend(self.base_status_commands())
        self.run_commands(commands)

    def check_status(self):
        router = self.current_router_or_warn()
        if not router:
            return
        self.run_commands(self.base_status_commands())

    def run_commands(self, commands):
        router = self.current_router_or_warn()
        if not router:
            return

        self.set_busy(True)
        self.output_box.append(f"\n=== {router.name} ({router.ip}) ===\n")

        self.worker = CiscoSshWorker(router, commands)
        self.worker.output.connect(self.output_box.append)
        self.worker.finished.connect(self.on_command_finished)
        self.worker.start()

    def on_command_finished(self, success, message, parsed):
        router = self.selected_router

        if router:
            router.status = "Online" if success else "Offline"

        if success:
            self.ready_label.setText("● Ready")
            self.ready_label.setStyleSheet("color: #16A34A; font-weight: 600;")
            self.reachable_pill.set_status("Reachable", "green")
            self.router_reachability_pill.set_status("YES", "green")
            self.top_status_pill.set_status("Online", "green")
            self.last_updated_label.setText(time.strftime("%Y-%m-%d %H:%M:%S"))
            self.response_time_label.setText("SSH OK")

            cellular_interfaces = parsed.get("cellular_interfaces", {})
            self.last_cellular_interfaces = cellular_interfaces
            cellular_pills = {
                "Cellular0/0/0": self.cellular_000_status_pill,
                "Cellular0/1/0": self.cellular_010_status_pill,
            }

            for interface_name, pill in cellular_pills.items():
                interface_info = cellular_interfaces.get(interface_name)

                if not interface_info:
                    pill.set_status("NOT FOUND", "orange")
                    continue

                status = interface_info.get("status", "unknown")
                protocol = interface_info.get("protocol", "unknown")
                label = f"{status.upper()}/{protocol.upper()}"

                if status.lower() == "up" and protocol.lower() == "up":
                    color = "green"
                elif status.lower() in ["down", "administratively"]:
                    color = "red"
                else:
                    color = "orange"

                pill.set_status(label, color)

            self.update_cellular_action_visibility(cellular_interfaces)

            gigabit_status = parsed.get("gigabit_status", "Unknown")
            self.gigabit_status_pill.set_status(
                gigabit_status.upper(),
                "green" if gigabit_status.lower() == "up" else "red",
            )
        else:
            self.ready_label.setText("● Failed")
            self.ready_label.setStyleSheet("color: #DC2626; font-weight: 600;")
            self.reachable_pill.set_status("Offline", "red")
            self.router_reachability_pill.set_status("NO", "red")
            self.top_status_pill.set_status("Offline", "red")
            self.response_time_label.setText("SSH Failed")

        self.populate_router_list()
        self.refresh_selected_router_ui()
        self.set_busy(False)
        self.output_box.append(f"\n[RESULT] {message}\n")

    def set_busy(self, busy):
        buttons = [
            self.refresh_btn,
            self.restart_card.button,
            self.restart_cell_000_card.button,
            self.restart_cell_010_card.button,
            self.activate_cell_000_card.button,
            self.activate_cell_010_card.button,
            self.disable_card.button,
            self.enable_card.button,
        ]
        for btn in buttons:
            btn.setDisabled(busy)

        self.ready_label.setText("● Running..." if busy else "● Ready")
        self.ready_label.setStyleSheet(
            "color: #EA580C; font-weight: 600;" if busy else "color: #16A34A; font-weight: 600;"
        )

    def add_router(self):
        # Lightweight add-router flow using simple dialog style.
        name, ip = self.simple_add_router_dialog()
        if not name or not ip:
            return

        self.routers.append(RouterInfo(name=name, ip=ip, status="Unknown"))
        self.save_routers()
        self.populate_router_list()

    def simple_add_router_dialog(self):
        dialog = QWidget()
        # Use QMessageBox instructions instead of a custom modal to keep file single/simple.
        QMessageBox.information(
            self,
            "Add Router",
            "For this starter version, edit routers.json to add routers.\n\n"
            "Example:\n"
            '{ "name": "ALLS231RTR04", "ip": "192.168.231.4", "status": "Unknown" }\n\n'
            "Then restart the app."
        )
        return None, None

    def show_manage_router_help(self):
        QMessageBox.information(
            self,
            "Manage Router List",
            f"Router list is loaded from:\n\n{ROUTERS_FILE}\n\n"
            "Edit that file to add, remove, or rename routers.\n"
            "After editing, restart the app."
        )


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = CiscoRouterControl()
    window.show()
    sys.exit(app.exec_())
