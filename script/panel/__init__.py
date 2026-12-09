"""本地脚本管理面板。"""

from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
REPO = BASE.parent
ICONFORGE = BASE / "iconforge"
UI = Path(__file__).resolve().parent / "ui"
