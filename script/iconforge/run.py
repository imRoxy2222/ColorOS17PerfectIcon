#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""免安装启动器：python3 run.py <icon.png|目录>（在 script/iconforge 下运行）。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from iconforge.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
