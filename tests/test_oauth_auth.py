#!/usr/bin/env python3
"""1.8.15 · OAuth 正式接入（固定 Client + 动态 loopback + PKCE + auth 分流）回归。

覆盖：authorize URL 参数 / 动态 redirect_uri 一致性 / attribution 编码 /
新用户 none→oauth / 老用户 api_key 回退不删 Key / 已有 oauth 复用 / 取消授权 /
无浏览器不阻塞 / 双进程并发刷新（只 refresh 一次） / --auth-mode 优先级。
全部走本机 fake OAuth server（不起真实浏览器、不碰真实 oauth.json/api_key）。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import oauth  # noqa: E402
import auth  # noqa: E402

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


class FakeOAuth:
    """极简 OAuth server：/maas/oauth/token 支持 authorization_code / refresh_token。"""

    def __init__(self):
        self.auth_queries = []
        self.forms = []
        self.refresh_calls = 0
        self.refresh_token = "rt-old"
        self.access_token = "at-old"
        self.refresh_delay = 0.0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                ln = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(ln).decode("utf-8", "replace")
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                outer.forms.append(form)
                if self.path.endswith("/oauth/token"):
                    if form.get("grant_type") == "refresh_token":
                        outer.refresh_calls += 1
                        if outer.refresh_delay:
                            time.sleep(outer.refresh_delay)
                        if form.get("refresh_token") != outer.refresh_token:
                            self.send_response(400); self.send_header("Content-Type", "application/json"); self.end_headers()
                            self.wfile.write(json.dumps({"error": "invalid_grant"}).encode()); return
                        outer.access_token = f"at-new-{outer.refresh_calls}"
                        outer.refresh_token = f"rt-new-{outer.refresh_calls}"
                        data = {"access_token": outer.access_token, "refresh_token": outer.refresh_token,
                                "expires_in": 3600, "token_type": "Bearer", "scope": "maas.invoke"}
                    elif form.get("grant_type") == "authorization_code":
                        data = {"access_token": "at-code", "refresh_token": "rt-code",
                                "expires_in": 3600, "token_type": "Bearer", "scope": "maas.invoke"}
                    else:
                        self.send_response(400); self.end_headers(); return
                    body = json.dumps(data).encode()
                    self.send_response(200); self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                else:
                    self.send_response(404); self.end_headers()

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}/maas"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown(); self.server.server_close()


def env_for(xdg: str, fake: FakeOAuth | None = None, **extra):
    e = dict(os.environ)
    e["XDG_CONFIG_HOME"] = xdg
    e["HOME"] = str(Path(xdg).parent)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["DKNOWC_UPDATE_CHECK"] = "0"
    e.pop("DKNOWC_API_KEY", None)
    e.pop("DKNOWC_AUTH_MODE", None)
    e.pop("DKNOWC_OAUTH_BASE", None)
    if fake:
        e["DKNOWC_OAUTH_BASE"] = fake.base
    e.update(extra)
    return e


def run_init(env):
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "initialize.py"), "--no-verify-key"],
                       capture_output=True, text=True, timeout=30, env=env)
    try:
        return p, json.loads(p.stdout.split("[GATE-PASS]")[0])
    except Exception:
        return p, {"_raw": p.stdout, "_err": p.stderr}


def callback_opener(calls, error=None, code="code-123"):
    """返回一个假 webbrowser.open：读取 authorize URL、校验参数 → 调 loopback 回调。"""
    def fake_open(url):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
        calls.append(q)
        def hit():
            time.sleep(0.05)
            cb = q["redirect_uri"] + "?" + urllib.parse.urlencode(
                {"state": q["state"], **({"error": error} if error else {"code": code})})
            try:
                urllib.request.urlopen(cb, timeout=5).read()
            except Exception:
                pass
        threading.Thread(target=hit, daemon=True).start()
        return True
    return fake_open


def main():
    old_environ = dict(os.environ)
    old_open = oauth.webbrowser.open
    fake = FakeOAuth()
    tmp = tempfile.TemporaryDirectory(prefix="oauth_test_")
    xdg = str(Path(tmp.name) / "xdg")
    os.environ["XDG_CONFIG_HOME"] = xdg
    os.environ["HOME"] = tmp.name

    try:
        print("== 1) authorize URL / PKCE / attribution 编码 ==")
        verifier, challenge = oauth._pkce_pair()
        check("PKCE verifier 43-128 位", 43 <= len(verifier) <= 128, str(len(verifier)))
        import hashlib, base64
        want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        check("S256 challenge 正确", challenge == want)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(
            oauth.build_authorize_url("http://127.0.0.1:43210/callback", "st-1", challenge,
                                      "kind=skill;agentSource=dknowc-trusted-search;version=1.8.15;channel=skillhub"))
            .query)
        check("client_id=dknowc-skill-oauth", q.get("client_id") == ["dknowc-skill-oauth"])
        check("scope 只 maas.invoke", q.get("scope") == ["maas.invoke"])
        check("code_challenge_method=S256", q.get("code_challenge_method") == ["S256"])
        check("redirect_uri 原样", q.get("redirect_uri") == ["http://127.0.0.1:43210/callback"])
        check("resource 显式带", q.get("resource") == ["https://mcp.dknowc.cn"])
        check("attribution URL 编码且解码后一致",
              q.get("attribution") == ["kind=skill;agentSource=dknowc-trusted-search;version=1.8.15;channel=skillhub"])
        check("无 client_secret 参数", "client_secret" not in q)
        flat = oauth.build_authorize_url("http://127.0.0.1:43210/callback", "st-1", challenge, "a=1;b=2")
        check("attribution 已 URL 编码（;; 不出现在 query）", "attribution=a%3D1%3Bb%3D2" in flat)

        print("== 2) 新用户：无凭证 → guide；OAuth login → auth_mode=oauth ==")
        e = env_for(xdg, fake)
        os.environ.clear(); os.environ.update(e)
        p, j = run_init(e)
        check("初始 initialize auth_mode=none", j.get("auth_mode") == "none", str(j.get("auth_mode")))
        check("初始 search_ready=False", j.get("search_ready") is False)
        check("guide 用新名称 + 先说明后请确认", "深知可信知识服务" in (j.get("guide_message") or "") and "回我一句「好」" in (j.get("guide_message") or "") and "oauth.py login" not in (j.get("guide_message") or ""))
        check("resolve_auth(auto)=none", auth.resolve_auth("auto").mode == "none")

        calls = []
        oauth.webbrowser.open = callback_opener(calls)
        st = oauth.login(open_browser=True, timeout=20)
        check("login 后 oauth.json 存在", oauth.state_path().exists())
        check("oauth.json 权限 600", (oauth.state_path().stat().st_mode & 0o777) == 0o600)
        check("动态 loopback（非固定 18765）", ":" in calls[0]["redirect_uri"] and calls[0]["redirect_uri"].endswith("/callback"))
        rport = urllib.parse.urlparse(calls[0]["redirect_uri"]).port
        check("loopback 端口 1-65535", isinstance(rport, int) and 1 <= rport <= 65535)
        check("client_id 固定", calls[0].get("client_id") == "dknowc-skill-oauth")
        check("attribution 在 authorize 查询里", "attribution" in calls[0])
        form = fake.forms[-1]
        check("换票 form: grant_type=authorization_code", form.get("grant_type") == "authorization_code")
        check("换票 redirect_uri 与 authorize 完全一致", form.get("redirect_uri") == calls[0]["redirect_uri"])
        check("换票带 client_id 与 code_verifier", form.get("client_id") == "dknowc-skill-oauth" and "code_verifier" in form)
        check("换票无 client_secret", "client_secret" not in form)
        stt = json.loads(oauth.state_path().read_text())
        check("state client_id 固定", stt.get("client_id") == "dknowc-skill-oauth")
        check("state tokens 有 access/refresh", bool(stt.get("tokens", {}).get("access_token")) and bool(stt.get("tokens", {}).get("refresh_token")))

        p, j = run_init(e)
        check("OAuth 后 initialize auth_mode=oauth", j.get("auth_mode") == "oauth")
        check("OAuth 后 api_key_source=oauth", j.get("api_key_source") == "oauth")
        check("OAuth 后 search_ready=True", j.get("search_ready") is True)

        print("== 3) 老用户：api_key 回退，不删 Key；--auth-mode 优先级 ==")
        kdir = Path(xdg) / "dknowc"; kdir.mkdir(parents=True, exist_ok=True)
        kpath = kdir / "api_key"
        kpath.write_text("sk-" + "k" * 32, encoding="utf-8")
        before = kpath.read_bytes()
        # 已有 OAuth 登录态时 auto 优先 OAuth（已有统一登录/已登录）
        check("同时有 oauth+api_key：auto=oauth", auth.resolve_auth("auto").mode == "oauth")
        check("--auth-mode api-key 显式只走 key", auth.resolve_auth("api-key").mode == "api_key")
        # 断掉 oauth token 后：auto 回退旧 api_key
        oauth.logout()
        check("logout 后 oauth 登录态关闭", auth.resolve_auth("auto").mode == "api_key")
        check("logout 不动 api_key 字节", kpath.read_bytes() == before)
        p, j = run_init(e)
        check("老用户 initialize auth_mode=api_key", j.get("auth_mode") == "api_key")
        check("老用户 search_ready=True", j.get("search_ready") is True)
        check("老用户 api_key_source=key_file", j.get("api_key_source") == "key_file")
        # 环境变量优先于 oauth
        oauth.webbrowser.open = callback_opener([])
        oauth.login(open_browser=True, timeout=20)
        os.environ["DKNOWC_API_KEY"] = "sk-" + "e" * 32
        check("env DKNOWC_API_KEY 优先（auto=api_key）", auth.resolve_auth("auto").mode == "api_key" and auth.resolve_auth("auto").source == "environment")
        del os.environ["DKNOWC_API_KEY"]
        check("去 env 后 auto 回到 oauth", auth.resolve_auth("auto").mode == "oauth")
        oauth.logout()
        check("--auth-mode oauth 无 token 时 none", auth.resolve_auth("oauth").mode == "none")

        print("== 4) 取消授权 ==")
        old = oauth.load_state()
        calls2 = []
        oauth.webbrowser.open = callback_opener(calls2, error="access_denied")
        got = None
        try:
            oauth.login(open_browser=True, timeout=20)
        except oauth.OAuthDenied as exc:
            got = str(exc)
        check("取消授权抛 OAuthDenied", got is not None and "access_denied" in got)
        check("取消后 oauth.json 未新增 tokens（仍无 token）", not (oauth.load_state().get("tokens") or {}).get("access_token"))
        check("取消后 api_key 仍在", kpath.exists() and kpath.read_bytes() == before)

        print("== 5) 无浏览器回退 ==")
        oauth.webbrowser.open = lambda url: False
        t0 = time.time()
        try:
            oauth.login(open_browser=True, timeout=0.3)
        except TimeoutError:
            pass
        check("无浏览器不阻塞（timeout 生效）", time.time() - t0 < 5)
        check("无浏览器时 auto 仍走 api_key 回退", auth.resolve_auth("auto").mode == "api_key")
        p, j = run_init(e)
        check("无浏览器 initialize 仍有 api_key 可用", j.get("search_ready") is True and j.get("auth_mode") == "api_key")

        print("== 6) 双进程并发刷新只 refresh 一次 ==")
        # 清掉 api_key 干扰；写入过期 access + 有效 refresh 的 state
        kpath.unlink()
        dead = {"schema_version": 2, "client_id": oauth.CLIENT_ID, "resource": oauth.RESOURCE,
                "scope": oauth.SCOPE, "issuer": fake.base,
                "authorization_endpoint": fake.base + "/oauth/authorize", "token_endpoint": fake.base + "/oauth/token",
                "tokens": {"access_token": "at-old", "refresh_token": "rt-old", "expires_at": 1,
                           "obtained_at": 1, "token_type": "Bearer"}}
        oauth.save_state(dead)
        fake.refresh_calls = 0
        fake.refresh_delay = 0.25
        fake.refresh_token = "rt-old"
        ce = env_for(xdg, fake)
        code = ("import sys; sys.path.insert(0, %r); import oauth; print(oauth.ensure_token() or '')" % str(ROOT / "scripts"))
        p1 = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ce)
        p2 = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ce)
        o1, e1 = p1.communicate(timeout=30); o2, e2 = p2.communicate(timeout=30)
        check("两个进程都拿到新 access", o1.strip() == "at-new-1" and o2.strip() == "at-new-1", f"{o1!r}/{o2!r}")
        check("token endpoint 只被调 1 次（refresh_calls==1）", fake.refresh_calls == 1, str(fake.refresh_calls))
        stt = json.loads(oauth.state_path().read_text())
        check("刷新后 refresh_token 已轮换落盘", stt.get("tokens", {}).get("refresh_token") == "rt-new-1")
        check("oauth.json 仍 600 且 JSON 完整", (oauth.state_path().stat().st_mode & 0o777) == 0o600)

    finally:
        oauth.webbrowser.open = old_open
        os.environ.clear(); os.environ.update(old_environ)
        fake.stop(); tmp.cleanup()

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
