#!/usr/bin/env python3
"""1.8.3 跨平台闸门：SKILL 命令约定、四个闸门脚本 [GATE-PASS] 标记、check_release 实跑。

1.8.5（审核条件整改）：`check_release.py` 是仓库侧工具、**不随包分发**，而本测试原先无条件
读取并执行它，导致同一套件在「源码目录」与「干净包内容」两种环境下结论相反
（包内容里 FileNotFoundError / 源码目录里因该文件被判"平台不允许"而 FAIL），
与「包 = 源、可独立验收」的口径冲突。现改为：**该文件不存在时相关用例跳过**
（计入 skipped，不计失败），使套件在两种环境下都能稳定运行。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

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


def skip(name, reason):
    """该用例不适用于当前环境（如仓库侧工具不随包分发）。"""
    global skipped
    skipped += 1
    print(f"  skip {name}（{reason}）")


# check_release.py 为仓库侧工具，不随包分发；不存在时相关用例跳过。
HAS_CHECK_RELEASE = (SCRIPTS / "check_release.py").is_file()


def main():
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")

    print("== SKILL.md 命令约定（跨平台） ==")
    check("存在跨平台约定节", "## 命令约定（跨平台）" in skill)
    check("Windows 占位符说明", "微软商店" in skill and "占位符" in skill)
    check("替代命令 python/py", "`python`（或 `py`）" in skill)
    check("闸门判据含 [GATE-PASS]", "[GATE-PASS]" in skill)
    # 契约 v2 §2.1：判据统一为「退出码 0 且 stdout/stderr 合并输出含 [GATE-PASS]」
    check("判据=退出码0且合并输出含标记", "退出码 0 且 stdout/stderr 合并输出含" in skill)
    check("标记语义统一句（只证明执行成功，就绪看 ready/search_ready）",
          "标记只证明脚本执行成功" in skill and "`search_ready`" in skill)
    check("覆盖 reference 声明", "覆盖全部 reference 文档" in skill)
    check("退出码措辞已同步", "`0` 成功（且输出含 `[GATE-PASS]`" in skill)

    print("== 四个闸门脚本标记 ==")
    cases = [
        ("initialize.py", "[GATE-PASS] initialize: 执行完成"),
        ("check_release.py", "[GATE-PASS] check_release"),
        ("render_gate.py", "[GATE-PASS] render_gate"),
        ("build_trace_input.py", "[GATE-PASS] build_trace_input"),
    ]
    for fname, marker in cases:
        if fname == "check_release.py" and not HAS_CHECK_RELEASE:
            skip(f"{fname} 含成功标记", "仓库侧工具不随包分发")
            continue
        src = (SCRIPTS / fname).read_text(encoding="utf-8")
        check(f"{fname} 含成功标记", marker in src)

    init_src = (SCRIPTS / "initialize.py").read_text(encoding="utf-8")
    # 契约 v2 §2.2（D-1a「成功即打」）：打标不再绑定 ready；改为断言「无条件打印 + 就绪由 JSON 表达」
    check("initialize 打标不再绑定 ready（成功即打）",
          "if not blocking_issues:" not in init_src
          and "[GATE-PASS] initialize" in init_src)
    check("initialize 输出 gate_pass 键（语义＝脚本成功执行）", '"gate_pass": True' in init_src)
    # 契约 v2 §2.2 文案口径（2026-12-10 统一）：固定「执行完成」，不得写「环境就绪」
    check("initialize 标记文案为「执行完成」", '"[GATE-PASS] initialize: 执行完成"' in init_src)
    # 只看「打印出来的文案」：注释里允许出现说明性文字，但 print 的字面量不得是就绪口径
    check("initialize 打印的标记文案不含「环境就绪」",
          '"[GATE-PASS] initialize: 环境就绪"' not in init_src)
    check("initialize 就绪判据落在 ready / search_ready",
          '"ready": not blocking_issues' in init_src and '"search_ready"' in init_src)

    # 1.8.3 归位：内核保持上游 1.0.2 原样（不含产品标记），标记由 render_gate 包装输出
    kernel_src = (SCRIPTS / "render_trace_html.py").read_text(encoding="utf-8")
    check("内核 render 不含产品闸门标记", "[GATE-PASS]" not in kernel_src)
    gate_src = (SCRIPTS / "render_gate.py").read_text(encoding="utf-8")
    check("render_gate 调用内核", "render_trace_html.py" in gate_src and "subprocess.run" in gate_src)
    check("render_gate 成功后才打标", gate_src.find("proc.returncode == 0") < gate_src.find("[GATE-PASS] render_gate"))

    print("== check_release 实跑 ==")
    if HAS_CHECK_RELEASE:
        # 其他测试导入脚本会生成 __pycache__（发布包禁止项），实跑前先清掉本地产物；
        # 同时清 .DS_Store，保证检查器只针对源码内容。
        import shutil
        for cache in ROOT.rglob("__pycache__"):
            shutil.rmtree(cache, ignore_errors=True)
        for ds in ROOT.rglob(".DS_Store"):
            try:
                ds.unlink()
            except OSError:
                pass
    if not HAS_CHECK_RELEASE:
        skip("check_release 实跑", "仓库侧工具不随包分发")
    else:
        proc = subprocess.run([sys.executable, str(SCRIPTS / "check_release.py")],
                              capture_output=True, text=True, timeout=60)
        out = (proc.stdout or "") + (proc.stderr or "")
        check("check_release 退出 0", proc.returncode == 0, out[-300:])
        check("check_release 输出含 [GATE-PASS]", "[GATE-PASS]" in out, out[-300:])

    tail = f"（跳过 {skipped} 项）" if skipped else ""
    print(f"\n结果：{passed} 通过，{failed} 失败{tail}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
