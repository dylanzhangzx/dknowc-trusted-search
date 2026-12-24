#!/usr/bin/env python3
"""一次调用完成「检索 + check_elements 要素自检」（2026-12-24 性能优化，纯编排）。

背景：SKILL 原来每轮要分两条命令——`trusted_search.py ...` 再 `check_elements.py --input ... --query ...`，
3–5 轮就是 6–10 次工具往返。本脚本只把两步合成一个进程：先原样调用检索脚本，再调用同一个
`check_elements.check()`，**不改变任何检索参数、判定标准或输出文件**（检索 JSON 照旧逐路落盘）。

用法（额外参数原样透传给你所选的检索脚本）：
  python3 scripts/search_and_check.py "<问题>" --run "$RUN" --output dknowc_search.json \
      --search-type policy [--script deep_query] [--no-check]

输出：stdout 一份合并 JSON：{"search": {...}, "check": {...}}（另存 <run>/<output stem>.check.json）；
       exit = 检索脚本的 exit（4=ask_once 原样透传；非 0 不跑 check）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_elements  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="检索 + check_elements 合并（纯编排）")
    ap.add_argument("query", help="用户问题 / 检索 query（原样传给检索脚本）")
    ap.add_argument("--run", required=True, help="本次 run 目录")
    ap.add_argument("--output", default="dknowc_search.json", help="检索结果 JSON 文件名（默认 dknowc_search.json）")
    ap.add_argument("--script", choices=("trusted_search", "deep_query"), default="trusted_search")
    ap.add_argument("--check-output", default=None, help="自检 JSON 文件名（默认 <output stem>.check.json）")
    ap.add_argument("--no-check", action="store_true", help="只跑检索，不跑 check_elements")
    known, passthrough = ap.parse_known_args()

    from run_paths import resolve_run_dir, RunPathError
    try:
        run_dir = resolve_run_dir(known.run)
    except RunPathError as exc:
        print(f"错误：{exc}", file=sys.stderr); return 2
    out_name = Path(known.output).name
    if not out_name.endswith(".json"):
        print("错误：--output 必须是 .json 文件名", file=sys.stderr); return 2

    script = HERE / (known.script + ".py")
    cmd = [sys.executable, str(script), known.query, *passthrough,
           "--run", str(run_dir), "--output", out_name, "--json-only", "--timing"]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    elapsed = int((time.perf_counter() - t0) * 1000)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        if proc.stdout:
            sys.stdout.write(proc.stdout)
        return proc.returncode
    if proc.stdout:
        # 子脚本的「已保存…」提示放 stderr；stdout 只留本脚本的合并 JSON（便于解析）
        sys.stderr.write(proc.stdout)

    result_path = run_dir / out_name
    # 解析子脚本 --timing 摘要（本脚本自动把 --timing 加到子命令，便于汇总）
    api_ms = None
    for ln in (proc.stderr or "").splitlines():
        if ln.startswith("[timing] "):
            try: api_ms = json.loads(ln[9:]).get("api_ms")
            except Exception: pass

    combined = {
        "search": {"script": known.script, "output": str(result_path), "exit": 0,
                   "elapsed_ms": elapsed, "api_ms": api_ms},
        "check": None,
    }
    if not known.no_check:
        try:
            res = check_elements.check(result_path, known.query)
            combined["check"] = res
            co = known.check_output or (Path(out_name).stem + ".check.json")
            cp = run_dir / Path(co).name
            cp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            combined["check_output"] = str(cp)
        except Exception as exc:  # check 失败不吞掉检索结果，但返回非 0
            combined["check_error"] = f"{type(exc).__name__}: {exc}"
            print(json.dumps(combined, ensure_ascii=False, indent=2))
            return 1
    print(json.dumps(combined, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
