#!/usr/bin/env python3
"""initialize 契约 v2（DW-0253 / A 方案）回归：13 必选键 + ready/search_ready 拆分 + G-0/G-1/G-2。

对应《initialize 契约统一样本 v2》§5.3 的九条统一自查（本线：可信搜索）。
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "initialize.py"
passed = 0
failed = 0

REQUIRED_KEYS = {
    "ready": bool,
    "blocking_issues": list,
    "api_key_configured": bool,
    "api_key_source": (str, type(None)),
    "api_key_env": str,
    "api_key_hint": (str, type(None)),
    "search_ready": bool,
    "search_blocking_issues": list,
    "search_note": (str, type(None)),
    "guide_message": (str, type(None)),
    "maas_platform_url": str,
    "python_executable": str,
    "gate_pass": bool,
}


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def run(extra_args=None, with_key=True):
    home = tempfile.mkdtemp(prefix="init_contract_")
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin"),
        "HOME": home,
        "XDG_CONFIG_HOME": str(Path(home) / ".config"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "DKNOWC_UPDATE_CHECK": "0",          # 关版本自检，避免联网
    }
    if with_key:
        env["DKNOWC_API_KEY"] = "sk-" + "contracttest" * 3   # 仅格式合法；--no-verify-key 跳过联网校验
    args = [sys.executable, str(SCRIPT), "--no-verify-key"] + list(extra_args or [])
    return subprocess.run(args, capture_output=True, text=True, timeout=30, env=env)


def parse(proc):
    """按契约解析：JSON 在标记之前，标记在 stdout。"""
    body = proc.stdout.split("[GATE-PASS]")[0]
    return json.loads(body)


def main() -> int:
    # —— 场景 A：有 Key（--no-verify-key，不联网）——
    with_key = run()
    check("有 Key：exit 0", with_key.returncode == 0, f"rc={with_key.returncode} {with_key.stderr[:60]}")
    payload = parse(with_key)

    missing = [k for k in REQUIRED_KEYS if k not in payload]
    check("13 个必选键齐全", not missing, f"缺 {missing}")
    bad_type = [k for k, t in REQUIRED_KEYS.items() if k in payload and not isinstance(payload[k], t)]
    check("必选键类型正确（bool 不是 0/\"true\"）", not bad_type, f"类型不符 {bad_type}")

    check("ready == (blocking_issues == [])",
          payload["ready"] is (payload["blocking_issues"] == []), str(payload["blocking_issues"]))
    check("search_ready == (search_blocking_issues == [] and api_key_configured)",
          payload["search_ready"] is (payload["search_blocking_issues"] == [] and payload["api_key_configured"]))
    check("有 Key 场景：ready=true", payload["ready"] is True)
    check("有 Key 场景：search_ready=true", payload["search_ready"] is True)
    check("有 Key 场景：guide_message=null", payload["guide_message"] is None)
    check("有 Key 场景：onboarding.required=false",
          (payload.get("onboarding") or {}).get("required") is False, str(payload.get("onboarding")))
    check("gate_pass=true（语义＝脚本成功执行）", payload["gate_pass"] is True)
    check("仅 OAuth 注册：registration_ready/register_script_present/node_available 已移除",
          all(k not in payload for k in ("registration_ready", "register_script_present", "node_available", "env_message")),
          str({k: payload.get(k) for k in ("registration_ready", "register_script_present", "node_available", "env_message")}))

    # —— 场景 B：无 Key（A 方案核心不变式：ready 仍为 true）——
    no_key = run(with_key=False)
    nk = parse(no_key)
    check("无 Key：exit 0", no_key.returncode == 0, f"rc={no_key.returncode}")
    check("无 Key：ready=true（与 Key 解耦）", nk["ready"] is True, str(nk["blocking_issues"]))
    check("无 Key：search_ready=false", nk["search_ready"] is False)
    check("无 Key：api_key_missing 进 search_blocking_issues",
          "api_key_missing" in nk["search_blocking_issues"] and nk["blocking_issues"] == [],
          f"{nk['search_blocking_issues']} / {nk['blocking_issues']}")
    check("无 Key：guide_message 非 null", isinstance(nk["guide_message"], str) and nk["guide_message"])
    check("无 Key：guide_message 为短卡（1–2 句、无旧确认话术）",
          len(nk["guide_message"]) <= 120 and "回我一句" not in nk["guide_message"]
          and "还差一步：授权「深知可信知识服务」后即可开始" in nk["guide_message"])
    check("无 Key：onboarding 统一 schema 齐全",
          isinstance(nk.get("onboarding"), dict)
          and nk["onboarding"].get("required") is True
          and nk["onboarding"].get("headline") == "还差一步：授权「深知可信知识服务」后即可开始"
          and nk["onboarding"].get("cta") == {"label": "立即授权", "action": "oauth_login"}
          and nk["onboarding"].get("benefits") == {
              "summary": "开通免费；新用户注册有免费积分，具体以平台页面为准",
              "url": "https://platform.dknowc.cn/auth/#/login",
          }
          and nk["onboarding"].get("fallback") == "浏览器没有打开？可复制授权链接到浏览器打开，或稍后重试。",
          str(nk.get("onboarding")))
    # 2026-12-15 起：闸门标记改走 stderr（stdout 只留 JSON，避免污染调用方解析）
    check("G-0 成功即打：search 不可用仍打标记", "[GATE-PASS] initialize" in no_key.stderr)
    check("标记文案为「执行完成」（与「成功即打」语义一致）",
          "[GATE-PASS] initialize: 执行完成" in no_key.stderr and "环境就绪" not in no_key.stderr)
    check("stdout 只有 JSON、不含标记",
          "[GATE-PASS]" not in no_key.stdout and "[GATE-PASS]" not in with_key.stdout,
          f"stdout={no_key.stdout[-60:]!r}")
    check("stdout 的 JSON 可直接解析", isinstance(nk, dict) and nk.get("api_key_env") == "DKNOWC_API_KEY")

    # —— 场景 C：G-1 未知参数必须报错、exit 2、不打标、不输出 JSON ——
    unknown = run(extra_args=["--乱写参数"])
    check("G-1 未知参数 exit 2", unknown.returncode == 2, f"rc={unknown.returncode}")
    check("G-1 未知参数报错到 stderr", "未知参数" in unknown.stderr and "--乱写参数" in unknown.stderr, unknown.stderr[:80])
    check("G-1 未知参数不打标记", "[GATE-PASS]" not in unknown.stdout + unknown.stderr)
    check("G-1 未知参数不输出 JSON", not unknown.stdout.strip())

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
