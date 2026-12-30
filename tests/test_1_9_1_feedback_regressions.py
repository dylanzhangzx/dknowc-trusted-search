#!/usr/bin/env python3
"""1.9.1 反馈群回归：DW-0604 / DW-0607 / DW-0624 / DW-0625（不触网、不起真实浏览器）。"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import deliver_outputs as dv  # noqa: E402
import initialize as ini  # noqa: E402
import oauth  # noqa: E402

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


class FakeResp:
    def __init__(self, data):
        self._b = json.dumps(data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


def main():
    print("== DW-0604：<工作区>/runs/<子目录> 自动上移工作区根 ==")
    with tempfile.TemporaryDirectory(prefix="dw0604_") as td:
        ws = Path(td) / "ws"
        sub = ws / "runs" / "20261230-1" / "sub"
        sub.mkdir(parents=True)
        check("helper 返回工作区根", dv.workspace_root_from_run_dir(sub) == ws.resolve(), str(dv.workspace_root_from_run_dir(sub)))
        check("普通目录不误判", dv.workspace_root_from_run_dir(Path(td)) is None)
        old_cwd = os.getcwd()
        saved = {k: os.environ.pop(k, None) for k in dv.WORKSPACE_ENV_VARS}
        try:
            os.chdir(sub)
            dest, host, source, need, cand = dv.detect_dest(None, "unknown")
            check("detect_dest 交付到工作区根", Path(dest) == ws.resolve(), str(dest))
            check("DW-0604 source=cwd-workspace-root", source == "cwd-workspace-root", source)
        finally:
            os.chdir(old_cwd)
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

    print("== DW-0607：版本自检用现行 slug/downloadName（兼容旧 -maas 别名） ==")
    check("新 slug 常量为 dknowc-trusted-search", ini.UPDATE_TARGET_SLUG == "dknowc-trusted-search", ini.UPDATE_TARGET_SLUG)
    check("新 downloadName 为 dknowc-trusted-search.zip", ini.UPDATE_DOWNLOAD_NAME == "dknowc-trusted-search.zip", ini.UPDATE_DOWNLOAD_NAME)
    entry = {"slug": "dknowc-trusted-search", "canonicalSlug": "dknowc-trusted-search",
             "version": "1.9.0", "available": True,
             "downloadName": "dknowc-trusted-search.zip",
             "downloadUrl": "https://down.dknowc.cn/upload/maas/skills/trusted-search/x/dknowc-trusted-search.zip"}
    orig = ini.urllib.request.urlopen
    try:
        ini.urllib.request.urlopen = lambda *a, **k: FakeResp({"code": 200, "data": [entry]})
        got = ini._fetch_catalog_entry()
        check("_fetch_catalog_entry 命中新 slug", got is not None and got.get("version") == "1.9.0", str(got))
        check("_catalog_entry_is_safe 接受新名", ini._catalog_entry_is_safe("1.9.0", entry["downloadUrl"], entry["downloadName"]) is True)
        check("_catalog_entry_is_safe 兼容旧 -maas 别名", ini._catalog_entry_is_safe("1.9.0", entry["downloadUrl"], "dknowc-trusted-search-maas.zip") is True)
        check("_catalog_entry_is_safe 拒绝陌生名", ini._catalog_entry_is_safe("1.9.0", entry["downloadUrl"], "evil.zip") is False)
    finally:
        ini.urllib.request.urlopen = orig

    print("== DW-0624：OAuth 授权超时提示：需重新登录 + 旧链接失效 ==")
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    old_open = oauth.webbrowser.open
    with tempfile.TemporaryDirectory(prefix="dw0624_") as td:
        os.environ["XDG_CONFIG_HOME"] = td
        oauth.webbrowser.open = lambda url: True
        try:
            msg = ""
            import contextlib
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    oauth.login(open_browser=True, timeout=0.05)
            except TimeoutError as exc:
                msg = str(exc)
            check("超时文案含重新发起登录", "重新发起登录" in msg, msg[:200])
            check("超时文案含旧授权链接已失效", "旧授权链接已失效" in msg, msg[:200])
            check("超时文案只引导 OAuth、不含旧注册回退",
                  "OAuth 未完成" in msg and "无法使用浏览器" in msg and "手机号" not in msg and "API Key" not in msg,
                  msg[:200])
        finally:
            oauth.webbrowser.open = old_open
            if old_xdg is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old_xdg

    print("== DW-0625：--run/--output help 说明 stdout 与 HTML 装配流程 ==")
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "trusted_search.py"), "--help"],
                       capture_output=True, text=True, timeout=30)
    out = (p.stdout or "") + (p.stderr or "")
    check("help 成功返回", p.returncode == 0)
    check("help 说明 --run 不落盘", "不在 run 目录落盘" in out, out[:200])
    check("help 指向 build_trace_input → render_gate 完整 HTML 流程",
          "build_trace_input → render_gate" in out, out[:200])

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
