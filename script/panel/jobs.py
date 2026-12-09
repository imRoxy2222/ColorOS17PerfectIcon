"""单任务运行器：启动 panel.runner 子进程并收集日志。"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

LOG_FILE = Path("/tmp/coloros_panel_job.log")


class JobRunner:
    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._canceled = False
        self.state = "idle"
        self.action = ""
        self.returncode = None
        self.started_at = None
        self.finished_at = None
        self.lines = deque(maxlen=3000)

    def start(self, action_id, values):
        from .actions import runner_command

        cmd, cwd, env = runner_command(action_id, values)
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RuntimeError("BUSY")
            self._canceled = False
            self.state = "running"
            self.action = action_id
            self.returncode = None
            self.started_at = time.time()
            self.finished_at = None
            self.lines.clear()
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(cwd),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
            except Exception as exc:
                self.state = "failed"
                self.lines.append(f"! 启动失败：{exc}")
                self.returncode = None
                self._proc = None
                raise
            proc = self._proc
            threading.Thread(target=self._read, args=(proc,), daemon=True).start()

    def _read(self, proc):
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as log:
                log.write(f"\n===== {time.strftime('%F %T')} {self.action} =====\n")
                for line in proc.stdout:
                    text = line.rstrip("\n")
                    with self._lock:
                        self.lines.append(text)
                    log.write(line)
                    log.flush()
        except Exception as exc:
            with self._lock:
                self.lines.append(f"! 读取日志失败：{exc}")

        code = proc.wait()
        with self._lock:
            self.returncode = code
            self.finished_at = time.time()
            self.state = "canceled" if self._canceled else ("done" if code == 0 else "failed")
            if self._proc is proc:
                self._proc = None

    def cancel(self):
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return False
            self._canceled = True
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        return True

    def snapshot(self, offset=0):
        with self._lock:
            lines = list(self.lines)
            if offset < 0 or offset > len(lines):
                offset = 0
            part = lines[offset:]
            return {
                "state": self.state,
                "action": self.action,
                "returncode": self.returncode,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "lines": part,
                "next": offset + len(part),
            }
