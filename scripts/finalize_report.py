#!/usr/bin/env python3
"""一次调用完成「build_trace_input → render_gate」（2026-12-24 性能优化，纯编排）。

原来标准工作流结尾是两条命令（先转通用 input.json，再 render_gate 渲染），中间多一次
模型 tool 往返。本脚本按原参数顺序调用原脚本，任何判定/校验/退出码语义都不改；
失败即停，原样透传退出码。

用法：把原 build_trace_input.py 的全部参数照旧传入，再补 `--run` 与 `--html-output`：
  python3 scripts/finalize_report.py merged.json --run "$RUN" \
      --answer-file "$RUN/answer.txt" --question-file "$RUN/question.txt" \
      --self-check-file "$RUN/selfcheck.json" --policy-files \
      --html-output "标题.html" [--charts-json "$RUN/viz.json"] \
      [--research-notes-file "$RUN/research_notes.md"]

两个只有本脚本认识的参数：
  --html-output <文件名>  必填；交付用 HTML 文件名（落 $RUN）
  --input-json <文件名>   中间通用 JSON 名（默认 input.json）
其余同 build_trace_input.py；`--charts-json` / `--research-notes-file` / `--config` 会转给 render_gate.py。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE.parent / "config" / "trace_report.config.json"


def main() -> int:
    ap = argparse.ArgumentParser(description="build_trace_input + render_gate 一次调用（纯编排）")
    ap.add_argument("--run", required=True, help="本次 run 目录（必须在 Skill 安装目录之外）")
    ap.add_argument("--html-output", required=True, help="最终 HTML 文件名（落 --run 目录）")
    ap.add_argument("--input-json", default="input.json", help="中间通用 JSON 文件名（默认 input.json）")
    ap.add_argument("--charts-json", help="图表数据 JSON（转给 render_gate）")
    ap.add_argument("--research-notes-file", help="研究资料（转给 render_gate）")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="trace_report.config.json")
    known, passthrough = ap.parse_known_args()

    from run_paths import resolve_run_dir, RunPathError
    try:
        run_dir = resolve_run_dir(known.run)
    except RunPathError as exc:
        print(f"错误：{exc}", file=sys.stderr); return 2

    # 1) build_trace_input（原脚本、原参数、原输出）
    build_cmd = [sys.executable, str(HERE / "build_trace_input.py"), *passthrough,
                 "--run", str(run_dir), "--output", known.input_json]
    proc = subprocess.run(build_cmd)
    if proc.returncode != 0:
        return proc.returncode

    # 2) render_gate（原脚本、原校验/退出码）
    render_cmd = [sys.executable, str(HERE / "render_gate.py"), str(run_dir / known.input_json),
                  "--run", str(run_dir), "--output", known.html_output,
                  "--config", known.config]
    if known.charts_json:
        render_cmd += ["--charts-json", known.charts_json]
    if known.research_notes_file:
        render_cmd += ["--research-notes-file", known.research_notes_file]
    return subprocess.run(render_cmd).returncode


if __name__ == "__main__":
    raise SystemExit(main())
