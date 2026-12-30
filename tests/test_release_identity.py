#!/usr/bin/env python3
"""发布检查：产品身份与版本三件套（防止 SKILL.md/CHANGE_log 被其他产品文件覆盖）。

1.8.5（审核条件整改）：`check_release.py` 是仓库侧工具、**不随包分发**。本测试依赖它，
在「干净包内容」环境下原会 ImportError 中断（且退出码仍为 0，属静默跳过）。
现改为：该模块不可用时**整体跳过并明确报出**，非 0 退出改为按跳过处理但打印说明，
使套件在两种环境下都能稳定复现。
"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

try:
    import check_release as cr  # noqa: E402
    HAS_CHECKER = True
except ImportError:  # 仓库侧工具不随包分发
    cr = None
    HAS_CHECKER = False

passed = 0
failed = 0
skipped = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def with_root(root, fn):
    old = cr.SKILL_ROOT
    cr.SKILL_ROOT = Path(root)
    try:
        return fn()
    finally:
        cr.SKILL_ROOT = old


def make_root(skill_text, changelog_text=""):
    tmp = Path(tempfile.mkdtemp()).resolve()
    (tmp / "SKILL.md").write_text(skill_text, encoding="utf-8")
    if changelog_text:
        (tmp / "CHANGE_log.md").write_text(changelog_text, encoding="utf-8")
    return tmp


def main():
    if not HAS_CHECKER:
        # 仓库侧工具不随包分发：本文件所有用例都以 check_release 为被测对象，整体跳过。
        print("  skip 全部用例（check_release.py 为仓库侧工具，不随包分发）")
        print("\n结果：0 通过，0 失败（跳过 1 项）")
        return 0

    # 1. 正常身份 + 版本条目
    good = make_root(
        '---\nname: 深知可信搜索（法律、政策、标准）\nversion: "1.8.1"\n---\n\n正文',
        "# 更新日志\n\n## [1.8.1] - 2026-11-23\n")
    findings = with_root(good, cr.check_product_identity)
    check("正常身份无告警", findings == [], str(findings))

    # 2. 被其他产品覆盖（name 不符）
    wrong = make_root(
        '---\nname: 溯源核验报告生成器\nversion: "1.0.1"\n---\n\n正文',
        "# 更新日志\n\n## [1.0.1]\n")
    findings = with_root(wrong, cr.check_product_identity)
    check("产品名不符被拦截", any("产品身份不符" in f for f in findings), str(findings))

    # 3. CHANGE_log 缺当前版本条目
    mismatch = make_root(
        '---\nname: 深知可信搜索（法律、政策、标准）\nversion: "1.8.1"\n---\n\n正文',
        "# 更新日志\n\n## [1.8.0]\n")
    findings = with_root(mismatch, cr.check_product_identity)
    check("版本条目缺失被拦截", any("缺少当前版本条目" in f for f in findings), str(findings))

    # 4. version 格式非法
    badver = make_root('---\nname: 深知可信搜索\nversion: "vNext"\n---\n', "")
    findings = with_root(badver, cr.check_product_identity)
    check("版本格式非法被拦截", any("version" in f for f in findings), str(findings))

    # 5. !10 data URI logo 不误报；同一行剥离 data URI 后残留的高熵 token 仍被扫描
    import contextlib
    import io
    scan = Path(tempfile.mkdtemp()).resolve()
    (scan / "SKILL.md").write_text(
        '---\nname: 深知可信搜索（法律、政策、标准）\ndescription: test\nversion: "1.9.2"\n---\n',
        encoding="utf-8")
    (scan / "CHANGE_log.md").write_text("## [1.9.2]\n", encoding="utf-8")
    (scan / "scripts").mkdir()
    data_uri = "data:image/png;base64," + ("A1" * 30)
    (scan / "scripts" / "oauth.py").write_text(f'X = "{data_uri}"\n', encoding="utf-8")
    old_root = cr.SKILL_ROOT
    cr.SKILL_ROOT = scan
    try:
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                cr.main()
            check("内嵌 data:image logo 不误报", True)
        except SystemExit:
            check("内嵌 data:image logo 不误报", False, buf.getvalue()[:200])
        (scan / "scripts" / "oauth.py").write_text(
            f'X = "{data_uri}" + "{"B2" * 25}"\n', encoding="utf-8")
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                cr.main()
            check("同一行剥离后残留高熵 token 仍被拦截", False, "未拦截")
        except SystemExit:
            check("同一行剥离后残留高熵 token 仍被拦截", "未登记的长随机串" in buf.getvalue(), buf.getvalue()[:200])
    finally:
        cr.SKILL_ROOT = old_root

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
