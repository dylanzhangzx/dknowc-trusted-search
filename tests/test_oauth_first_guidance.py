#!/usr/bin/env python3
"""方案二 / C9：OAuth-only 注册 + 短授权卡 + 首次实际检索自动授权编排。"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
passed = failed = 0
OLD_PHRASES = (
    "回我一句「好」", "回我一句好", "下一轮才 login", "下一轮",
    "禁止未说明就弹浏览器", "同一轮工具调用", "先只发说明", "先只给用户发一条可见说明",
    "等用户明确确认", "先说明 → 等用户明确确认 → 下一轮才 login",
)


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def main():
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    onboard = (ROOT / "reference" / "onboarding_scripts.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    oauth = (ROOT / "scripts" / "oauth.py").read_text(encoding="utf-8")
    init_src = (ROOT / "scripts" / "initialize.py").read_text(encoding="utf-8")
    ts = (ROOT / "scripts" / "trusted_search.py").read_text(encoding="utf-8")
    dq = (ROOT / "scripts" / "deep_query.py").read_text(encoding="utf-8")
    bootstrap_path = ROOT / "scripts" / "bootstrap.py"
    bootstrap = bootstrap_path.read_text(encoding="utf-8") if bootstrap_path.exists() else ""

    print("== OAuth-only：非 OAuth 注册入口/脚本已移除 ==")
    check("register_key.mjs 已删除", not (ROOT / "scripts" / "register_key.mjs").exists())
    for label, t in (("SKILL", skill), ("onboarding", onboard), ("README", readme)):
        check(f"{label} 不引用 register_key", "register_key" not in t)
        check(f"{label} 不引用 create_api_key", "create_api_key" not in t)
        check(f"{label} 不含 MCP 取 Key 回退", "MCP 取 Key" not in t and "MCP 回退" not in t)

    print("== 包内源码/主文档 0 处非 OAuth 注册话术 ==")
    # 注意：check_release.py / tests / README / CHANGE_log 不入公开包，不在此扫描范围。
    package_files = [ROOT / "SKILL.md", ROOT / "reference" / "onboarding_scripts.md"]
    for d in ("scripts", "config", "resources"):
        for p in (ROOT / d).rglob("*"):
            if p.is_file() and p.name != "check_release.py" and "__pycache__" not in p.parts:
                package_files.append(p)
    forbidden = ("手机号", "验证码", "短信", "SMS", "vcode", "register_key",
                 "create_api_key", "save-key", "注册通行码", "args.cmd == \"token\"",
                 "choices=[\"login\", \"status\", \"refresh\", \"logout\", \"token\"]")
    for p in package_files:
        try:
            t = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for tok in forbidden:
            check(f"{p.relative_to(ROOT)} 不含「{tok}」", tok not in t, f"命中 {tok}")

    print("== 方案二：自动授权 + 短授权卡 ==")
    check("bootstrap.py 存在", bootstrap_path.is_file())
    for state in ("ready", "needs_auth", "authorizing", "authorized"):
        check(f"bootstrap 含 state={state}", f'"{state}"' in bootstrap)
    check("bootstrap 支持 --auto-login", '"--auto-login"' in bootstrap)
    check("bootstrap 支持 --json", '"--json"' in bootstrap)
    check("bootstrap 含 retry_command", "retry_command" in bootstrap)
    check("bootstrap 含 auto_login_suppressed", "auto_login_suppressed" in bootstrap)
    check("bootstrap 调用 initialize.py", "initialize.py" in bootstrap)
    check("bootstrap 调用 oauth.login", "oauth.login" in bootstrap)

    check("SKILL 含首次实际检索自动授权", "首次实际检索自动授权" in skill)
    check("SKILL 含方案二", "方案二" in skill)
    check("SKILL 含 bootstrap --auto-login --json", "bootstrap.py --auto-login --json" in skill)
    check("SKILL 能力咨询只展示授权卡", "能力咨询只展示授权卡" in skill)
    check("SKILL 要求能力咨询不自动打开浏览器", "不得自动打开浏览器" in skill)
    check("SKILL 已授权不重复弹", "已授权不重复弹" in skill)
    check("SKILL 取消/超时后不反复弹", "取消/超时后本会话不反复自动弹" in skill)
    check("SKILL 授权卡字段齐全描述", "required, headline, cta, benefits, fallback" in skill)
    check("SKILL 含 exact headline", "还差一步：授权「深知可信知识服务」后即可开始" in skill)
    check("SKILL 含 exact benefits summary", "开通免费；新用户注册有免费积分，具体以平台页面为准" in skill)
    check("SKILL 含 benefits url", "https://platform.dknowc.cn/auth/#/login" in skill)
    check("SKILL 含 exact fallback", "浏览器没有打开？可复制授权链接到浏览器打开，或稍后重试。" in skill)

    check("onboarding 含统一 schema 字段", all(x in onboard for x in ("required", "headline", "cta", "benefits", "fallback")))
    check("onboarding 含 exact headline", "还差一步：授权「深知可信知识服务」后即可开始" in onboard)
    check("onboarding 含 cta", '"label": "立即授权"' in onboard and '"action": "oauth_login"' in onboard)
    check("onboarding 含 benefits summary", "开通免费；新用户注册有免费积分，具体以平台页面为准" in onboard)
    check("onboarding 含 benefits url", "https://platform.dknowc.cn/auth/#/login" in onboard)
    check("onboarding 含 exact fallback", "浏览器没有打开？可复制授权链接到浏览器打开，或稍后重试。" in onboard)
    check("onboarding 含能力咨询不自动弹", "不自动弹" in onboard and "能力咨询" in onboard)
    check("onboarding 含自动授权同回合", "同一回合" in onboard and "--auto-login --json" in onboard)
    check("onboarding 含取消/超时不反复弹", "本会话后续不再自动拉起 OAuth" in onboard)

    check("initialize 增加 build_onboarding", "def build_onboarding" in init_src)
    check("initialize 输出 onboarding", '"onboarding":' in init_src)
    check("initialize guide_message 短卡含 headline", "ONBOARDING_HEADLINE" in init_src)
    check("initialize guide_message 含 benefits summary", "开通免费；新用户注册有免费积分，具体以平台页面为准" in init_src)
    check("initialize 不再含旧确认话术", all(p not in init_src for p in OLD_PHRASES))
    check("README 写方案二", "方案二" in readme and "bootstrap.py --auto-login --json" in readme)
    check("README 写能力咨询只展示授权卡", "能力咨询只展示授权卡" in readme)

    print("== 旧确认式引导话术已清除（包内主文档/README）==")
    for label, t in (("SKILL", skill), ("onboarding", onboard), ("README", readme), ("initialize", init_src)):
        for phrase in OLD_PHRASES:
            check(f"{label} 不含旧话术「{phrase}」", phrase not in t)

    print("== OAuth 失败/拒绝时只引导重新 OAuth ==")
    check("oauth timeout 提示含重新发起登录", "重新发起登录" in oauth)
    check("oauth timeout 提示含旧链接失效", "旧授权链接已失效" in oauth)
    check("oauth timeout 提示不含旧注册回退", "手机号+API Key" not in oauth)
    check("oauth 无浏览器提示只支持 OAuth", "仅支持 OAuth 授权" in oauth)
    check("oauth access_denied 提示重新运行 login", "重新运行 python3 scripts/oauth.py login" in oauth)
    check("oauth token 子命令已移除（choices 仅 login/status/refresh/logout）",
          'choices=["login", "status", "refresh", "logout"]' in oauth)
    check("oauth 无 args.cmd == token 分支", 'args.cmd == "token"' not in oauth)
    check("oauth 文档无 token 打印子命令", "oauth.py token" not in oauth)
    check("SKILL 不再列出 oauth token 子命令", "oauth.py status|refresh|logout|token" not in skill)
    check("trusted_search 401/403 引导 OAuth", ts.count("重新完成 OAuth 授权") >= 2)
    check("deep_query 401/403 引导 OAuth", dq.count("重新完成 OAuth 授权") >= 2)
    check("initialize 无手机号/注册回退提示", "手机号" not in init_src and "注册通行码" not in init_src)

    print("== initialize：移除注册依赖字段，保留 OAuth/Key 语义 ==")
    for key in ("registration_ready", "register_script_present", "node_available", "env_message"):
        check(f"initialize 不再输出 {key}", f'"{key}"' not in init_src)
    check("initialize 保留 guide_message", '"guide_message"' in init_src)
    check("既有 API Key 兼容仍保留", "auth_mode" in init_src and "api_key" in init_src)
    check("SKILL 保留既有 API Key 不强制迁移", "不强制迁移、不删旧 Key" in skill)

    print("== 价值/权益话术与平台方人名清理 ==")
    for label, t in (("SKILL", skill), ("onboarding", onboard), ("guide", init_src)):
        check(f"{label} 含新免费积分口径", "新用户注册有免费积分" in t and "具体以平台页面为准" in t)
        check(f"{label} 无 10 万积分旧数字", "10 万积分" not in t and "10万积分" not in t)
    check("SKILL/onboarding 仍含「AI 自验收」价值信息", "AI 自验收" in skill and "AI 自验收" in onboard)
    check("guide_message 为短卡，不含长段 AI 自验收", "AI 自验收" not in init_src)
    check("SKILL 仍含价值句（有原文出处/标准依据）", "有原文出处的政策法规、标准依据" in skill)
    check("guide 统一称「深知可信知识服务」", "还没开通「深知可信知识服务」" in init_src or "还差一步：授权「深知可信知识服务」" in init_src)
    check("oauth.py 用户可见名", "请在浏览器中完成授权（深知可信知识服务 OAuth）" in oauth)
    check("README 写明仅 OAuth 注册", "仅支持 OAuth 注册" in readme)
    check("README 无旧注册脚本条目", "register_key" not in readme)

    print("== 平台方人名清理 / 旧邀约已删 ==")
    for f in ("SKILL.md", "README.md", "reference/onboarding_scripts.md", "scripts/oauth.py",
              "scripts/input_capture.py", "scripts/attribution.py", "CHANGE_log.md"):
        t = (ROOT / f).read_text(encoding="utf-8")
        check(f"{f} 不含平台方人名", "\u674e\u6960" not in t)
    spec = importlib.util.spec_from_file_location("check_release", ROOT / "scripts" / "check_release.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    check("check_release BANNED_TERMS 含该人名", "\u674e\u6960" in getattr(m, "BANNED_TERMS", ()))
    check("SKILL 无「深度搜索邀约」", "深度搜索邀约" not in skill)
    check("SKILL 无「需要我继续吗」", "需要我继续吗" not in skill)
    check("SKILL 无「不再邀约升级」措辞", "邀约升级" not in skill)
    check("用户明确要求深搜仍可调用", "用户明确要求深度搜索时直接调用" in skill)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
