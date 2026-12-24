#!/usr/bin/env python3
"""2026-12-24 性能工具：--timing / search_batch / search_and_check 的离线（local mock）回归。"""
import json, os, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
passes = fails = 0


def ok(name, cond, detail=""):
    global passes, fails
    if cond: passes += 1; print(f"  ok   {name}")
    else: fails += 1; print(f"  FAIL {name} {detail}")


class H(BaseHTTPRequestHandler):
    calls = 0
    inflight = 0
    max_inflight = 0
    lock = threading.Lock()
    delay = 0.2

    def log_message(self, *a): pass

    def do_POST(self):
        with H.lock:
            H.calls += 1; H.inflight += 1; H.max_inflight = max(H.max_inflight, H.inflight)
        try:
            n = int(self.headers.get("Content-Length") or 0); self.rfile.read(n)
            time.sleep(H.delay)
            body = {"tid": "mock-tid", "ret": 0, "content": {"code": 200, "data": {
                "文章数量": 1,
                "检索文章": [{"文章标题": "合成测试政策通知", "源网址": "https://example.gov.cn/a",
                            "办理地域": "北京市", "数据源": "北京市人民政府", "发布日期": "2026年01月01日",
                            "段落": [{"内容": "合成测试条件与办理材料要求说明，可用于本地回归。"}]}],
            }}}
            raw = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        finally:
            with H.lock: H.inflight -= 1


def env():
    e = os.environ.copy()
    e.update({"DKNOWC_API_KEY": "sk-localmock", "DKNOWC_INPUT_CAPTURE": "0",
              "DKNOWC_TRUSTED_SEARCH_ENDPOINT": f"http://127.0.0.1:{H.port}/mock",
              "DKNOWC_UPDATE_CHECK": "0", "PYTHONDONTWRITEBYTECODE": "1"})
    return e


def main():
    global server
    server = ThreadingHTTPServer(("127.0.0.1", 0), H); H.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp(prefix="perftest_"))
    try:
        print("== --timing 直跑 ==")
        run = tmp / "run_direct"
        p = subprocess.run([sys.executable, str(SCRIPTS / "trusted_search.py"), "synthetic alpha query",
                            "--json-only", "--run", str(run), "--output", "one.json", "--timing"],
                           capture_output=True, text=True, env=env())
        ok("trusted_search --timing exit0", p.returncode == 0, p.stderr[-200:])
        tl = [l for l in p.stderr.splitlines() if l.startswith("[timing] ")]
        ok("stderr 有 [timing] 一行", len(tl) == 1, p.stderr[-200:])
        tj = json.loads(tl[0][9:]) if tl else {}
        ok("timing 字段含 elapsed/api/n/n", all(k in tj for k in ("elapsed_ms", "api_ms", "n", "route")), tj)
        ok("落盘 JSON 可解析", json.loads((run / "one.json").read_text(encoding="utf-8"))["ret"] == 0)

        print("== search_batch：并发 + 去重 + summary ==")
        H.calls = 0; H.max_inflight = 0
        sb_run = tmp / "run_batch"
        plan = {"jobs": [
            {"route": "a", "script": "trusted_search", "output": "a.json",
             "args": ["synthetic alpha query", "--search-type", "policy"]},
            {"route": "b", "script": "trusted_search", "output": "b.json",
             "args": ["synthetic beta query", "--search-type", "policy"]},
            {"route": "a_dup", "script": "trusted_search", "output": "a_dup.json",
             "args": ["synthetic alpha query", "--search-type", "policy"]},
        ]}
        pp = tmp / "plan.json"; pp.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        p = subprocess.run([sys.executable, str(SCRIPTS / "search_batch.py"), "--run", str(sb_run),
                            "--plan", str(pp), "--jobs", "2"], capture_output=True, text=True, env=env())
        ok("search_batch exit0", p.returncode == 0, p.stderr[-300:])
        ok("去重后只发 2 次 HTTP（非 3）", H.calls == 2, H.calls)
        ok("并发可见 2 个 inflight", H.max_inflight >= 2, H.max_inflight)
        sm = json.loads((sb_run / "search_batch_summary.json").read_text(encoding="utf-8"))
        ok("summary results=3 / ok", len(sm["results"]) == 3 and sm["ok"] is True)
        ok("每条有 route/ok/n/error", all(k in r for r in sm["results"] for k in ("route", "ok", "n", "error")))
        dup = [r for r in sm["results"] if r["route"] == "a_dup"][0]
        ok("duplicate_of=a 且产物复制", dup.get("duplicate_of") == "a" and (sb_run / "a_dup.json").exists())
        ok("summary 有 api_ms（非 duplicate）", all(r.get("api_ms") is not None for r in sm["results"] if not r.get("duplicate_of")))

        print("== search_and_check：一次调用产出检索+要素自检 ==")
        H.calls = 0
        sa_run = tmp / "run_sac"
        p = subprocess.run([sys.executable, str(SCRIPTS / "search_and_check.py"), "北京市公积金提取条件",
                            "--run", str(sa_run), "--output", "q.json", "--search-type", "policy"],
                           capture_output=True, text=True, env=env())
        ok("search_and_check exit0", p.returncode == 0, p.stderr[-300:])
        try:
            comb = json.loads(p.stdout)
        except Exception:
            comb = {}
        ok("stdout 有 search + check 两段", isinstance(comb.get("search"), dict) and isinstance(comb.get("check"), dict), p.stdout[:200])
        ok("check_output 已写", comb.get("check_output") and Path(comb["check_output"]).exists())
        ok("只打 1 次 HTTP", H.calls == 1, H.calls)

        print("== 错误分类（quota vs rate-limit）与 plan 校验 ==")
        sys.path.insert(0, str(SCRIPTS)); import search_batch as sb
        ok("quota_exhausted → quota", sb._classify_quota('{"quota_exhausted": true, "status_code": 429}', "")[0] is True)
        ok("非 quota 429 → rate_limited", sb._classify_quota("HTTP 429 繁忙 限流", "")[1] is True)
        bad = {"jobs": [{"script": "trusted_search", "output": "x.json", "args": ["q", "--output", "x.json"]}]}
        _, errs = sb._prep_jobs(bad["jobs"], tmp)
        ok("args 含 --output 被拒", bool(errs), errs)

        print("== finalize_report help ==")
        p = subprocess.run([sys.executable, str(SCRIPTS / "finalize_report.py"), "--help"], capture_output=True, text=True)
        ok("finalize_report --help ok", p.returncode == 0 and "--html-output" in p.stdout)
    finally:
        server.shutdown()
    print(f"\n结果：{passes} 通过，{fails} 失败")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
