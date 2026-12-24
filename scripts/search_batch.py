#!/usr/bin/env python3
"""并行执行多路检索（trusted_search / deep_query）并做参数级去重（2026-12-24 性能优化）。

用法：
  python3 scripts/search_batch.py --run "$RUN" --plan plan.json [--jobs 3]

plan.json（每个 job 的 args 原样透传给对应脚本；--run/--output 由本脚本补，不要在 args 里写）：
  {"jobs":[
    {"route":"policy_main", "script":"trusted_search", "output":"s1_policy.json",
     "args":["<query>", "--search-type", "policy"]},
    {"route":"govsite", "script":"trusted_search", "output":"s2_govsite.json",
     "args":["<query>", "--search-type", "govSite"]},
    {"route":"deep_main", "script":"deep_query", "output":"s3_deep.json",
     "args":["<复杂问题>"]}
  ]}

行为（纯编排，不改任何判定/检索语义）：
  - 默认 --jobs 3；单批并发上限 4。
  - 按 (script, 规范化 args) 去重：完全相同的调用只跑 1 次，后续 job 标 duplicate_of 并复制同一产物。
  - **deep_query 默认不并发**：不论 --jobs 多少，deep job 串行 1 个接 1 个（本脚本先跑 trusted_search，再串行 deep）。
  - 逐路 `--json-only --output <output>` 即时落盘（子进程写完才返回）；每个 job 必须独立 output。
  - 任意一路 `quota_exhausted:true` / 402/429 余额类 → 不再提交新 job，整批停（exit 2）。
  - 非 quota 的 429/限流提示 → 后续 job 回退串行（--jobs 1）继续（记录 rate_limited）。
  - 一个 job 失败不重试；其他独立 job 继续（除非 quota 整批停）。
  - 汇总写 `<run>/search_batch_summary.json` 并以同样 JSON 打印 stdout；每条含 `{route, ok, n, error}`。
  - 退出码：0 全部成功；1 有失败；2 quota 整批停。

--dry-run：只校验 plan / 去重 / 打印将执行的计划，不发检索。
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPTS = {"trusted_search": SCRIPT_DIR / "trusted_search.py", "deep_query": SCRIPT_DIR / "deep_query.py"}
SAFE_NAME = re.compile(r"^[^/\\]+\.json$")
MAX_JOBS = 4
DEFAULT_JOBS = 3
DEFAULT_TIMEOUT = 900


def norm_args(args: list[str]) -> list[str]:
    """去掉 --run/--output/--json-only 后的规范化 args（用于去重签名）。"""
    out: list[str] = []
    i = 0
    while i < len(args):
        a = str(args[i])
        if a in ("--run", "--output", "-o", "--json-only"):
            i += 2 if a in ("--run", "--output", "-o") else 1
            continue
        if a.startswith("--run=") or a.startswith("--output="):
            i += 1
            continue
        if a == "--timing":
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _prep_jobs(raw_jobs: list[dict], run_dir: Path) -> tuple[list[dict], list[str]]:
    """校验 plan → jobs（含 sig, duplicate_of）。返回 (jobs, errors)。"""
    jobs: list[dict] = []
    errors: list[str] = []
    seen_outputs: set[str] = set()
    for i, j in enumerate(raw_jobs):
        if not isinstance(j, dict):
            errors.append(f"jobs[{i}] 不是对象"); continue
        script = str(j.get("script") or "trusted_search").strip()
        if script not in SCRIPTS:
            errors.append(f"jobs[{i}].script 必须是 trusted_search 或 deep_query: {script!r}"); continue
        out = str(j.get("output") or "").strip()
        if not SAFE_NAME.match(out):
            errors.append(f"jobs[{i}].output 必须是 run 目录内 .json 文件名: {out!r}"); continue
        if out in seen_outputs:
            errors.append(f"jobs[{i}].output 重复: {out}"); continue
        seen_outputs.add(out)
        args = j.get("args") or []
        if not isinstance(args, list) or not args:
            errors.append(f"jobs[{i}].args 必须是非空数组"); continue
        args = [str(x) for x in args]
        if any(a in ("--run", "--output", "-o") or a.startswith(("--run=", "--output=")) for a in args):
            errors.append(f"jobs[{i}].args 不得含 --run/--output（由 search_batch 统一补）"); continue
        route = str(j.get("route") or Path(out).stem)
        jobs.append({"index": i, "route": route, "script": script, "output": out,
                     "args": args, "sig": script + "\0" + "\0".join(norm_args(args))})
    # 去重（保留首个）
    first: dict[str, str] = {}
    for j in jobs:
        if j["sig"] in first:
            j["duplicate_of"] = first[j["sig"]]
        else:
            first[j["sig"]] = j["route"]
    return jobs, errors


def _count_articles(path: Path) -> int:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return 0
        data = d.get("data") if isinstance(d.get("data"), dict) else None
        if data is None and isinstance(d.get("content"), dict):
            data = d["content"].get("data") if isinstance(d["content"].get("data"), dict) else {}
        if isinstance(data, dict):
            arts = data.get("检索文章")
            if isinstance(arts, list):
                return len(arts)
            n = data.get("文章数量")
            if isinstance(n, int):
                return n
    except Exception:
        pass
    return 0


def _classify_quota(stdout: str, stderr: str):
    """返回 (quota_stop, rate_limited)。quota_exhausted=true 优先 → 整批停。"""
    txt = (stdout or "") + "\n" + (stderr or "")
    quota = False
    try:
        if '"quota_exhausted": true' in txt or '"quota_exhausted":true' in txt:
            quota = True
        if '"status_code": 402' in txt or '"status_code": 429' in txt:
            # 402 一定是 quota；429 只看是否 quota_exhausted 已标。
            if '"status_code": 402' in txt:
                quota = True
    except Exception:
        pass
    rate = (not quota) and ("429" in txt or "限流" in txt or "繁忙" in txt or "rate limit" in txt.lower())
    return quota, rate


def _run_one(job: dict, run_dir: Path, timeout: int) -> dict:
    started = time.perf_counter()
    cmd = [sys.executable, str(SCRIPTS[job["script"]]),
           *job["args"], "--run", str(run_dir), "--output", job["output"], "--json-only", "--timing"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        elapsed = int((time.perf_counter() - started) * 1000)
        out = run_dir / job["output"]
        try:
            td = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
            valid = isinstance(td, dict)
        except Exception:
            valid = False
        ok = proc.returncode == 0 and out.exists() and valid
        quota, rate = _classify_quota(proc.stdout, proc.stderr)
        # 解析子脚本 --timing 摘要（若存在）
        api_ms = None
        for ln in (proc.stderr or "").splitlines():
            if ln.startswith("[timing] "):
                try: api_ms = json.loads(ln[9:]).get("api_ms")
                except Exception: pass
        return {"route": job["route"], "script": job["script"], "output": job["output"],
                "ok": ok, "n": _count_articles(out) if out.exists() else 0,
                "error": None if ok else (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-400:],
                "exit": proc.returncode, "elapsed_ms": elapsed,
                "api_ms": api_ms, "quota_stop": quota, "rate_limited": rate,
                "duplicate_of": job.get("duplicate_of")}
    except subprocess.TimeoutExpired:
        elapsed = int((time.perf_counter() - started) * 1000)
        return {"route": job["route"], "script": job["script"], "output": job["output"],
                "ok": False, "n": 0, "error": f"timeout {timeout}s", "exit": None,
                "elapsed_ms": elapsed, "api_ms": None, "quota_stop": False,
                "rate_limited": False, "duplicate_of": job.get("duplicate_of")}
    except Exception as exc:  # noqa: BLE001
        return {"route": job["route"], "script": job["script"], "output": job["output"],
                "ok": False, "n": 0, "error": f"{type(exc).__name__}: {exc}", "exit": None,
                "elapsed_ms": int((time.perf_counter() - started) * 1000), "api_ms": None,
                "quota_stop": False, "rate_limited": False, "duplicate_of": job.get("duplicate_of")}


def _finish_duplicates(jobs: list[dict], results_by_route: dict, run_dir: Path) -> None:
    """duplicate job 的产物复制自 first；不改网络调用量。"""
    for j in jobs:
        if "duplicate_of" not in j:
            continue
        src = results_by_route.get(j["duplicate_of"])
        dst = results_by_route.get(j["route"])
        if dst is None:
            dst = {"route": j["route"], "script": j["script"], "output": j["output"],
                   "ok": False, "n": 0, "error": "duplicate_not_resolved", "exit": None,
                   "elapsed_ms": 0, "api_ms": None, "quota_stop": False,
                   "rate_limited": False, "duplicate_of": j["duplicate_of"]}
            results_by_route[j["route"]] = dst
        if not src: continue
        if src.get("ok"):
            try:
                shutil.copyfile(run_dir / src["output"], run_dir / j["output"])
                dst["ok"] = True; dst["n"] = src.get("n", 0); dst["error"] = None
            except Exception as exc:
                dst["error"] = f"duplicate copy failed: {exc}"
        else:
            dst["ok"] = False; dst["error"] = f"duplicate of failed {j['duplicate_of']}"


def main() -> int:
    ap = argparse.ArgumentParser(description="并行执行多路检索 + 参数去重（trusted_search / deep_query）")
    ap.add_argument("--run", required=True, help="本次 run 目录（必须在 Skill 安装目录之外）")
    ap.add_argument("--plan", required=True, help="plan JSON（见脚本 docstring）")
    ap.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help="trusted_search 并发数（默认 3；上限 4）")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单个 job 的最大秒数（默认 900）")
    ap.add_argument("--dry-run", action="store_true", help="只校验/去重/打印计划，不发检索")
    args = ap.parse_args()

    try:
        from run_paths import resolve_run_dir, RunPathError
        run_dir = resolve_run_dir(args.run)
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr); return 2

    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        raw_jobs = plan.get("jobs") if isinstance(plan, dict) else plan
        if not isinstance(raw_jobs, list) or not raw_jobs:
            raise ValueError("plan.jobs 必须是非空数组")
    except Exception as exc:
        print(f"错误：plan 读取失败：{exc}", file=sys.stderr); return 2

    jobs, errors = _prep_jobs(raw_jobs, run_dir)
    if errors:
        print("错误：plan 校验失败：" + "；".join(errors), file=sys.stderr); return 2
    jobs_limit = max(1, min(MAX_JOBS, int(args.jobs or DEFAULT_JOBS)))

    if args.dry_run:
        out = {"dry_run": True, "jobs": [{"route": j["route"], "script": j["script"], "output": j["output"],
                                           "duplicate_of": j.get("duplicate_of"), "args": norm_args(j["args"])} for j in jobs],
               "jobs_limit": jobs_limit}
        print(json.dumps(out, ensure_ascii=False, indent=2)); return 0

    t0 = time.perf_counter()
    by_route: dict[str, dict] = {}
    quota_stop = False
    serial_fallback = False

    # ---- 1) trusted_search 并行（至多 jobs_limit；一旦见 quota 停发新 job；见限流降为 1 并发）----
    fast = [j for j in jobs if "duplicate_of" not in j and j["script"] == "trusted_search"]
    pending = list(fast)
    running: dict[futures.Future, dict] = {}
    with futures.ThreadPoolExecutor(max_workers=jobs_limit) as ex:
        while pending or running:
            while pending and len(running) < jobs_limit and not quota_stop:
                j = pending.pop(0); running[ex.submit(_run_one, j, run_dir, args.timeout)] = j
            if not running:
                break
            done, _ = futures.wait(list(running), return_when=futures.FIRST_COMPLETED)
            for fut in done:
                j = running.pop(fut); r = fut.result(); by_route[j["route"]] = r
                if r.get("quota_stop"):
                    quota_stop = True; pending.clear()
                elif r.get("rate_limited"):
                    serial_fallback = True; jobs_limit = 1
                # 失败一个不影响其它独立 job（除非 quota）
        if quota_stop:
            # 正在跑的无法硬取消；不再提交新 job
            pass

    # ---- 2) deep_query 默认不并发：严格串行 1 个接 1 个；quota 即停 ----
    if not quota_stop:
        for j in jobs:
            if "duplicate_of" in j or j["script"] != "deep_query":
                continue
            r = _run_one(j, run_dir, args.timeout); by_route[j["route"]] = r
            if r.get("quota_stop"):
                quota_stop = True; break

    # ---- 3) duplicate 回填复制 ----
    _finish_duplicates(jobs, by_route, run_dir)

    results = []
    for j in jobs:
        r = by_route.get(j["route"])
        if r is None:
            r = {"route": j["route"], "script": j["script"], "output": j["output"], "ok": False,
                 "n": 0, "error": "not_run" + ("（quota 整批停）" if quota_stop else ""),
                 "exit": None, "elapsed_ms": 0, "api_ms": None, "quota_stop": False,
                 "rate_limited": False, "duplicate_of": j.get("duplicate_of")}
        # 保持约定字段在前：{route, ok, n, error}
        results.append({"route": r["route"], "ok": r["ok"], "n": r["n"], "error": r.get("error"),
                        **{k: v for k, v in r.items() if k not in ("route", "ok", "n", "error")}})
    summary = {
        "schema": "search_batch.v1", "run": str(run_dir), "jobs": len(jobs),
        "ok": all(r["ok"] for r in results), "quota_stop": quota_stop,
        "serial_fallback": serial_fallback, "jobs_limit": jobs_limit,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000), "results": results,
    }
    sp = run_dir / "search_batch_summary.json"
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"已保存批处理汇总：{sp}", file=sys.stderr)

    if quota_stop:
        return 2
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
