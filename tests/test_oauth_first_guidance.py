#!/usr/bin/env python3
"""1.8.15 同号重封：OAuth 是未登录首选；MCP create_api_key 只能作 OAuth 不可用回退；包内无平台方人名。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
passed = failed = 0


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

    print("== SKILL: OAuth 先于 MCP 取 Key ==")
    check("含「未登录默认先 OAuth」", "未登录默认先 OAuth" in skill)
    check("含「MCP 取 Key 回退」", "MCP 取 Key 回退" in skill)
    check("不再有「MCP 取 Key 优先」", "MCP 取 Key 优先" not in skill)
    i_oauth = skill.find("未登录默认先 OAuth")
    i_mcp = skill.find("MCP 取 Key 回退")
    check("OAuth 段在 MCP 回退之前", 0 <= i_oauth < i_mcp)
    check("明确禁止 auth_mode=none 先调 create_api_key", "禁止`在 `auth_mode=none` 时先调 `create_api_key`" not in skill and "auth_mode=none` 时先调 `create_api_key" in skill)
    check("仍含 create_api_key（仅作回退）", "create_api_key" in skill)
    check("MCP 回退段注明仅 OAuth 不可用/拒绝/无浏览器", "仅当 OAuth 不可用" in skill)

    print("== onboarding_scripts: S-OAuth 为首，S0 为回退 ==")
    check("新增 S-OAuth", "### S-OAuth" in onboard)
    check("S-OAuth 在 S0 之前", 0 <= onboard.find("### S-OAuth") < onboard.find("### S0"))
    check("S0 标题说明不得先于 OAuth", "不得先于 OAuth" in onboard[onboard.find("### S0"):onboard.find("### S0")+200])
    check("S0 旧「优先于 S1」已去掉", "MCP 已授权直接开通（优先于 S1）" not in onboard)
    check("S1 使用条件要求先走 OAuth", "已先走 OAuth 引导" in onboard)
    check("含「禁止」先 create_api_key", "先调用 MCP `create_api_key`" in onboard)

    print("== 平台方人名清理 ==")
    for f in ("SKILL.md", "README.md", "reference/onboarding_scripts.md", "scripts/oauth.py",
              "scripts/input_capture.py", "scripts/attribution.py", "CHANGE_log.md"):
        t = (ROOT / f).read_text(encoding="utf-8")
        check(f"{f} 不含平台方人名", "\u674e\u6960" not in t)
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_release", ROOT / "scripts" / "check_release.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    check("check_release BANNED_TERMS 含该人名", "\u674e\u6960" in getattr(m, "BANNED_TERMS", ()))

    print("== 深度搜索邀约已删 ==")
    check("SKILL 无「深度搜索邀约」", "深度搜索邀约" not in skill)
    check("SKILL 无「需要我继续吗」", "需要我继续吗" not in skill)
    check("SKILL 无「不再邀约升级」措辞", "邀约升级" not in skill)
    check("用户明确要求深搜仍可调用", "用户明确要求深度搜索时直接调用" in skill)

    print("== 1.9.0 同号重封：OAuth 前先说明、等确认 ==")
    check("SKILL 有 1.9.0 OAuth 前说明硬规则", "OAuth 授权前必须先说明并等确认" in skill)
    check("SKILL 要求等用户明确确认", "等用户明确确认" in skill)
    check("SKILL 禁止同轮说明+login", "同一轮工具调用" in skill and "禁止未说明就弹浏览器" in skill)
    check("onboarding 有 先说明→等确认→下一轮 login", "先说明 → 等用户明确确认 → 下一轮才 login" in onboard)
    check("onboarding 先只发说明本轮绝不调 login", "先只给用户发一条可见说明（本轮绝不调 login）" in onboard)
    check("guide_message 口语化请用户确认", "同意的话回我一句「好」" in (ROOT / "scripts" / "initialize.py").read_text(encoding="utf-8"))
    check("oauth login 有浏览器未开提示", "浏览器没有自动打开" in oauth)
    check("oauth timeout 提示含回退", "若无法使用浏览器请改用手机号" in oauth)
    check("旧直接指令已移除", "转述 `initialize.guide_message` 后运行 `python3 {baseDir}/scripts/oauth.py login`" not in skill)
    so = onboard[onboard.find("### S-OAuth"):onboard.find("### S0")]
    i_exp = so.find("先只给用户发一条可见说明")
    i_confirm = so.find("等用户明确确认", i_exp + 1)
    i_login = so.find("python3 {baseDir}/scripts/oauth.py login` →", i_confirm + 1)
    check("onboarding 步骤顺序：说明→确认→login", 0 <= i_exp < i_confirm < i_login)

    print("== 1.9.0 同号重封：规范性知识 + AI 自验收新口径 / 清旧积分数字 ==")
    init_src = (ROOT / "scripts" / "initialize.py").read_text(encoding="utf-8")
    rk = (ROOT / "scripts" / "register_key.mjs").read_text(encoding="utf-8")
    ts = (ROOT / "scripts" / "trusted_search.py").read_text(encoding="utf-8")
    dq = (ROOT / "scripts" / "deep_query.py").read_text(encoding="utf-8")
    for label, t in (("SKILL", skill), ("onboarding", onboard), ("guide", init_src)):
        check(f"{label} 含「AI 自验收」", "AI 自验收" in t)
        check(f"{label} 含新免费积分口径", "新用户注册有免费积分" in t and "具体以平台页面为准" in t)
        check(f"{label} 无 10 万积分旧数字", "10 万积分" not in t and "10万积分" not in t)
    check("SKILL/onboarding 含「规范性知识」", "规范性知识" in skill and "规范性知识" in onboard)
    check("guide 含政策法规/标准依据价值句", "有原文出处的政策法规、标准依据" in init_src)
    check("guide 统一称「深知可信知识服务」", "还没开通「深知可信知识服务」的授权。" in init_src)
    check("guide 不再出现「深知可信搜索」", "深知可信搜索" not in init_src[init_src.index('"guide_message"'):init_src.index('"oauth_login_command"')])
    check("guide 不再出现「如果同意」旧句", "如果同意，请回复「好」或「可以」" not in init_src)
    check("guide 说明不用在对话里发手机号", "不用在对话里发手机号或验证码" in init_src)
    check("onboarding 手机号回退仅 OAuth 不可用", "仅作 OAuth 不可用时的回退" in onboard)
    check("oauth.py 用户可见名改为新名", "请在浏览器中完成授权（深知可信知识服务 OAuth）" in oauth)
    check("SKILL/onboarding 无「权威检索」旧价值词", "权威检索" not in skill and "权威检索" not in onboard)
    for label, t in (("register_key", rk), ("trusted_search", ts), ("deep_query", dq)):
        check(f"{label} 无 10 万积分旧数字", "10 万积分" not in t and "10万积分" not in t)
    check("register_key.mjs 仍保留（手机号回退）", (ROOT / "scripts" / "register_key.mjs").is_file())
    check("onboarding 手机号回退仍标 OAuth 不可用", "已先走 OAuth 引导但 OAuth 不可用或用户明确拒绝 OAuth" in onboard)

    print("== 17:57：首屏删退路句 ==")
    _gs = init_src[init_src.index('"guide_message"'):init_src.index('"oauth_login_command"')]
    check("guide 不再含「不想开通」", "不想开通" not in _gs)
    _so = onboard[onboard.find("### S-OAuth"):onboard.find("### S0")]
    check("S-OAuth 首屏不再含「不想开通」", "不想开通" not in _so)
    check("S1 回退话术仍保留「不想开通」", "不想开通也可以直接说" in onboard)
    check("guide 以「授权完成后我接着查。」结尾", "授权完成后我接着查。" in _gs)

    print("== README ==")
    check("README 写明未登录必须先 OAuth", "必须先走 OAuth 引导" in readme)
    check("README MCP 仅回退", "仅在已先走 OAuth 引导" in readme)
    check("oauth.py 文档头为平台确认口径", "平台确认：OAuth 生产已发布" in oauth)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
