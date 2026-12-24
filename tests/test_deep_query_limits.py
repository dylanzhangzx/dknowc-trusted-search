#!/usr/bin/env python3
"""1.8.15 · DW-0545 大结果治理：--max-articles / --slim / 字段归一 / >200k 强制 --output。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import deep_query as dq  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def art(key, extra):
    a = {"文章Id": key, "文章标题": key, "段落": [{"id": 1, "内容": key}]}
    a.update(extra)
    return a


def sample():
    return {"data": {
        "traceId": "t1", "用户问题": "q", "文章数量": 4,
        "检索文章": [art("A", {"办理地域": "杭州市"}), art("B", {"发文字号": "某〔2025〕1号"}),
                    art("C", {}), art("D", {"数据权威性": "权威"})],
        "searches": [
            {"query": "q1", "areas": ["杭州市"], "result": [art("A", {"办理地域": "杭州市"}), art("B", {})]},
            {"query": "q2", "areas": ["杭州市"], "result": [art("C", {}), art("D", {})]},
        ],
        "common_articles": [art("E", {"screenShotPath": "s"})],
        "policyFiles": [{"title": "p"}],
        "knowledgeBase": {"x": 1}, "recommendationItems": [1, 2],
        "warnings": [], "stopReason": "done",
    }}


def main():
    print("== 字段归一：三处文章数组同一套字段 ==")
    b = sample()
    dq.normalize_article_schema(b)
    data = b["data"]
    sets = []
    for arr in dq._article_lists(data):
        for a in arr:
            sets.append(tuple(sorted(a)))
    check("所有文章 key 组合为 1 种", len(set(sets)) == 1, f"{len(set(sets))} 种")
    a = data["检索文章"][0]
    check("缺失字段补空串（发文字号）", a.get("发文字号") == "")
    check("缺失字段补空列表（文件标签）", a.get("文件标签") == [])
    check("已有值不被覆盖", data["检索文章"][1].get("发文字号") == "某〔2025〕1号")

    print("== --max-articles：三处同步截断 ==")
    b = dq.apply_max_articles(sample(), 2)
    d = b["data"]
    check("检索文章 4→2", len(d["检索文章"]) == 2)
    check("每路 result 4→2", all(len(s["result"]) == 2 for s in d["searches"]))
    check("common_articles 1→1", len(d["common_articles"]) == 1)
    check("_truncated 记录前后数", d["_truncated"] == {"max_articles": 2, "before": 4, "after": 2}, d.get("_truncated"))

    print("== --slim：去大块保留核心 ==")
    b = dq.slim_body(sample())
    d = b["data"]
    check("slim 保留 检索文章", len(d["检索文章"]) == 4)
    check("slim 去掉 searches[].result", all("result" not in s for s in d["searches"]))
    check("slim searches 留 query/result_count", d["searches"][0].get("result_count") == 2)
    check("slim 去掉 common_articles/policyFiles", "common_articles" not in d and "policyFiles" not in d)
    check("slim 标记", d.get("_slim") is True)

    print("== >200k stdout guard ==")
    small = "x" * 10
    big = "x" * (dq.MAX_STDOUT_CHARS + 1)
    check("小 JSON 无 output 放行", dq.stdout_guard(small, False) is None)
    check("大 JSON 无 output 拦截", dq.stdout_guard(big, False) is not None)
    check("大 JSON 有 --output 放行", dq.stdout_guard(big, True) is None)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
