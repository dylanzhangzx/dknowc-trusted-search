#!/usr/bin/env python3
"""可信搜索编排器：离线单测（不访问网络）。"""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


def load():
    spec = importlib.util.spec_from_file_location("search_orchestrator", SCRIPTS / "search_orchestrator.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def main():
    m = load()
    print("== 地域匹配 ==")
    check("北京市 匹配 北京市", m.region_matches("北京市", "北京市"))
    check("广东省深圳市 匹配 深圳市", m.region_matches("广东省深圳市", "深圳市"))
    check("四川省成都市 匹配 四川省", m.region_matches("四川省成都市", "四川省"))
    check("北京市 不匹配 深圳市", not m.region_matches("北京市", "深圳市"))
    check("空地域不匹配", not m.region_matches("", "北京市"))

    print("== 审计：地域 + 关键词 + 标题 ==")
    arts = [
        {"文章Id": "a", "办理地域": "北京市", "文章标题": "北京市灵活就业人员公积金缴存办法",
         "段落": [{"内容": "灵活就业人员可以缴存公积金。"}]},
        {"文章Id": "b", "办理地域": "北京市", "文章标题": "北京市住房公积金年度缴存通知",
         "段落": [{"内容": "调整缴存基数。"}]},
        {"文章Id": "c", "办理地域": "上海市", "文章标题": "上海市人才落户政策",
         "段落": [{"内容": "人才引进落户条件。"}]},
    ]
    a = m.audit(arts, ["北京市"], ["灵活就业", "公积金"])
    check("北京本地 2 篇", a["by_area"]["北京市"]["local_articles"] == 2)
    check("北京有效 2 篇", a["by_area"]["北京市"]["local_keyword_articles"] == 2)
    check("标题含关键词 2 篇", a["by_area"]["北京市"]["local_title_keyword_articles"] == 2)
    check("无地域缺失", a["missing_regions"] == [])
    check("关键词覆盖 1.0", a["keyword_coverage"] == 1.0)
    a2 = m.audit(arts, ["深圳市"], ["灵活就业"])
    check("深圳缺失", a2["missing_regions"] == ["深圳市"])
    check("缺失地域有效证据 0", a2["effective_evidence"] == 0)
    a3 = m.audit(arts, ["北京市"], ["灵活就业", "商业房产"])
    check("零命中词被记录", a3["zero_hit_keywords"] == ["商业房产"])
    check("标题零命中词被记录", "商业房产" in a3["missing_title_keywords"])

    print("== 计划：地域 × 角色 ==")
    jobs = m.build_jobs(1, "人才落户", ["北京市", "深圳市"], ["policy", "data", "case"], {})
    check("2 地域 × 3 角色 = 6 调用", len(jobs) == 6)
    by = {(j["region"], j["role"]): j for j in jobs}
    check("policy 用 policy 类型", "--search-type" in by[("北京市", "policy")]["args"]
          and "policy" in by[("北京市", "policy")]["args"])
    check("data 用 govSite + govSearch",
          "govSite" in by[("北京市", "data")]["args"] and "govSearch" in by[("北京市", "data")]["args"])
    check("case 用 govSite + govSearch",
          "govSite" in by[("深圳市", "case")]["args"] and "govSearch" in by[("深圳市", "case")]["args"])
    check("角色 query 带地域", by[("深圳市", "policy")]["query"] == "深圳市人才落户政策")
    check("每路显式 service_area", all("--service-area" in j["args"] for j in jobs))
    check("output 唯一", len({j["output"] for j in jobs}) == 6)
    n = m.build_jobs(1, "政务服务效能提升", [], ["policy"], {},)
    check("全国不传 service_area", "service_area" not in n[0]["args"] and n[0]["query"] == "政务服务效能提升政策")
    ov = m.build_jobs(1, "政务服务效能提升", ["北京市"], ["policy"],
                      {"policy": "我国{topic}政策"})[0]
    check("query override 生效", ov["query"] == "我国政务服务效能提升政策")

    print("== 补搜：只补缺口且有上限 ==")
    audits = {
        "missing_regions": ["深圳市"],
        "keyword_hits": {"灵活就业": 0, "公积金": 2},
        "keyword_title_hits": {"灵活就业": 0, "公积金": 2},
        "title_keyword_coverage": 0.5,
    }
    seen = set()
    sup = m.make_supplements(2, "灵活就业公积金", ["北京市", "深圳市"], ["policy", "case"], audits, seen, limit=4)
    check("补搜有上限", len(sup) <= 4)
    check("补搜 query 不重复", len({j["query"] for j in sup}) == len(sup))
    check("缺口词进入补搜", any("灵活就业" in j["query"] for j in sup))
    check("缺地域进入补搜", any(j["region"] == "深圳市" for j in sup))

    print("== CLI help ==")
    p = subprocess.run([sys.executable, str(SCRIPTS / "search_orchestrator.py"), "--help"],
                       capture_output=True, text=True)
    check("help 可运行", p.returncode == 0 and "--max-rounds" in p.stdout)

    print("== trusted_search 可选参数（dry-run，不联网） ==")
    cmd = [sys.executable, str(SCRIPTS / "trusted_search.py"), "北京住房公积金",
           "--service-area", "北京市", "--policy-label", "政策/主题标签/城乡建设、环境保护/城乡建设（含住房）",
           "--validity-filter", "--dry-run", "--show-payload"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    check("可选参数 dry-run 成功", p.returncode == 0, p.stderr[-200:])
    check("payload 含 policyLabels", '"policyLabels"' in p.stdout and "城乡建设（含住房）" in p.stdout)
    check("payload 含 validityFilter", '"validityFilter": true' in p.stdout)
    p2 = subprocess.run([sys.executable, str(SCRIPTS / "trusted_search.py"), "北京住房公积金",
                         "--service-area", "北京市", "--dry-run", "--show-payload"],
                        capture_output=True, text=True)
    check("默认 payload 不带实验字段", p2.returncode == 0 and '"policyLabels"' not in p2.stdout
          and '"validityFilter"' not in p2.stdout)

    print("== 默认路由文案回归 ==")
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    ref = (ROOT / "reference" / "search_orchestration.md").read_text(encoding="utf-8")
    check("无旧自动深搜默认句",
          "复杂问题即便用户未明说也按分级自动走深度搜索" not in skill
          and "复杂问题按分级自动走 `deep_query.py` 深度搜索优先" not in skill)
    check("默认不因复杂自动深搜", "默认不因“问题复杂”自动深搜" in skill
          or "默认不因“问题复杂”自动走深搜" in skill)
    check("深搜最后兜底", "深搜作为最后兜底" in skill or "深度最后兜底" in skill)
    check("用户明确深搜例外保留", "用户明确说“深度搜索" in skill
          and "直接调用 `scripts/deep_query.py`" in skill)
    check("生产补搜 provider-neutral", "不指定提供方" in ref and "宿主 Agent" in ref)
    check("MaaS 只是可选", "可选 API/回退" in ref and "不把 MaaS" in ref)

    print("== 公开包内部术语清理 ==")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    forbidden = ["JEV", "DJEV", "gateway", "multi-search", "doc-writer", "A/B",
                 "A 线", "B 线", "T5", "T6", "候选（未发布）", "候选版本", "未发布"]
    check("SKILL 无内部术语", not any(t in skill for t in forbidden), [t for t in forbidden if t in skill])
    check("reference 无内部术语", not any(t in ref for t in forbidden), [t for t in forbidden if t in ref])
    check("README 无内部术语", not any(t in readme for t in forbidden), [t for t in forbidden if t in readme])
    check("SKILL 无候选/未发布状态", "候选" not in skill.split("### 检索编排", 1)[1].split("\n### ", 1)[0])
    check("轮次口径统一（首轮 + 1 次补搜）",
          "首轮 + 1 次补搜" in skill and "首轮 + 1 次补搜" in ref and "首轮 + 1 次补搜" in readme)
    check("失败重试文档承诺", "单独串行重试一次" in skill and "单独串行重试一次" in ref
          and "单独串行重试一次" in readme)

    print("== 失败重试与 quota 停止（mock，不联网） ==")
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="orchestrator-retry-"))
    jobs = [
        {"round": 1, "route": "r1_policy_bj", "role": "policy", "region": "北京市",
         "query": "q1", "output": "a.json", "args": ["q1"]},
        {"round": 1, "route": "r1_data_bj", "role": "data", "region": "北京市",
         "query": "q2", "output": "b.json", "args": ["q2"]},
    ]

    def item(route, ok, n=0, error=None, quota=False):
        return {"route": route, "ok": ok, "n": n, "error": error,
                "exit": 0 if ok else 1, "elapsed_ms": 5,
                "api_ms": 1 if ok else None, "quota_stop": quota,
                "rate_limited": False, "duplicate_of": None}

    calls = []
    original_run_batch = m.run_batch

    def fake_run_batch(run_dir, batch_jobs, round_no, jobs_limit, timeout, tag=""):
        calls.append({"routes": [j["route"] for j in batch_jobs],
                      "jobs_limit": jobs_limit, "tag": tag})
        if tag == "retry":
            return 0, {"ok": True, "quota_stop": False,
                       "results": [item(j["route"], True, 2) for j in batch_jobs]}, 0.1
        return 1, {"ok": False, "quota_stop": False,
                   "results": [item("r1_policy_bj", False, error="boom"),
                               item("r1_data_bj", True, 3)]}, 0.2

    m.run_batch = fake_run_batch
    try:
        out, info = m.retry_failed_jobs(
            tmp, jobs,
            {"ok": False, "quota_stop": False,
             "results": [item("r1_policy_bj", False, error="boom"),
                         item("r1_data_bj", True, 3)]}, 1, 10)
        check("非额度失败路触发一次串行重试",
              len(calls) == 1 and calls[0]["routes"] == ["r1_policy_bj"]
              and calls[0]["jobs_limit"] == 1 and calls[0]["tag"] == "retry", calls)
        check("只重试失败路且结果合并",
              out["ok"] is True and out["results"][0]["ok"] is True
              and out["results"][1]["ok"] is True and info["attempted"] == 1
              and out["results"][0]["n"] == 2, out)
        check("重试后固定 summary 保留合并视图",
              "r1_policy_bj" in (tmp / "search_batch_summary.json").read_text(encoding="utf-8"))

        calls.clear()
        _, info2 = m.retry_failed_jobs(
            tmp, jobs,
            {"ok": True, "quota_stop": False,
             "results": [item("r1_policy_bj", True, 2), item("r1_data_bj", True, 3)]}, 1, 10)
        check("全部成功不重试", calls == [] and info2["attempted"] == 0, calls)

        calls.clear()
        s3 = {"ok": False, "quota_stop": True,
              "results": [item("r1_policy_bj", False, error="quota", quota=True),
                          item("r1_data_bj", True, 3)]}
        _, info3 = m.retry_failed_jobs(tmp, jobs, s3, 1, 10)
        check("quota_stop 整批停不重试",
              calls == [] and info3.get("skipped") == "quota_exhausted"
              and s3["quota_stop"] is True, info3)

        calls.clear()
        s4 = {"ok": False, "quota_stop": False,
              "results": [item("r1_policy_bj", False, error="quota", quota=True),
                          item("r1_data_bj", True, 3)]}
        _, info4 = m.retry_failed_jobs(tmp, jobs, s4, 1, 10)
        check("单路 quota 不重试且整批停",
              calls == [] and info4.get("quota_stop") is True
              and s4["quota_stop"] is True, info4)

        calls.clear()

        def fake_fail_retry(run_dir, batch_jobs, round_no, jobs_limit, timeout, tag=""):
            calls.append({"routes": [j["route"] for j in batch_jobs], "tag": tag})
            return 1, {"ok": False, "quota_stop": False,
                       "results": [item(j["route"], False, error="still failing")
                                   for j in batch_jobs]}, 0.1

        m.run_batch = fake_fail_retry
        s5 = {"ok": False, "quota_stop": False,
              "results": [item("r1_policy_bj", False, error="boom"),
                          item("r1_data_bj", True, 3)]}
        out5, info5 = m.retry_failed_jobs(tmp, jobs, s5, 1, 10)
        check("重试仍失败也只试一次",
              len(calls) == 1 and out5["ok"] is False and info5["attempted"] == 1, calls)
    finally:
        m.run_batch = original_run_batch

    print("== 用户可见分组标签（不泄露内部 route） ==")
    label_jobs = [
        {"route": "r1_policy_北京市", "role": "policy", "region": "北京市"},
        {"route": "r1_data_", "role": "data", "region": ""},
        {"route": "r2_case_深圳市_supp", "role": "case", "region": "深圳市", "supplement": True},
    ]
    labels = [m.user_search_key(j) for j in label_jobs]
    check("分组标签为内容标签",
          labels == ["政策依据·北京市", "数据进展·全国", "补充检索·经验案例·深圳市"], labels)
    check("分组标签不含内部 route",
          all("r1_" not in x and "r2_" not in x and "_supp" not in x for x in labels), labels)

    import contextlib
    import io
    import json
    tmp2 = Path(tempfile.mkdtemp(prefix="orchestrator-group-"))

    def fake_ok_batch(run_dir, batch_jobs, round_no, jobs_limit, timeout, tag=""):
        results = []
        for j in batch_jobs:
            art = {
                "文章Id": "id-" + j["route"],
                "文章标题": "测试材料·" + j["role"],
                "源网址": "https://example.gov.cn/" + j["route"],
                "办理地域": "北京市",
                "段落": [{"内容": "测试关键词内容"}],
            }
            (run_dir / j["output"]).write_text(
                json.dumps({"content": {"data": {"检索文章": [art]}}}, ensure_ascii=False),
                encoding="utf-8")
            results.append({
                "route": j["route"], "ok": True, "n": 1, "error": None, "exit": 0,
                "elapsed_ms": 1, "api_ms": 1, "quota_stop": False,
                "rate_limited": False, "duplicate_of": None,
            })
        return 0, {"ok": True, "quota_stop": False, "results": results}, 0.01

    old_argv = sys.argv
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    m.run_batch = fake_ok_batch
    try:
        sys.argv = ["search_orchestrator.py", "--run", str(tmp2), "--topic", "测试主题",
                    "--area", "北京市", "--keyword", "测试关键词", "--max-rounds", "1",
                    "--jobs", "2"]
        with contextlib.redirect_stdout(io.StringIO()):
            rc = m.main()
    finally:
        sys.argv = old_argv
        m.run_batch = original_run_batch
    check("编排 main 正常返回", rc == 0, rc)
    merged = json.loads((tmp2 / "merged_all.json").read_text(encoding="utf-8"))
    keys = [a.get("搜索条件") for a in merged["content"]["data"]["检索文章"]]
    check("合并产物分组为用户内容标签",
          bool(keys) and all(k and not k.startswith("r1_") and "_supp" not in k for k in keys), keys)
    check("合并产物包含用户可读政策依据标签",
          any(str(k).startswith("政策依据·北京市") for k in keys), keys)
    import build_report_input as bri
    mapped = [bri.map_merged_article(a) for a in merged["content"]["data"]["检索文章"]]
    check("报告映射分组标签不含内部 route",
          all(not str(x.get("检索分组", "")).startswith("r1_") for x in mapped),
          [x.get("检索分组") for x in mapped])
    import render_trace_html as rt
    check("HTML 分组标签保留用户内容标签",
          all(rt.user_facing_text(str(k)) == k for k in keys), keys)

    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
