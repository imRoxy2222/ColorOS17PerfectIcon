"""任务执行入口：python -m panel.runner <action> <json>。

面板通过子进程调用本模块，这样长任务可以被取消；runner 再调用现有脚本的 main()。
"""

from __future__ import annotations

import importlib
import json
import sys

from . import BASE, ICONFORGE
from .actions import ACTIONS, build_argv


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if len(argv) < 3:
        print("usage: python -m panel.runner <action> <json>", file=sys.stderr)
        return 2

    action = argv[1]
    spec = ACTIONS.get(action)
    if not spec or spec.get("kind") == "review":
        print(f"未知动作：{action}", file=sys.stderr)
        return 2

    try:
        values = json.loads(argv[2])
        args = build_argv(action, values)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    module_dir = ICONFORGE if spec.get("where") == "iconforge" else BASE
    sys.path.insert(0, str(module_dir))
    module = importlib.import_module(spec["module"])

    if spec.get("arg_main"):
        result = module.main(args)
    else:
        old_argv = sys.argv
        sys.argv = [spec["module"], *args]
        try:
            result = module.main()
        finally:
            sys.argv = old_argv

    return int(result or 0)


if __name__ == "__main__":
    raise SystemExit(main())
