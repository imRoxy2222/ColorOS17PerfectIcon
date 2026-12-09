#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CI 入口：打包 Magisk 模块（实际逻辑在 panel.core.pack）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from panel.core.pack import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
