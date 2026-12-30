#!/usr/bin/env python3
"""方案二：bootstrap.py 状态机（ready/needs_auth/authorizing/authorized）与失败抑制回归。"""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bootstrap  # noqa: E402
import oauth  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def status(ready=False):
    card = bootstrap.init_mod.build_onboarding(not ready)
    guide = bootstrap.init_mod.SHORT_GUIDE_MESSAGE if not ready else None
    return {
        "ready": True, "auth_mode": "oauth" if ready else "none",
        "search_ready": ready, "api_key_configured": ready,
        "api_key_source": "oauth" if ready else None,
        "onboarding": card, "guide_message": guide,
        "update": {"checked": False, "update_available": False},
    }


class Env:
    def __init__(self, xdg, session="sess-A"):
        self.xdg = xdg
        self.session = session
        self.old = dict(os.environ)

    def __enter__(self):
        os.environ.clear(); os.environ.update(self.old)
        os.environ["XDG_CONFIG_HOME"] = self.xdg
        os.environ["HOME"] = str(Path(self.xdg).parent)
        os.environ["DSH_SESSION_ID"] = self.session
        os.environ.pop("DKNOWC_CONVERSATION_ID", None)
        os.environ.pop("CODEBUDDY_SESSION_ID", None)
        return self

    def __exit__(self, *a):
        os.environ.clear(); os.environ.update(self.old)


def run(argv, init_fn, login_fn):
    old_init, old_login = bootstrap._initialize_status, oauth.login
    bootstrap._initialize_status = init_fn
    oauth.login = login_fn
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bootstrap.main(argv)
    finally:
        bootstrap._initialize_status, oauth.login = old_init, old_login
    lines = [ln for ln in out.getvalue().splitlines() if ln.strip()]
    obj = None
    for ln in reversed(lines):
        try:
            obj = json.loads(ln); break
        except Exception:
            continue
    return rc, obj, lines, err.getvalue()


def main():
    with tempfile.TemporaryDirectory(prefix="bootstrap_test_") as td:
        xdg = str(Path(td) / "xdg")

        print("== 1) 已授权：ready，不弹浏览器 ==")
        calls = []
        with Env(xdg):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: status(True), lambda **k: calls.append(k))
        check("ready exit0", rc == 0)
        check("ready state=ready", obj and obj.get("state") == "ready", str(obj))
        check("ready 不调用 login", calls == [])
        check("ready 不展示 required 卡", obj and obj["onboarding"]["required"] is False)

        print("== 2) 能力咨询（无 --auto-login）：只给授权卡、不弹浏览器 ==")
        calls = []
        with Env(xdg, "sess-consult"):
            rc, obj, lines, _ = run(["--json"], lambda: status(False), lambda **k: calls.append(k))
        check("能力咨询 exit0", rc == 0)
        check("能力咨询 state=needs_auth", obj and obj.get("state") == "needs_auth", str(obj))
        check("能力咨询不调用 login", calls == [])
        check("能力咨询返回 required 卡", obj and obj["onboarding"]["required"] is True)
        check("能力咨询 reason=auth_required", obj and obj.get("reason") == "auth_required")

        print("== 3) 首次实际检索 --auto-login：authorizing → authorized ==")
        calls = []
        seq = iter([status(False), status(True)])
        with Env(xdg, "sess-success"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: next(seq), lambda **k: calls.append(k))
        check("成功 auto exit0", rc == 0)
        check("先输出 authorizing 进度 JSON", len(lines) >= 2 and json.loads(lines[0]).get("state") == "authorizing", str(lines[:2]))
        check("最后一行 state=authorized", obj and obj.get("state") == "authorized", str(obj))
        check("成功只自动 login 一次", len(calls) == 1)
        check("成功后 onboarding.required=false", obj and obj["onboarding"]["required"] is False)

        print("== 4) 取消/超时：exit0、state=needs_auth、本会话抑制 ==")
        calls = []
        def timeout_login(**k):
            calls.append(k); raise TimeoutError("等待浏览器授权超时（0 秒）。OAuth 未完成")
        with Env(xdg, "sess-fail"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: status(False), timeout_login)
            check("timeout exit0", rc == 0)
            check("timeout state=needs_auth", obj and obj.get("state") == "needs_auth", str(obj))
            check("timeout reason=timeout", obj and obj.get("reason") == "timeout", str(obj))
            check("timeout auto_login_attempted=true", obj and obj.get("auto_login_attempted") is True)
            check("timeout auto_login_suppressed=true", obj and obj.get("auto_login_suppressed") is True)
            check("timeout 给 retry_command", obj and "oauth.py login" in str(obj.get("retry_command")))
            check("timeout 只尝试一次 login", len(calls) == 1)
            check("失败后写抑制记录", bootstrap._suppression_path().exists())
            # 同一会话第二次 --auto-login：不自动弹
            calls2 = []
            rc2, obj2, lines2, _ = run(["--json", "--auto-login"], lambda: status(False), lambda **k: calls2.append(k))
            check("同会话第二次 exit0", rc2 == 0)
            check("同会话第二次不调用 login", calls2 == [])
            check("同会话第二次 state=needs_auth suppressed", obj2 and obj2.get("state") == "needs_auth" and obj2.get("auto_login_suppressed") is True, str(obj2))
            check("同会话第二次 reason=auto_login_suppressed", obj2 and obj2.get("reason") == "auto_login_suppressed")

        print("== 5) 新会话允许重新自动授权；access_denied 不阻断 ==")
        calls3 = []
        seq2 = iter([status(False), status(True)])
        with Env(xdg, "sess-new"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: next(seq2), lambda **k: calls3.append(k))
        check("新会话 auto 成功", rc == 0 and obj and obj.get("state") == "authorized" and len(calls3) == 1, str(obj))
        calls4 = []
        def denied_login(**k):
            calls4.append(k); raise oauth.OAuthDenied("用户已取消授权（access_denied）")
        with Env(xdg, "sess-denied"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: status(False), denied_login)
        check("access_denied exit0", rc == 0)
        check("access_denied state=needs_auth", obj and obj.get("state") == "needs_auth")
        check("access_denied reason=access_denied", obj and obj.get("reason") == "access_denied", str(obj))
        check("access_denied 不阻塞", len(calls4) == 1)

        print("== 6) initialize 失败也不阻断（exit0 + needs_auth）==")
        def bad_init():
            raise RuntimeError("init failed for test")
        with Env(xdg, "sess-initfail"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], bad_init, lambda **k: None)
        check("initialize 失败 exit0", rc == 0)
        check("initialize 失败 state=needs_auth", obj and obj.get("state") == "needs_auth")
        check("initialize 失败 reason=initialize_failed", obj and obj.get("reason") == "initialize_failed")
        check("initialize 失败仍有 onboarding 字段", obj and all(k in obj.get("onboarding", {}) for k in ("required", "headline", "cta", "benefits", "fallback")))

        print("== 7) 失败记录权限 0600 ==")
        with Env(xdg, "sess-perm"):
            rc, obj, lines, _ = run(["--json", "--auto-login"], lambda: status(False), timeout_login)
            mode = bootstrap._suppression_path().stat().st_mode & 0o777
        check("bootstrap_state.json 0600", mode == 0o600, oct(mode))

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
