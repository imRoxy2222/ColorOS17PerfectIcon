#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一管理面板启动器：python3 script/管理面板.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from panel.server import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
