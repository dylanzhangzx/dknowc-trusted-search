#!/usr/bin/env python3
"""DW-0268（2026-12-10）：空 query 预校验回归。

覆盖：
1. `trusted_search.py` / `deep_query.py` 收到空串或全空格时，exit 2、stderr 给出明确错误；
2. 空 query **不发起任何请求**（stdout 无结果、无 tid、进程 5 秒内返回，不触网）；
3. 结构校验：预校验代码位于首个网络调用之前，避免后续重构把它挪到请求之后。
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
passed = 0
failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def run(script: str, arg: str):
    started = time.time()
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / script), arg],
        capture_output=True, text=True, timeout=20,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    return proc, time.time() - started


def main() -> int:
    cases = [
        ("trusted_search.py", "", "空串"),
        ("trusted_search.py", "   ", "全空格"),
        ("deep_query.py", "", "空串"),
        ("deep_query.py", "   ", "全空格"),
    ]
    for script, arg, label in cases:
        proc, elapsed = run(script, arg)
        check(f"{script} {label} → exit 2", proc.returncode == 2, f"rc={proc.returncode}")
        check(f"{script} {label} → stderr 明确报错", "错误：检索问题不能为空" in proc.stderr, proc.stderr[:80])
        check(f"{script} {label} → 未发请求（stdout 为空、5s 内返回）",
              not proc.stdout.strip() and elapsed < 5, f"stdout={proc.stdout[:40]!r} elapsed={elapsed:.2f}s")

    # 行为校验：预校验必须早于鉴权与网络——在「无 Key 环境」下仍应先报空 query
    for script in ("trusted_search.py", "deep_query.py"):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / script), ""],
            capture_output=True, text=True, timeout=20,
            env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/tmp/hw-no-home",
                 "PYTHONDONTWRITEBYTECODE": "1"},
        )
        check(f"{script} 无 Key 环境下仍先报空 query（早于鉴权/触网）",
              proc.returncode == 2 and "检索问题不能为空" in proc.stderr
              and "API Key" not in proc.stderr and "api_key" not in proc.stderr,
              f"rc={proc.returncode} stderr={proc.stderr[:80]!r}")

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())