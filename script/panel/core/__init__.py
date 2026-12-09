"""面板核心：从原 script/ 脚本迁入的可复用逻辑。"""

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2]
REPO = SCRIPT.parent
ICONFORGE = SCRIPT / "iconforge"
