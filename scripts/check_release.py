#!/usr/bin/env python3
"""阻止 API Key、真实配置和本地生成物进入 SkillHub 公开包。"""

import re
from pathlib import Path


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


SKILL_ROOT = Path(__file__).resolve().parent.parent
SKIP_PARTS = {".git"}
BANNED_DIRS = {"outputs"}
WORKSPACE_DIR = SKILL_ROOT / "official-docs"
ALLOWED_WORKSPACE_FILES = {".gitkeep"}
SKIP_FILES = {"CHANGE_log.md"}
BANNED_FILES = {"config.ini", "_meta.json", "config.ini.example"}
BANNED_ARTIFACT_NAMES = {".DS_Store"}
BANNED_ARTIFACT_SUFFIXES = {".pyc", ".pyo"}
# 对内人名/内部称呼不随公开包分发（2026-11-09 审核建议：原为空元组，无法拦截）
BANNED_TERMS: tuple = (
    "徐剑军", "宋紫嫣", "周领权", "金帅澎", "侍纪伟", "李汉文", "曹余健", "惠晓东",
    "张子玄", "徐总", "李楠",
)
ALLOWED_API_KEY_VALUES = {"", "your_api_key_here", "你的深知可信搜索 API Key", "你的深知搜索 API Key"}
API_KEY_PATTERN = re.compile(r"(?im)^\s*api_key[^\S\r\n]*=[^\S\r\n]*([^\s#;]+)[^\S\r\n]*$")
SECRET_TOKEN_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")
# 注册发码通行码（对齐深知公文写作 3.9.9；对外口径「注册通行码」，非用户凭证）：渠道分配、只用于申请注册验证码、可吊销，
# 允许随包分发但必须"登记在册"。未登记的值与未登记的高熵长串一律拦下。
REGISTRATION_KEY_VALUE_PATTERN = re.compile(r'(?:REGISTRATION_PASSCODE|REGISTRATION_KEY)\s*=\s*"([A-Za-z0-9_-]{32,})"')
REGISTRATION_KEY_ALLOWED = {
    "So3EdPDJMf7z0MmH1zfvm6VDEQpR2EIRRsqqtnl866MrpVPl-Sj--g",  # skillhub 渠道（2026-11-18 分配；可信搜索与公文写作共用同一注册渠道码）
}
OPAQUE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{40,}")
# 回调结果页内嵌 logo（!10）是 data:image/png;base64,...；只剥离该子串，行内其余内容仍扫描。
DATA_IMAGE_URI_PATTERN = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+")


def _is_opaque_secret_token(token: str) -> bool:
    """长串里同时含字母与数字才当作凭据候选（函数/变量名虽长但通常没有数字）。"""
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)
# 内部台账编号（DW-xxxx）不得进入公开包——2026-12-10 教训：内核注释/CSS 注释/SKILL.md 里的编号
# 会随渲染产物或平台文档对外展示（同批：公文 3.9.17 因此被审核驳回）。CHANGE_log 与 tests 豁免。
# 前后界断言用字母数字（不用 \b）：`DW-0269④` 这类带圈号形态下 ④ 在 Python 里算单词字符，
# 用 \b 会在「9 与 ④」之间判为非边界 → 带圈号编号会漏拦（公文 3.9.17 驳回即该形态）。
INTERNAL_LEDGER_PATTERN = re.compile(r"(?<![A-Za-z0-9])DW-\d{4}(?!\d)")


# 内部台账编号（DW-xxxx）闸门常量（前后界断言；tests/official-docs 豁免；CHANGE_log 由 SKIP_FILES 跳过）
INTERNAL_LEDGER_PATTERN = re.compile(r"(?<![A-Za-z0-9])DW-\d{4}(?!\d)")
LEDGER_EXEMPT_PARTS = {"tests", "official-docs"}

# SKILL.md frontmatter 必须是合法 YAML（审核规则库 v1.7 §4-C6，🔴 阻断级）
# 2026-12-10 事故：1.8.8 曾把「当前内核 1.0.6」说明段误插进 frontmatter 第 2 行 → 平台 YAML 解析失败、包作废。
# 做法：① 取 ---…--- 段；② 结构严格校验（顶层 key、缩进、列表）；③ 第 2 行必须是 frontmatter 内容；
#      ④ 抽 name/description/version 并断言非空；⑤ 有真解析器（PyYAML 或 ruby 的 Psych）时再做一次真解析。
FRONTMATTER_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+:(?:\s.*)?$")
FRONTMATTER_ALLOWED_BLOCK_RE = re.compile(r"^(?:[A-Za-z0-9_-]+:(?:\s.*)?|[ \t]+.*|-\s+.*|\s*)$")


def _extract_frontmatter(text: str):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "首行不是 YAML frontmatter 起始 ---"
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None, "frontmatter 缺少闭合 ---"
    if end <= 1:
        return None, "frontmatter 为空（第 2 行就是闭合 ---）"
    return lines[1:end], ""


