"""把审核页合并进面板，复用 panel.core.review_core 的页面与审核逻辑。"""

from __future__ import annotations

from pathlib import Path

from .core import review_core as core


def set_src(src):
    if src:
        core.SRC = Path(src).expanduser()
    return core.SRC


def render(start=""):
    items = core.all_items()
    state = core.state()
    decisions = state["decisions"]

    index = 0
    if start in core.groups():
        for i, (group, _) in enumerate(items):
            if group == start:
                index = i
                break

    auto = 0
    while index < len(items):
        group, pkg = items[index]
        if core.is_decided(decisions, group, pkg):
            index += 1
            continue
        decisions.pop(pkg, None)
        if core.same_as_repo(group, pkg):
            decisions[pkg] = {"choice": "same", "fp": core.src_fp(group, pkg)}
            auto += 1
            index += 1
            continue
        break
    if auto:
        core.save_state(state)

    if not items or index >= len(items):
        return (
            '<!doctype html><meta charset="utf-8">'
            '<div style="font-family:sans-serif;padding:24px">'
            f'<h2>全部审核完成（素材目录：{core.SRC}）</h2>'
            '<p><a href="/">返回面板</a></p></div>'
        )

    done = sum(1 for group, pkg in items if core.is_decided(decisions, group, pkg))
    group, pkg = items[index]
    return core.page(group, pkg, index + 1, len(items), done)


def decide(group, pkg, choice):
    if (
        group not in core.groups()
        or pkg not in core.packages(group)
        or choice not in ("add", "source", "skip")
    ):
        return False, "bad request"
    ok, message = core.apply_decision(group, pkg, choice)
    if ok:
        state = core.state()
        state["decisions"][pkg] = {"choice": choice, "fp": core.src_fp(group, pkg)}
        core.save_state(state)
    return ok, message


def img(group, pkg, row, fname):
    if any(part in fname for part in ("/", "\\", "..")):
        return None
    base = (core.UX / pkg) if row == "repo" else (core.group_dir(group) / pkg)
    path = core.resolve(pkg, fname, base) if row == "repo" else (base / fname)
    if path is None or not path.exists() or not path.is_file():
        return None
    return path.read_bytes(), core.mime_of(path)


def log_text():
    try:
        return Path("/tmp/icon_review.log").read_text(encoding="utf-8")
    except OSError:
        return "暂无日志"


def unlock():
    return core.clear_stale_lock(0.0)
