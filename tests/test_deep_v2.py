#!/usr/bin/env python3
"""1.8.5 深度搜索 V2 转换口径：检索文章优先、common 不重复计、内部分组反查、同 URL 去重。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import deep_convert as dc  # noqa: E402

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


def art(aid, title, url=None, excerpt="正文内容"):
    a = {"文章Id": aid, "文章标题": title, "段落": [{"id": 1, "内容": excerpt}]}
    if url:
        a["源网址"] = url
    return a


def v2_payload():
    """构造 V2 形态：检索文章含 common（重复出现），searches 提供分组来源。"""
    q1_a = art("A1", "材料一", "https://a.gov.cn/1")
    q1_b = art("A2", "材料二", "https://a.gov.cn/2")
    q2_a = art("A3", "材料三", "https://a.gov.cn/3")
    common = art("A4", "公共材料", "https://a.gov.cn/4")
    return {
        "data": {
            "检索文章": [dict(q1_a), dict(q1_b), dict(q2_a), dict(common)],
            "searches": [
                {"query": "深圳市公租房申请条件", "areas": ["深圳市"], "result": [q1_a, q1_b, common]},
                {"query": "深圳市公租房最新规定", "areas": ["深圳市"], "result": [q2_a, common]},
            ],
            "common_articles": [dict(common), dict(common)],  # 官方会重复列出
            "policyFiles": [{"title": "某办法"}],
        }
    }


def main():
    print("== 检索文章优先（不被 searches 拼接覆盖）==")
    out = dc.convert(v2_payload())["content"]["data"]["检索文章"]
    check("输出篇数 = 检索文章篇数", len(out) == 4, f"实际 {len(out)}")
    check("未把 common 重复计入", len(out) < 7, f"实际 {len(out)}")

    print("== 分组反查 ==")
    by_title = {a.get("文章标题"): a for a in out}
    check("子查询命中分组", by_title.get("材料一", {}).get("搜索条件", "").startswith("深圳市"),
          by_title.get("材料一", {}).get("搜索条件"))
    check("公共文章归「多查询公共」", by_title.get("公共材料", {}).get("搜索条件") == "多查询公共",
          by_title.get("公共材料", {}).get("搜索条件"))

    print("== 同 URL 去重但保留分组 ==")
    p = v2_payload()
    dup = art("A1", "材料一", "https://a.gov.cn/1")
    p["data"]["检索文章"].append(dup)  # 同 URL 重复出现
    out2 = dc.convert(p)["content"]["data"]["检索文章"]
    check("同 URL 不重复输出", len(out2) == 4, f"实际 {len(out2)}")
    check("去重后仍有分组", all(a.get("搜索条件") for a in out2), [a.get("搜索条件") for a in out2])

    print("== 检索通道打标 ==")
    check("检索通道=深知深度搜索",
          all(a.get("检索通道") == dc.DEEP_CHANNEL for a in out), [a.get("检索通道") for a in out])

    print("== v3 历史产物回落兼容 ==")
    v3 = {"data": {"searches": [{"query": "北京公积金提取", "areas": ["北京"],
                                 "result": [art("B1", "旧材料", "https://b.gov.cn/1")]}],
                   "common_articles": []}}
    out3 = dc.convert(v3)["content"]["data"]["检索文章"]
    check("v3 产物仍可转换", len(out3) == 1, len(out3))
    check("v3 分组沿用 query", out3[0].get("搜索条件", "").startswith("北京"),
          out3[0].get("搜索条件"))

    print("== 检索文章优先于 searches（两者不一致时）==")
    p2 = v2_payload()
    p2["data"]["检索文章"] = [art("Z1", "只在此处", "https://z.gov.cn/1")]
    out4 = dc.convert(p2)["content"]["data"]["检索文章"]
    check("以检索文章为准", len(out4) == 1 and out4[0].get("文章标题") == "只在此处",
          [a.get("文章标题") for a in out4])

    print("== policyFiles 透传 ==")
    res = dc.convert(v2_payload())
    check("policyFiles 保留", len(res["content"]["data"]["policyFiles"]) == 1)
    check("search_meta 标记 deep_converted", res["search_meta"]["deep_converted"] is True)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
