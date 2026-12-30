#!/usr/bin/env python3
"""首次实际检索 OAuth 自动授权编排（方案二，2026-12-30）。

流程：initialize → 短授权卡 → oauth.py login（仅 --auto-login）→ 复检。
- 能力咨询：不带 --auto-login；只返回授权卡，不启动浏览器。
- 首次实际检索：Agent 先展示短授权卡，同一回合运行 `--auto-login --json`。
- 已授权：state=ready，不弹卡、不弹浏览器。
- 取消/超时/失败：不阻断、exit 0；本会话后续 --auto-login 不反复自动弹，返回重试命令。
- `--json` 时最后一行是可解析 JSON，state ∈ ready / needs_auth / authorizing / authorized。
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

import initialize as init_mod  # noqa: E402
import oauth  # noqa: E402

LOGIN_URL = init_mod.MAAS_PLATFORM_URL
RETRY_COMMAND = "python3 scripts/oauth.py login"
SUPPRESSION_FILE = "bootstrap_state.json"
SUPPRESSION_TTL_SECONDS = 15 * 60


def _config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "dknowc"


def _suppression_path() -> Path:
    return _config_dir() / SUPPRESSION_FILE


def _session_id() -> str:
    for name in ("DKNOWC_CONVERSATION_ID", "DSH_SESSION_ID", "CODEBUDDY_SESSION_ID", "DKNOWC_SESSION_ID"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _load_suppression() -> dict:
    try:
        data = json.loads(_suppression_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _mark_failed(reason: str) -> None:
    """记录本会话一次失败的自动授权；同一会话不再反复自动弹浏览器。"""
    try:
        d = _config_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        path = _suppression_path()
        path.write_text(json.dumps({
            "conversation_id": _session_id(),
            "failed_at": int(time.time()),
            "reason": str(reason or "oauth_failed"),
        }, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        pass


def _clear_suppression() -> None:
    try:
        _suppression_path().unlink(missing_ok=True)
    except Exception:
        pass


def _is_suppressed() -> bool:
    rec = _load_suppression()
    if not rec:
        return False
    sid = _session_id()
    if sid:
        return rec.get("conversation_id") == sid
    # 宿主未注入会话标识时，仅短时抑制，避免跨会话长期阻断自动授权。
    try:
        return (not rec.get("conversation_id")
                and time.time() - float(rec.get("failed_at") or 0) < SUPPRESSION_TTL_SECONDS)
    except Exception:
        return False


def _initialize_status() -> dict:
    proc = subprocess.run(
        [sys.executable, str(HERE / "initialize.py")],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"initialize.py 退出 {proc.returncode}: {proc.stderr[:200]}")
    text = proc.stdout
    if "[GATE-PASS]" in text:
        text = text.split("[GATE-PASS]", 1)[0]
    return json.loads(text)


def _card(status: dict) -> dict:
    card = status.get("onboarding")
    if isinstance(card, dict) and all(k in card for k in ("required", "headline", "cta", "benefits", "fallback")):
        return card
    return init_mod.build_onboarding(not bool(status.get("search_ready") and status.get("api_key_configured")))


def _result(state: str, status: dict, card: dict, **extra) -> dict:
    out = {
        "state": state,
        "ready": bool(status.get("ready")),
        "auth_mode": status.get("auth_mode"),
        "search_ready": bool(status.get("search_ready")),
        "api_key_configured": bool(status.get("api_key_configured")),
        "api_key_source": status.get("api_key_source"),
        "update": status.get("update"),
        "guide_message": status.get("guide_message"),
        "onboarding": card,
        "auto_login_attempted": False,
        "auto_login_suppressed": False,
        "retry_command": RETRY_COMMAND,
        "retry_url": LOGIN_URL,
        "reason": None,
        "error": None,
    }
    out.update(extra)
    return out


def _emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), flush=True)


def _print_card(card: dict) -> None:
    headline = str(card.get("headline") or "").strip()
    benefits = card.get("benefits") if isinstance(card.get("benefits"), dict) else {}
    fallback = str(card.get("fallback") or "").strip()
    parts = [p for p in (headline, str(benefits.get("summary") or "").strip(), fallback) if p]
    if parts:
        print(" ｜ ".join(parts), flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="深知可信知识服务 OAuth 首次自动授权编排")
    ap.add_argument("--auto-login", action="store_true", help="实际检索需要授权时，同轮自动拉起 OAuth（能力咨询不要传）")
    ap.add_argument("--json", action="store_true", help="状态行/最后一行输出 JSON")
    ap.add_argument("--timeout", type=float, default=getattr(oauth, "TIMEOUT", 300), help="OAuth 浏览器授权等待秒数")
    args = ap.parse_args(argv)

    try:
        status = _initialize_status()
    except Exception as exc:
        card = init_mod.build_onboarding(True)
        _emit(_result("needs_auth", {}, card, reason="initialize_failed", error=str(exc)[:300]))
        return 0

    card = _card(status)
    ready = bool(status.get("search_ready") and status.get("api_key_configured"))

    if ready:
        _clear_suppression()
        _emit(_result("ready", status, card, auto_login_attempted=False))
        return 0

    if not args.auto_login:
        # 能力咨询/仅展示授权卡：绝不打开浏览器。
        _emit(_result("needs_auth", status, card, reason="auth_required", auto_login_attempted=False))
        return 0

    if _is_suppressed():
        _emit(_result(
            "needs_auth", status, card, reason="auto_login_suppressed",
            auto_login_attempted=False, auto_login_suppressed=True,
        ))
        return 0

    if args.json:
        _emit(_result("authorizing", status, card, auto_login_attempted=True, reason="oauth_login_started"))
    else:
        _print_card(card)

    failure_reason = None
    failure_error = None
    try:
        oauth.login(open_browser=True, timeout=args.timeout)
    except oauth.OAuthDenied as exc:
        failure_reason, failure_error = "access_denied", str(exc)
    except TimeoutError as exc:
        failure_reason, failure_error = "timeout", str(exc)
    except KeyboardInterrupt:
        failure_reason, failure_error = "cancelled", "用户中断"
    except Exception as exc:  # noqa: BLE001
        failure_reason, failure_error = "oauth_failed", str(exc)

    if failure_reason is None:
        try:
            after = _initialize_status()
        except Exception as exc:
            failure_reason, failure_error = "recheck_failed", str(exc)
        else:
            if after.get("search_ready") and after.get("api_key_configured"):
                _clear_suppression()
                _emit(_result(
                    "authorized", after, _card(after),
                    auto_login_attempted=True, retry_command=RETRY_COMMAND,
                ))
                return 0
            failure_reason, failure_error = "auth_not_ready", "OAuth 已完成但检索尚未就绪"
            status = after

    # 取消/超时/失败：不阻断、exit 0；记录本会话抑制，后续不再自动弹。
    _mark_failed(failure_reason or "oauth_failed")
    _emit(_result(
        "needs_auth", status, card, reason=failure_reason or "oauth_failed",
        error=(failure_error or "")[:400],
        auto_login_attempted=True, auto_login_suppressed=True,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
