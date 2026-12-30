#!/usr/bin/env python3
"""可信搜索编排器（不改变 V2 接口与已有单路语义）。

解决三类 Skill 侧问题：
1. 多地域问题不能塞进一个 service_area：按地域拆成每次单地域调用；
2. 政策/数据/案例三路混在一个 query 里：按角色分别走 policy / govSite+govSearch；
3. 单轮返回不等于覆盖：调用后做地域+关键词+标题覆盖审计，缺口才有限补搜；
   仍不达标时只输出“建议回退深度搜索”，默认不自动调用深搜。

复用现有 search_batch.py（并发默认 3、上限 4、参数去重、quota 整批停、
非 quota 限流降级串行）与 merge_search_results.py（标题+URL 合并式去重）。
编排层对非额度失败的失败路单独串行重试一次；quota_exhausted=true 整批停且不重试。

示例：
  python3 scripts/search_orchestrator.py --run "$RUN" \
    --topic "灵活就业人员住房公积金缴存" --area 北京市 \
    --keyword 灵活就业 --keyword 公积金 --keyword 缴存
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
ROLE_SPECS = {
    "policy": {"search_type": "policy", "channel": "", "suffix": "政策", "extra": "政策 通知 办法"},
    "data": {"search_type": "govSite", "channel": "govSearch", "suffix": "情况", "extra": "情况 数据"},
    "case": {"search_type": "govSite", "channel": "govSearch", "suffix": "做法", "extra": "案例 经验 做法"},
}
ROLE_ORDER = ("policy", "data", "case")
ROLE_LABELS = {"policy": "政策依据", "data": "数据进展", "case": "经验案例"}
SAFE = re.compile(r"[^\w\u4e00-\u9fff-]+")


def safe_name(text: str) -> str:
    return (SAFE.sub("_", text).strip("_") or "national")[:40]


def compact_query(*parts: str) -> str:
    """拼 query 并去掉重复 token，避免“做法 做法 案例”之类的自我稀释。"""
    tokens: list[str] = []
    for part in parts:
        for tok in str(part or "").split():
            if tok and tok not in tokens:
                tokens.append(tok)
    return " ".join(tokens)


def user_search_key(job: dict) -> str:
    """面向用户的检索分组标签；不得把内部 route（如 r1_policy_北京市）传入报告。"""
    role = ROLE_LABELS.get(str(job.get("role") or ""), "检索")
    region = str(job.get("region") or "").strip() or "全国"
    base = f"{role}·{region}"
    if job.get("supplement") or str(job.get("route") or "").endswith("_supp"):
        return f"补充检索·{base}"
    return base


def article_key(art: dict) -> str:
    aid = str(art.get("文章Id") or art.get("articleId") or "").strip()
    if aid:
        return "id:" + aid
    title = re.sub(r"\s+", "", str(art.get("文章标题") or art.get("title") or ""))
    url = str(art.get("源网址") or art.get("url") or "").strip().split("#")[0].rstrip("/")
    return "tu:" + title + "|" + url


def extract_articles(path: Path) -> list[dict]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    data = (d.get("content") or {}).get("data") if isinstance(d.get("content"), dict) else d.get("data")
    if not isinstance(data, dict):
        data = d if isinstance(d, dict) else {}
    arts = data.get("检索文章") or data.get("articles") or []
    return [a for a in arts if isinstance(a, dict)]


def article_text(art: dict) -> str:
    parts = [str(art.get("文章标题") or art.get("title") or "")]
    for p in art.get("段落") or art.get("paragraphs") or []:
        if isinstance(p, dict):
            parts.append(str(p.get("内容") or p.get("content") or ""))
    return "\n".join(parts)


def region_matches(actual: str, target: str) -> bool:
    actual = str(actual or "").strip()
    target = str(target or "").strip()
    if not target:
        return False
    if not actual:
        return False
    if target in actual or actual in target:
        return True
    return target.rstrip("省市自治区") in actual


def default_keywords(topic: str) -> list[str]:
    """从 topic 提取保守关键词；建议调用方显式 --keyword。"""
    t = re.sub(r"(政策|情况|做法|案例|经验|差异|比较|研究|报告|工作)$", "", topic.strip())
    chunks = [x for x in re.split(r"[\s、，,；;和及与/]+", t) if len(x) >= 2]
    out: list[str] = []
    for c in chunks:
        if c not in out:
            out.append(c)
    return out or [topic.strip()]


def load_all(run_dir: Path, job_records: list[dict]) -> tuple[list[dict], dict]:
    by_key: dict[str, dict] = {}
    raw_total = 0
    for j in job_records:
        p = run_dir / j["output"]
        for a in extract_articles(p):
            raw_total += 1
            k = article_key(a)
            if k not in by_key:
                by_key[k] = a
    return list(by_key.values()), {"raw_articles": raw_total, "unique_articles": len(by_key)}


def audit(articles: list[dict], areas: list[str], keywords: list[str]) -> dict:
    texts = {article_key(a): article_text(a) for a in articles}
    title_texts = {article_key(a): str(a.get("文章标题") or "") for a in articles}
    kw_hits, kw_title_hits, kw_paragraph_hits = {}, {}, {}
    for kw in keywords:
        kw_hits[kw] = sum(1 for a in articles if kw in texts[article_key(a)])
        kw_title_hits[kw] = sum(1 for a in articles if kw in title_texts[article_key(a)])
        kw_paragraph_hits[kw] = sum(
            1 for a in articles
            if kw in texts[article_key(a)] and kw not in title_texts[article_key(a)]
        )
    covered = [k for k in keywords if kw_hits[k] > 0]
    title_covered = [k for k in keywords if kw_title_hits[k] > 0]
    by_area = {}
    for area in areas:
        local = [a for a in articles if region_matches(a.get("办理地域"), area)]
        local_with_kw = [a for a in local if any(k in article_text(a) for k in keywords)]
        local_title_with_kw = [a for a in local if any(k in str(a.get("文章标题") or "") for k in keywords)]
        by_area[area] = {
            "local_articles": len(local),
            "local_keyword_articles": len(local_with_kw),
            "local_title_keyword_articles": len(local_title_with_kw),
            "local_titles": [str(a.get("文章标题") or "")[:80] for a in local[:6]],
        }
    if areas:
        effective = sum(v["local_keyword_articles"] for v in by_area.values())
    else:
        effective = sum(1 for a in articles if any(k in texts[article_key(a)] for k in keywords))
    missing_regions = [a for a in areas if by_area[a]["local_articles"] == 0]
    zero_hit_keywords = [k for k in keywords if kw_hits[k] == 0]
    missing_title_keywords = [k for k in keywords if kw_title_hits[k] == 0]
    return {
        "article_count": len(articles),
        "keywords": keywords,
        "keyword_hits": kw_hits,
        "keyword_title_hits": kw_title_hits,
        "keyword_paragraph_only_hits": kw_paragraph_hits,
        "keyword_coverage": round(len(covered) / max(1, len(keywords)), 3),
        "title_keyword_coverage": round(len(title_covered) / max(1, len(keywords)), 3),
        "by_area": by_area,
        "missing_regions": missing_regions,
        "zero_hit_keywords": zero_hit_keywords,
        "missing_title_keywords": missing_title_keywords,
        "effective_evidence": effective,
    }


def build_jobs(round_no: int, topic: str, areas: list[str], roles: list[str],
               overrides: dict, supplements: list[dict] | None = None) -> list[dict]:
    jobs = []
    if supplements is not None:
        jobs.extend(supplements)
        return jobs
    regions = areas or [""]
    for area in regions:
        for role in roles:
            spec = ROLE_SPECS[role]
            region = area or "national"
            if overrides.get(role):
                q = overrides[role].format(area=area, topic=topic)
            else:
                q = f"{area}{topic}{spec['suffix']}" if area else f"{topic}{spec['suffix']}"
            args = [q, "--search-type", spec["search_type"]]
            if spec["channel"]:
                args += ["--search-channel", spec["channel"]]
            if area:
                args += ["--service-area", area]
            jobs.append({
                "round": round_no,
                "route": f"r{round_no}_{role}_{region}",
                "role": role, "region": area, "query": q,
                "output": f"r{round_no}_{role}_{safe_name(region)}.json",
                "args": args,
            })
    return jobs


def make_supplements(round_no: int, topic: str, areas: list[str], roles: list[str],
                     audit_result: dict, existing_queries: set[str], limit: int = 6) -> list[dict]:
    """只补缺口：地域 0 本地结果、关键词 0 命中、标题覆盖过低。"""
    jobs: list[dict] = []
    missing_regions = list(audit_result.get("missing_regions") or [])
    missing_kws = [k for k, n in audit_result["keyword_hits"].items() if n == 0]
    title_missing = [k for k, n in audit_result["keyword_title_hits"].items() if n == 0]
    regions = missing_regions or (areas or [""])

    def add(role: str, area: str, q: str):
        if len(jobs) >= limit or q in existing_queries:
            return
        spec = ROLE_SPECS[role]
        args = [q, "--search-type", spec["search_type"]]
        if spec["channel"]:
            args += ["--search-channel", spec["channel"]]
        if area:
            args += ["--service-area", area]
        region = area or "national"
        jobs.append({
            "round": round_no,
            "route": f"r{round_no}_{role}_{region}_supp",
            "role": role, "region": area, "query": q,
            "supplement": True,
            "output": f"r{round_no}_{role}_{safe_name(region)}_supp_{len(jobs)+1}.json",
            "args": args,
        })
        existing_queries.add(q)

    # 地域缺口优先：该地域按角色补一次更宽的 query。
    for area in missing_regions:
        for role in roles:
            add(role, area, compact_query(f"{area}{topic}", ROLE_SPECS[role]["suffix"], ROLE_SPECS[role]["extra"]))

    # 关键词缺口：用缺失词做精确补搜（优先 policy；标题缺口用 case/govSite 经验做法）。
    for kw in missing_kws:
        for area in regions:
            add("policy", area, compact_query(f"{area}{topic}", kw))
    for kw in title_missing:
        if kw in missing_kws:
            continue
        for area in regions:
            add("case", area, compact_query(f"{area}{topic}", kw, "做法 案例"))

    # 关键词都出现但都只在段落、标题覆盖为 0：补一条标题式/案例式查询。
    if not jobs and audit_result.get("keyword_hits") and audit_result.get("title_keyword_coverage", 0) == 0:
        for area in regions:
            add("case", area, compact_query(f"{area}{topic}", "经验 做法 案例"))
    return jobs


def run_batch(run_dir: Path, jobs: list[dict], round_no: int, jobs_limit: int, timeout: int,
              tag: str = "") -> tuple[int, dict, float]:
    plan = {"round": round_no, "jobs": [
        {k: j[k] for k in ("route", "output", "args")} | {"script": "trusted_search"} for j in jobs
    ]}
    plan_suffix = f"{round_no}{tag}"
    plan_path = run_dir / f"orchestrator_plan_r{plan_suffix}.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log_path = run_dir / f"orchestrator_batch_r{plan_suffix}.log"
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, str(HERE / "search_batch.py"), "--run", str(run_dir),
         "--plan", str(plan_path), "--jobs", str(jobs_limit), "--timeout", str(timeout)],
        cwd=str(SKILL_ROOT), capture_output=True, text=True,
        env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    log_path.write_text((p.stdout or "") + "\n---STDERR---\n" + (p.stderr or ""), encoding="utf-8")
    summary = {}
    sp = run_dir / "search_batch_summary.json"
    try:
        summary = json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        pass
    return p.returncode, summary, round(time.perf_counter() - t0, 3)


def retry_failed_jobs(run_dir: Path, jobs: list[dict], summary: dict, round_no: int,
                      timeout: int) -> tuple[dict, dict]:
    """非额度失败路单独串行重试一次；quota 不重试、整批停。

    `search_batch.py` 本身不重试单个 job；这里在编排层补一次串行重试，
    并把重试结果合并回本轮 summary。quota_exhausted=true 时绝不重试。
    """
    results = {str(r.get("route")): r for r in (summary.get("results") or []) if isinstance(r, dict)}
    retry_info: dict = {"attempted": 0, "routes": [], "quota_stop": False}
    if not summary:
        retry_info["skipped"] = "missing_summary"
        return summary, retry_info
    if summary.get("quota_stop"):
        retry_info["skipped"] = "quota_exhausted"
        return summary, retry_info
    quota_routes = [str(r.get("route")) for r in results.values() if r.get("quota_stop")]
    if quota_routes:
        retry_info["skipped"] = "quota_exhausted"
        retry_info["quota_routes"] = quota_routes
        retry_info["quota_stop"] = True
        summary["quota_stop"] = True
        return summary, retry_info

    failed = [j for j in jobs
              if not results.get(j["route"], {}).get("ok") and not j.get("duplicate_of")]
    if not failed:
        return summary, retry_info

    rc, retry_summary, wall = run_batch(run_dir, failed, round_no, 1, timeout, tag="retry")
    retry_results = {str(r.get("route")): r for r in (retry_summary.get("results") or [])
                     if isinstance(r, dict)}
    quota_stop = bool(retry_summary.get("quota_stop")) or rc == 2
    retry_info = {
        "attempted": len(failed),
        "routes": [j["route"] for j in failed],
        "rc": rc,
        "wall_s": wall,
        "quota_stop": quota_stop,
        "ok_routes": [route for route, r in retry_results.items() if r.get("ok")],
        "failed_routes": [route for route, r in retry_results.items() if not r.get("ok")],
    }
    merged = []
    for r in summary.get("results") or []:
        if not isinstance(r, dict):
            continue
        route = str(r.get("route"))
        nr = retry_results.get(route)
        if nr is None:
            merged.append(r)
            continue
        merged.append({
            "route": route, "ok": nr.get("ok"), "n": nr.get("n"), "error": nr.get("error"),
            **{k: v for k, v in nr.items() if k not in ("route", "ok", "n", "error")},
            "retry_attempted": True,
            "original": {"ok": r.get("ok"), "n": r.get("n"),
                         "error": r.get("error"), "exit": r.get("exit")},
        })
    summary["results"] = merged
    summary["ok"] = all(r.get("ok") for r in merged)
    summary["quota_stop"] = bool(summary.get("quota_stop") or quota_stop)
    summary["retry"] = retry_info
    # 固定文件名保留本轮合并后的视图，避免上游看到仅含重试 job 的临时 summary。
    (run_dir / "search_batch_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary, retry_info


def main() -> int:
    ap = argparse.ArgumentParser(description="可信搜索编排：地域拆路 + 三路并发 + 覆盖审计 + 有限补搜")
    ap.add_argument("--run", required=True, help="本次 run 目录（Skill 安装目录之外）")
    ap.add_argument("--topic", required=True, help="规范化主题（不含地域；由 Agent 从用户问题提炼）")
    ap.add_argument("--area", action="append", default=[], help="目标地域，可重复；缺省=全国")
    ap.add_argument("--role", action="append", choices=list(ROLE_ORDER), help="角色，可重复；默认三路全跑")
    ap.add_argument("--keyword", action="append", default=[], help="覆盖审计关键词，可重复")
    ap.add_argument("--query-policy", help="可选：精确覆盖 policy 角色 query（支持 {area}/{topic}）")
    ap.add_argument("--query-data", help="可选：精确覆盖 data 角色 query（支持 {area}/{topic}）")
    ap.add_argument("--query-case", help="可选：精确覆盖 case 角色 query（支持 {area}/{topic}）")
    ap.add_argument("--max-rounds", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--min-keyword-coverage", type=float, default=0.6)
    ap.add_argument("--min-title-coverage", type=float, default=0.6)
    ap.add_argument("--min-evidence", type=int, default=2)
    args = ap.parse_args()

    try:
        from run_paths import resolve_run_dir
        run_dir = resolve_run_dir(args.run)
    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    run_dir.mkdir(parents=True, exist_ok=True)
    roles = [r for r in ROLE_ORDER if r in (args.role or list(ROLE_ORDER))]
    keywords = args.keyword or default_keywords(args.topic)
    overrides = {k: v for k, v in
                 (("policy", args.query_policy), ("data", args.query_data), ("case", args.query_case))
                 if v}

    all_jobs: list[dict] = []
    round_logs: list[dict] = []
    seen_queries: set[str] = set()
    articles: list[dict] = []
    batch_stats: list[dict] = []
    for round_no in range(1, max(1, args.max_rounds) + 1):
        if round_no == 1:
            jobs = build_jobs(round_no, args.topic, args.area, roles, overrides)
        else:
            audit_now = audit(articles, args.area, keywords)
            jobs = make_supplements(round_no, args.topic, args.area, roles, audit_now, seen_queries)
        for j in jobs:
            seen_queries.add(j["query"])
        if not jobs:
            round_logs.append({"round": round_no, "jobs": [], "skipped": "no gaps / no new queries"})
            break
        rc, summary, wall = run_batch(run_dir, jobs, round_no, args.jobs, args.timeout)
        summary, retry_info = retry_failed_jobs(run_dir, jobs, summary, round_no, args.timeout)
        if summary.get("quota_stop"):
            rc = 2
        elif summary.get("ok"):
            rc = 0
        wall_total = round(wall + float(retry_info.get("wall_s") or 0), 3)
        retry_routes = set(retry_info.get("routes") or [])
        by_route = {str(r.get("route")): r for r in (summary.get("results") or []) if isinstance(r, dict)}
        for j in jobs:
            r = by_route.get(j["route"], {})
            p = run_dir / j["output"]
            j["ok"] = r.get("ok")
            j["elapsed_ms"] = r.get("elapsed_ms")
            j["api_ms"] = r.get("api_ms")
            j["articles"] = r.get("n")
            j["bytes"] = p.stat().st_size if p.exists() else 0
            j["error"] = r.get("error")
            j["retry_attempted"] = j["route"] in retry_routes
        batch_stats.append({"round": round_no, "rc": rc, "wall_s": wall_total,
                            "quota_stop": summary.get("quota_stop"),
                            "serial_fallback": summary.get("serial_fallback"),
                            "retry": retry_info})
        all_jobs.extend(jobs)
        articles, agg = load_all(run_dir, all_jobs)
        aud = audit(articles, args.area, keywords)
        round_logs.append({"round": round_no, "jobs": [
            {"role": j["role"], "region": j["region"] or "national", "query": j["query"],
             "output": j["output"], "bytes": j["bytes"], "articles": j["articles"],
              "elapsed_ms": j["elapsed_ms"], "ok": j["ok"], "error": j["error"],
              "retry_attempted": j.get("retry_attempted", False),
              "search_key": user_search_key(j)} for j in jobs], "rc": rc,
            "wall_s": wall_total, "retry": retry_info,
            "raw_articles": agg["raw_articles"],
            "unique_articles": agg["unique_articles"], "audit": aud})
        if rc == 2 or summary.get("quota_stop"):
            break  # quota：停止，不重试

    final_audit = audit(articles, args.area, keywords)
    reasons: list[str] = []
    if final_audit["missing_regions"]:
        reasons.append("目标地域无本地证据：" + "、".join(final_audit["missing_regions"]))
    if final_audit["zero_hit_keywords"]:
        reasons.append("关键词完全未命中：" + "、".join(final_audit["zero_hit_keywords"]))
    if final_audit["keyword_coverage"] < args.min_keyword_coverage:
        reasons.append(f"关键词覆盖率 {final_audit['keyword_coverage']} < {args.min_keyword_coverage}")
    if final_audit["title_keyword_coverage"] < args.min_title_coverage:
        reasons.append(f"标题关键词覆盖率 {final_audit['title_keyword_coverage']} < {args.min_title_coverage}")
    if final_audit["effective_evidence"] < args.min_evidence:
        reasons.append(f"有效证据 {final_audit['effective_evidence']} < {args.min_evidence}")
    fallback = {"recommended": bool(reasons), "reasons": reasons,
                "note": "默认只给出建议，不自动调用深搜；由 Agent 确认证据缺口后决定。"}

    # 最终合并（标题+URL+句子指纹去重，与现有报告链路共用）。
    merged_path = run_dir / "merged_all.json"
    merge_ok = False
    if all_jobs:
        cmd = [sys.executable, str(HERE / "merge_search_results.py")]
        for j in all_jobs:
            p = run_dir / j["output"]
            if p.exists():
                cmd += ["--input", str(p), "--search-key", user_search_key(j)]
        cmd += ["--run", str(run_dir), "--output", "merged_all.json"]
        mp = subprocess.run(cmd, cwd=str(SKILL_ROOT), capture_output=True, text=True,
                            env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"})
        (run_dir / "orchestrator_merge.log").write_text((mp.stdout or "") + "\n---STDERR---\n" + (mp.stderr or ""), encoding="utf-8")
        merge_ok = mp.returncode == 0 and merged_path.exists()
        if merge_ok:
            final_audit["merged_articles"] = len(extract_articles(merged_path))

    result = {
        "schema": "trusted-search-orchestration/1",
        "topic": args.topic, "areas": args.area, "roles": roles, "keywords": keywords,
        "jobs_limit": args.jobs, "max_rounds": args.max_rounds,
        "rounds": round_logs,
        "batch": batch_stats,
        "final_audit": final_audit,
        "fallback": fallback,
        "artifacts": {"merged": str(merged_path) if merge_ok else None,
                      "summary": str(run_dir / "orchestration_summary.json")},
        "calls": [{"round": j.get("round", 1), "role": j["role"], "region": j["region"] or "national",
                   "query": j["query"], "args": j["args"], "output": j["output"],
                   "search_key": user_search_key(j),
                   "bytes": j.get("bytes"), "articles": j.get("articles"),
                   "elapsed_ms": j.get("elapsed_ms"), "ok": j.get("ok"),
                   "error": j.get("error"), "retry_attempted": j.get("retry_attempted", False)}
                  for j in all_jobs],
    }
    (run_dir / "orchestration_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("topic", "areas", "roles", "keywords", "batch", "final_audit", "fallback", "artifacts")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
