#!/usr/bin/env python3
"""回归：merge 段内超集去重不得误删合法长稿（2026-12-23）。

背景：同一文章长短两路合并时，长段 = 短段 + 独有条款（如「四、」「五、」+ 实施日期）。
旧逻辑把所有「后缀超集」一律当“标题污染段”丢掉 → 长稿独有条款消失。
新逻辑：只有多出部分**像标题**（≤40字、无句末标点）才判污染丢长段；
        否则视为合法长稿 → 保留长段、丢短段。
本测试用税务 1.0.12 真机验收里的真实长/短文本（国发〔2023〕13号）。
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MERGE = ROOT / "scripts" / "merge_search_results.py"

SHORT = '各省、自治区、直辖市人民政府，国务院各部委、各直属机构： \u3000\u3000为进一步减轻家庭生育养育和赡养老人的支出负担，依据《中华人民共和国个人所得税法》有关规定，国务院决定，提高3岁以下婴幼儿照护等三项个人所得税专项附加扣除标准。现将有关事项通知如下： \u3000\u3000一、3岁以下婴幼儿照护专项附加扣除标准，由每个婴幼儿每月1000元提高到2000元。 \u3000\u3000二、子女教育专项附加扣除标准，由每个子女每月1000元提高到2000元。 \u3000\u3000三、赡养老人专项附加扣除标准，由每月2000元提高到3000元。其中，独生子女按照每月3000元的标准定额扣除;非独生子女与兄弟姐妹分摊每月3000元的扣除额度，每人分摊的额度不能超过每月1500元。 \u3000\u3000'
LONG = '各省、自治区、直辖市人民政府，国务院各部委、各直属机构：\n\u3000\u3000为进一步减轻家庭生育养育和赡养老人的支出负担，依据《中华人民共和国个人所得税法》有关规定，国务院决定，提高3岁以下婴幼儿照护等三项个人所得税专项附加扣除标准。现将有关事项通知如下：\n\u3000\u3000一、3岁以下婴幼儿照护专项附加扣除标准，由每个婴幼儿每月1000元提高到2000元。\n\u3000\u3000二、子女教育专项附加扣除标准，由每个子女每月1000元提高到2000元。\n\u3000\u3000三、赡养老人专项附加扣除标准，由每月2000元提高到3000元。其中，独生子女按照每月3000元的标准定额扣除;非独生子女与兄弟姐妹分摊每月3000元的扣除额度，每人分摊的额度不能超过每月1500元。\n\u3000\u3000四、3岁以下婴幼儿照护、子女教育、赡养老人专项附加扣除涉及的其他事项，按照《个人所得税专项附加扣除暂行办法》有关规定执行。\n\u3000\u3000五、上述调整后的扣除标准自2023年1月1日起实施。'

TITLE = "国务院关于提高个人所得税有关专项附加扣除标准的通知"
URL = "https://www.gov.cn/zhengce/content/2023-08/31/content_1001.htm"


def _article(text):
    return {
        "文章标题": TITLE, "源网址": URL, "文章Id": "gov-2023-13",
        "发文字号": "国发〔2023〕13号", "发布日期": "2023年08月31日",
        "段落": [{"内容": text}], "检索通道": "深知可信搜索",
    }


def _run(inputs):
    td = Path(tempfile.mkdtemp(prefix="merge-superset-"))
    files = []
    for i, text in enumerate(inputs):
        f = td / f"in{i}.json"
        f.write_text(json.dumps({"content": {"data": {"检索文章": [_article(text)], "policyFiles": []}}},
                                ensure_ascii=False), encoding="utf-8")
        files.append(str(f))
    run = td / "run"
    cmd = [sys.executable, str(MERGE), "--run", str(run), "--output", "merged.json"]
    for i, f in enumerate(files):
        cmd += ["--input", f, "--search-key", f"路{i + 1}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-500:]
    arts = json.loads((run / "merged.json").read_text(encoding="utf-8"))["content"]["data"]["检索文章"]
    return [a for a in arts if "专项附加扣除标准的通知" in (a.get("文章标题") or "")]


FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f" | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def text_of(arts):
    return "".join(p.get("内容", "") for a in arts for p in (a.get("段落") or []))


print("[1] 短→长（双路正序）→ 保留长段 401 字")
arts = _run([SHORT, LONG])
t = text_of(arts)
check("1 篇 / 1 段", len(arts) == 1 and len(arts[0].get("段落") or []) == 1)
check("含「四、」「五、」", "四、" in t and "五、" in t)
check("长度 401", len(t) == 401, str(len(t)))
check("含实施日期", "2023年1月1日起实施" in t)

print("[2] 长→短（双路反序）→ 同样保留长段")
arts = _run([LONG, SHORT])
t = text_of(arts)
check("1 段 / 401 字 / 四五在", len(arts) == 1 and len(arts[0].get("段落") or []) == 1 and len(t) == 401 and "五、" in t, str(len(t)))

print("[3] 单路长稿 → 全文（401 字含四五）")
arts = _run([LONG])
check("单路长稿 401 字含四、五", len(text_of(arts)) == 401 and "五、" in text_of(arts))

print("[4] 标题污染超集（多出部分≤40字、无句末标点）→ 仍应丢长段保留短段")
short2 = "（一）本办法适用于本市行政区域内所有房屋租赁活动的监督管理。"
long2 = "第三章 附则 " + short2
arts = _run([short2, long2])
t = text_of(arts)
check("污染超集被丢弃，留短段", len(arts) == 1 and t == short2 and len(arts[0].get("段落") or []) == 1, t[:80])

print()
if FAILS:
    print("结果：失败 " + str(len(FAILS)) + " 项：" + ", ".join(FAILS))
    sys.exit(1)
print("结果：11 通过，0 失败")