def _real_yaml_parse(fm_text: str):
    """用真 YAML 解析器再验一次；返回 (ok, 说明)。没有可用解析器时返回 (None, 提示)。"""
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(fm_text)
        return (isinstance(data, dict)), f"PyYAML({type(data).__name__})"
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        return False, f"PyYAML 解析失败：{exc}"
    try:
        import json as _json
        import subprocess as _sp
        proc = _sp.run(
            ["ruby", "-ryaml", "-rjson", "-e",
             "d = YAML.load(STDIN.read); d = (d.respond_to?(:to_h) ? d.to_h : d); puts JSON.generate({'ok' => d.is_a?(Hash)})"],
            input=fm_text, capture_output=True, text=True, timeout=20,
        )
        if proc.returncode != 0:
            return False, f"Psych(ruby) 解析失败：{proc.stderr.strip()[:120]}"
        return bool(_json.loads(proc.stdout or "{}").get("ok")), "Psych(ruby)"
    except FileNotFoundError:
        return None, "无真 YAML 解析器（PyYAML/ruby 均不可用）"
    except Exception as exc:  # noqa: BLE001
        return False, f"Psych(ruby) 解析异常：{exc}"


def check_skill_frontmatter() -> list:
    """frontmatter 合法且 name/description/version 可读；第 2 行不得混入正文。"""
    findings = []
    path = SKILL_ROOT / "SKILL.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ["SKILL.md: 读不到文件"]
    fm_lines, err = _extract_frontmatter(text)
    if fm_lines is None:
        return [f"SKILL.md frontmatter 无法解析：{err}"]

    # ② 第 2 行必须是 frontmatter 内容
    second = fm_lines[0]
    if not FRONTMATTER_KEY_RE.match(second):
        findings.append(
            f"SKILL.md:2: SKILL.md frontmatter 第 2 行混入正文（应为 `key: value`，实际 {second[:60]!r}）")

    # ① 结构严格校验
    for offset, line in enumerate(fm_lines, start=2):
        if not line.strip():
            continue
        if not FRONTMATTER_ALLOWED_BLOCK_RE.match(line):
            findings.append(
                f"SKILL.md:{offset}: SKILL.md frontmatter 无法解析（正文内容混入？）：{line[:60]!r}")
    fm_text = "\n".join(fm_lines)

    # ③ 抽字段并断言非空
    def field(key: str) -> str:
        m = re.search(rf"(?m)^\s{{0,2}}{key}:\s*(.*)$", fm_text)
        return (m.group(1).strip().strip('"').strip("'") if m else "")

    name = field("name")
    desc = field("description")
    version = field("version") or field("metadata_version") or ""
    if not name:
        findings.append("SKILL.md: frontmatter 缺 name 或不可读")
    if not desc:
        findings.append("SKILL.md: frontmatter 缺 description 或不可读")
    if not version:
        # 兼容 version 位于 metadata 下（缩进）
        m = re.search(r"(?m)^\s+version:\s*(\S+)", fm_text)
        version = (m.group(1).strip().strip('"').strip("'") if m else "")
    if not version:
        findings.append("SKILL.md: frontmatter 缺 version（或 metadata.version）或不可读")

    # ④ 真解析器复核
    ok, note = _real_yaml_parse(fm_text)
    if ok is False:
        findings.append(f"SKILL.md: SKILL.md frontmatter 无法解析（{note}）")
    return findings


# 手机号红线（2026-10-29 审核新增）：对外话术/文档不得出现完整 11 位手机号，
# 也不得出现脱敏形式的具体号码（模板一律用 <脱敏手机号> 占位、运行时由脚本 user_message 填充）
FULL_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
MASKED_PHONE_PATTERN = re.compile(r"1[3-9]\d\*{4}\d{4}")

# 产品身份（2026-11-23 审核观察 2）：防止 SKILL.md/CHANGE_log 被其他产品同名文件覆盖后仍通过发布检查
EXPECTED_PRODUCT_NAME = "深知可信搜索"

