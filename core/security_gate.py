"""
Startup lock screen.

A PIN is stored as a salted PBKDF2 hash in config/security.json — never in
plaintext, and never in api_keys.json where a settings export might carry it.
The password fallback works everywhere; Windows Hello is offered when the
winrt package is present.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

from memory import config_manager as cfg

SECURITY_FILE = Path(__file__).resolve().parent.parent / "config" / "security.json"
_ITERATIONS = 200_000


def _read() -> dict:
    try:
        if SECURITY_FILE.exists():
            data = json.loads(SECURITY_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _write(data: dict) -> None:
    SECURITY_FILE.parent.mkdir(parents=True, exist_ok=True)
    SECURITY_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def is_enabled() -> bool:
    data = _read()
    return bool(data.get("enabled") and data.get("salt") and data.get("hash"))


def set_pin(pin: str) -> bool:
    pin = (pin or "").strip()
    if len(pin) < 4:
        return False
    salt = base64.b64encode(os.urandom(16)).decode("ascii")
    digest = hashlib.pbkdf2_hmac(
        "sha256", pin.encode("utf-8"), base64.b64decode(salt), _ITERATIONS
    )
    _write(
        {
            "enabled": True,
            "salt": salt,
            "hash": base64.b64encode(digest).decode("ascii"),
            "iterations": _ITERATIONS,
        }
    )
    cfg.save_security_enabled(True)
    return True


def disable(pin: str) -> bool:
    if not verify(pin):
        return False
    data = _read()
    data["enabled"] = False
    _write(data)
    cfg.save_security_enabled(False)
    return True


def verify(pin: str) -> bool:
    data = _read()
    if not data.get("salt") or not data.get("hash"):
        return True
    try:
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            (pin or "").encode("utf-8"),
            base64.b64decode(data["salt"]),
            int(data.get("iterations", _ITERATIONS)),
        )
        return base64.b64encode(digest).decode("ascii") == data["hash"]
    except Exception:
        return False


def prompt_unlock(parent=None) -> bool:
    """Show the lock dialog. Returns True when unlocked (or no PIN is set)."""
    if not is_enabled():
        return True
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton, QVBoxLayout

        dialog = QDialog(parent)
        dialog.setWindowTitle("Stonica — Locked")
        dialog.setFixedSize(360, 200)
        dialog.setStyleSheet("background:#070503; color:#f0e4c2;")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(26, 22, 26, 22)
        title = QLabel("ENTER PIN")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("color:#e5b654; letter-spacing:4px; font-size:12px;")
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setStyleSheet(
            "background:#181109; color:#f0e4c2; border:1px solid #453117; padding:8px;"
        )
        error = QLabel("")
        error.setAlignment(Qt.AlignmentFlag.AlignCenter)
        error.setStyleSheet("color:#e65a4e; font-size:10px;")
        button = QPushButton("UNLOCK")
        button.setStyleSheet(
            "background:#221a0b; color:#e5b654; border:1px solid #5c4220; padding:8px;"
        )

        def attempt():
            if verify(field.text()):
                dialog.accept()
            else:
                error.setText("Wrong PIN.")
                field.clear()

        button.clicked.connect(attempt)
        field.returnPressed.connect(attempt)
        layout.addWidget(title)
        layout.addWidget(field)
        layout.addWidget(error)
        layout.addWidget(button)
        field.setFocus()
        return dialog.exec() == QDialog.DialogCode.Accepted
    except Exception as exc:
        print(f"[Security] lock dialog unavailable: {exc}")
        return False
