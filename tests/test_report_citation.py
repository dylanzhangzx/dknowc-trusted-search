#!/usr/bin/env python3
"""1.8.0 报告引用形态：正文只留可点击 [n]，点击弹引用依据弹窗；专库未引用材料折叠。"""

import sys
import json
import re
import html as html_lib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import render_trace_html as rt  # noqa: E402
import build_report_input as bri  # noqa: E402
import build_trace_input as bt  # noqa: E402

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


def make_article(cid, title, used=True):
    art = {
        "编号": cid,
        "文章标题": title,
        "文章类型": "policy",
        "检索通道": "深知可信搜索",
        "搜索条件": "本次检索",
        "段落": [{"id": 1, "内容": f"{title}正文摘录内容，用于核验。"}],
    }
    if not used:
        art["已引用"] = False
    return art


def main():
    articles = [make_article(1, "职工带薪年休假条例"), make_article(2, "劳动法"),
                make_article(3, "未引用的参考材料", used=False)]
    # 1.8.1：接口形态先经入口适配器映射为通用 materials（含本产品展示口径与未引用标记）
    payload = {"materials": bt.enrich_materials(
        [bri.map_merged_article(a) for a in articles], articles)}
    answer = "职工连续工作1年以上的享受年休假[1]，工资照发[2]。"
    # 1.0.3：内核要求自检五项齐全才出报告；本用例只验渲染形态，补一份齐全自检。
    payload["selfCheck"] = {
        k: {"verdict": "pass", "basis": "夹具补齐", "evidence": ["[1] 职工带薪年休假条例正文"]}
        for k in ("fact_basis", "binding", "consistency", "freshness", "no_gap")
    }
    html = rt.render_html(payload, "测试报告", answer_override=answer)

    check("正文角标是可点击引用链接", 'class="cite-link"' in html and 'data-cite="1"' in html)
    check("正文角标保留数字形态", ">[1]</a>" in html)
    check("不再内联引文胶囊", 'class="jb"' not in html)
    check("引用依据弹窗存在", 'class="cite-modal"' in html and 'class="cite-mask"' in html)
    check("弹窗有关闭按钮", "cite-modal-close" in html)
    check("弹窗由角标触发", "openCite(" in html)
    check("打印模式隐藏弹层", ".cite-mask,.cite-modal,.progress" in html)
    check("专库未引用材料折叠区", 'class="lib-unused"' in html)
    check("折叠区标注未参与结论", "未参与答案结论" in html)

    # 1.9.1：弹窗「原文依据 · 被引句」来自来源原文摘录，不是正文改写句
    src_art = {
        "编号": "1",
        "文章标题": "住房公积金提取操作细则",
        "文章类型": "policy",
        "检索通道": "深知可信搜索",
        "段落": [
            {"id": 1, "内容": "申请条件：连续缴存住房公积金满3个月且无自有住房。",
             "attachments": [{"url": "https://attach.dknowc.cn/file/cd0/example-pdf"}]},
        ],
    }
    payload2 = {"materials": bt.enrich_materials([bri.map_merged_article(src_art)], [src_art])}
    payload2["selfCheck"] = {
        k: {"verdict": "pass", "basis": "夹具补齐", "evidence": ["[1] 住房公积金提取操作细则"]}
        for k in ("fact_basis", "binding", "consistency", "freshness", "no_gap")
    }
    html2 = rt.render_html(payload2, "测试报告", answer_override="提取需连续缴存满3个月[1]。")
    # 直接断言 data-snip.h：旧版这里检查“html 有来源句”在 !17 基线也通过（来源卡本来就含该句），没测到 data-snip 的 bug。
    m_sn = re.search(r'data-snip="([^"]*)"', html2)
    sn = json.loads(html_lib.unescape(m_sn.group(1))) if m_sn else {}
    check("data-snip.h = 来源原句（非正文改写句）",
          sn.get("h") == "申请条件：连续缴存住房公积金满3个月且无自有住房。", str(sn))
    check("data-snip.h 不等于正文改写句", sn.get("h") != "提取需连续缴存满3个月[1]。", str(sn))
    check("附件直链可回看", "查看附件" in html2 and "https://attach.dknowc.cn/file/cd0/example-pdf" in html2)
    check("有附件时不再提示「依据不可回看」", "条依据不可回看" not in html2)

    # DW-0596 无匹配：低于阈值不能拿来源首句/无关句冒充原句；data-snip 不出现，点击走未定位到文案。
    src_text = "申请条件：连续缴存住房公积金满3个月且无自有住房。"
    nohit = rt.source_citation_snippet(src_text, "完全无关的模型改写：请咨询客服。")
    check("无关改写 → 无匹配（h 为空）", nohit.get("h") == "", str(nohit))
    check("无 claim → 不匹配来源首句", rt.source_citation_snippet(src_text, "").get("h") == "")
    html3 = rt.render_html(payload2, "测试报告", answer_override="请咨询客服[1]。")
    m_anchor = re.search(r'<a[^>]*data-cite="1"[^>]*>', html3)
    check("无匹配时不挂 data-snip", bool(m_anchor) and "data-snip" not in m_anchor.group(0), m_anchor.group(0) if m_anchor else "")
    check("citeUsagesFor 不再因缺 data-snip 跳过该角标", "if (!raw) return;" not in html3)
    check("未定位到提示在弹窗脚本中", "未定位到对应原句" in html3)

    # DW-0617：无原文链接/快照/附件时，不能让裸「已核验」看起来全部可回看；整体结论必须带限定。
    src_nolink = {"编号": "1", "文章标题": "无链接政策文件", "文章类型": "policy",
                  "检索通道": "深知可信搜索",
                  "段落": [{"id": 1, "内容": "申请条件：连续缴存住房公积金满3个月且无自有住房。"}]}
    payload_nl = {"materials": bt.enrich_materials([bri.map_merged_article(src_nolink)], [src_nolink])}
    payload_nl["selfCheck"] = payload2["selfCheck"]
    html4 = rt.render_html(payload_nl, "测试报告", answer_override="提取需连续缴存满3个月[1]。")
    check("无链接时整体结论带「1 条依据不可回看」", "已核验（1 条依据不可回看）" in html4)
    check("无链接时不出现裸「已核验」", not re.search(r"已核验(?!（)", html4),
          str([m.group(0) for m in re.finditer(r"已核验[^<]{0,20}", html4)])[:200])
    check("无链接时过程条写「不可回看」", "不可回看 1 条" in html4)
    check("无链接时不误导为「原文或存档快照可回看」", "原文或存档快照可回看" not in html4)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