def _frontmatter(path: Path) -> dict:
    """读 SKILL.md frontmatter 为 dict；嵌套键记为 meta.<key>（兼容 metadata 下的 version）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    data = {}
    for line in text[3:end].splitlines():
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if match:
            data[match.group(1)] = match.group(2).strip().strip('"').strip("'")
            continue
        nested = re.match(r"^\s+([A-Za-z0-9_-]+):\s*(.*)$", line)
        if nested:
            data.setdefault("meta." + nested.group(1), nested.group(2).strip().strip('"').strip("'"))
    return data


def check_product_identity() -> list:
    """产品身份与版本三件套自检：SKILL.md 名称/版本 + CHANGE_log 当前版本条目。"""
    findings = []
    fm = _frontmatter(SKILL_ROOT / "SKILL.md")
    name = fm.get("name", "")
    version = fm.get("version", "")
    if EXPECTED_PRODUCT_NAME not in name:
        findings.append(
            f"SKILL.md: 产品身份不符（name={name!r}，应为「{EXPECTED_PRODUCT_NAME}」系列）——"
            "疑似被其他产品的同名文件覆盖")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        findings.append(f"SKILL.md: version 缺失或格式非法（{version!r}）")
    changelog = SKILL_ROOT / "CHANGE_log.md"
    if changelog.is_file():
        try:
            text = changelog.read_text(encoding="utf-8")
        except OSError:
            text = ""
        if version and f"## [{version}]" not in text:
            findings.append(
                f"CHANGE_log.md: 缺少当前版本条目 ## [{version}]（SKILL.md/CHANGE_log 版本不一致）")
    return findings


def main():
    findings = check_product_identity()
    findings += check_skill_frontmatter()
    for path in SKILL_ROOT.rglob("*"):
        if path.name in BANNED_ARTIFACT_NAMES or path.suffix in BANNED_ARTIFACT_SUFFIXES:
            findings.append(f"{path.relative_to(SKILL_ROOT)}: 公开包不得包含本地产物或平台不允许的文件")
            continue
        if any(part in BANNED_DIRS for part in path.relative_to(SKILL_ROOT).parts):
            findings.append(f"{path.relative_to(SKILL_ROOT)}: 公开包不得包含本地生成输出目录")
            continue
        if any(part == "__pycache__" for part in path.parts):
            findings.append(f"{path.relative_to(SKILL_ROOT)}: 公开包不得包含 __pycache__")
            continue
        if path.is_file() and path.name in BANNED_FILES:
            findings.append(f"{path.relative_to(SKILL_ROOT)}: 公开包不得包含真实配置文件")
            continue
        if path.is_file() and _is_within(path, WORKSPACE_DIR) and path.name not in ALLOWED_WORKSPACE_FILES:
            findings.append(f"{path.relative_to(SKILL_ROOT)}: official-docs/ 工作区内只允许 .gitkeep 占位，公开包不得包含工作区产物")
            continue
        if not path.is_file() or path.name in SKIP_FILES or any(part in SKIP_PARTS for part in path.parts):
            continue
        if path.name == "check_release.py":
            # 检查器自身包含 BANNED_TERMS 名单，跳过自检避免误报
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            for term in BANNED_TERMS:
                if term in line:
                    findings.append(f"{path.relative_to(SKILL_ROOT)}:{line_number}: {term}")
        if path.suffix != ".py":
            for match in API_KEY_PATTERN.finditer(text):
                if match.group(1) not in ALLOWED_API_KEY_VALUES:
                    findings.append(f"{path.relative_to(SKILL_ROOT)}: 发现非占位符 api_key")
        if SECRET_TOKEN_PATTERN.search(text):
            findings.append(f"{path.relative_to(SKILL_ROOT)}: 发现疑似 API Key")
        for match in REGISTRATION_KEY_VALUE_PATTERN.finditer(text):
            if match.group(1) not in REGISTRATION_KEY_ALLOWED:
                findings.append(
                    f"{path.relative_to(SKILL_ROOT)}: 未登记的注册发码通行码"
                    "（新增值需先在 check_release.py 登记渠道与分配日期）")
        for line_number, line in enumerate(text.splitlines(), 1):
            opaque_line = DATA_IMAGE_URI_PATTERN.sub("", line)
            for match in OPAQUE_TOKEN_PATTERN.finditer(opaque_line):
                token = match.group(0)
                if token in REGISTRATION_KEY_ALLOWED or not _is_opaque_secret_token(token):
                    continue
                findings.append(
                    f"{path.relative_to(SKILL_ROOT)}:{line_number}: 发现未登记的长随机串"
                    "（如为新增通行码，需先在 check_release.py 登记渠道与分配日期）")
        for line_number, line in enumerate(text.splitlines(), 1):
            if FULL_PHONE_PATTERN.search(line):
                findings.append(f"{path.relative_to(SKILL_ROOT)}:{line_number}: 发现完整手机号（不得写入对外包）")
            if MASKED_PHONE_PATTERN.search(line):
                findings.append(f"{path.relative_to(SKILL_ROOT)}:{line_number}: 发现脱敏手机号具体示例（请改用 <脱敏手机号> 占位）")
            # 内部台账编号（DW-xxxx）：SKILL.md 等随包对外文档与脚本注释一律不得出现；
            # tests/ 与 official-docs/ 属内部记录/工作区，豁免；CHANGE_log.md 由 SKIP_FILES 整体跳过。
            if not (LEDGER_EXEMPT_PARTS & set(path.parts)) and INTERNAL_LEDGER_PATTERN.search(line):
                findings.append(
                    f"{path.relative_to(SKILL_ROOT)}:{line_number}: 发现内部台账编号"
                    f"（{INTERNAL_LEDGER_PATTERN.search(line).group(0)}）——内部台账编号不得进入公开包")

    if findings:
        print("发布检查失败：发现不应进入 SkillHub 公开包的内容")
        print("\n".join(findings))
        raise SystemExit(1)
    # 跨平台闸门标记（1.8.3）：判据 = 退出码 0 且输出含 [GATE-PASS]（零输出≠通过）
    print("[GATE-PASS] check_release: 发布检查通过，未发现真实配置、API Key 或本地生成物")


if __name__ == "__main__":
    main()
