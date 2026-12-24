#!/usr/bin/env python3
"""分级路由配套测试（2026-12-11）：地名识别 / 要素自检 / 自动补地域 / merge 文号别名。"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))

FAILS = []

# 2026-12-24 hermetic: --dry-run 也会先走 auth.resolve_auth；无本机凭证时用临时占位 env（不发网络）
if not os.environ.get("DKNOWC_API_KEY"):
    os.environ["DKNOWC_API_KEY"] = "sk-" + "testdummy" * 3


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'} {name} {detail if not cond else ''}")
    if not cond:
        FAILS.append(name)


def article(title, region, paras):
    return {"文章标题": title, "办理地域": region,
            "段落": [{"内容": p, "匹配等级": "I"} for p in paras]}


def write_result(path: Path, arts: list) -> None:
    payload = {"ret": 0, "content": {"code": 200, "data": {"文章数量": len(arts), "检索文章": arts, "policyFiles": []}}}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    import geo_area
    import check_elements

    print("[1] 地名识别")
    check("单地名", geo_area.first_area("北京市住房公积金租房提取条件是什么") == "北京市",
          geo_area.first_area("北京市住房公积金租房提取条件是什么"))
    check("省级", geo_area.first_area("浙江省小规模纳税人税率") in ("浙江", "浙江省"), geo_area.first_area("浙江省小规模纳税人税率"))
    check("多地名判定", geo_area.is_multi_area("北京和上海落户条件对比") is True)
    check("对比词判定", geo_area.is_multi_area("杭州和宁波的补贴比较") is True)
    check("无地名", geo_area.first_area("小规模纳税人税率是多少") == "")

    print("[2] 要素自检：只有国家级文献 → area_gap")
    tmp = Path(tempfile.mkdtemp(prefix="elems-"))
    national = [article("住房公积金管理条例", "中国", ["职工连续足额缴存满3个月，本人及配偶在缴存城市无自有住房且租赁住房的可提取。"])]
    write_result(tmp / "national.json", national)
    r = check_elements.check(tmp / "national.json", "北京市住房公积金租房提取条件是什么")
    check("area_gap=True", r["area_gap"] is True, r)
    check("suggested_area=北京市", r["suggested_area"] == "北京市", r["suggested_area"])
    check("有补搜建议", any("北京市" in s for s in r["suggestions"]), r["suggestions"])

    print("[3] 要素自检：本地文献齐备 → 无 area_gap")
    local = [article("北京住房公积金管理中心关于优化租房提取业务的通知", "北京市",
                     ["租房提取条件：申请人及配偶在北京市行政区域内无自有住房且租赁住房；连续足额缴存3个月。",
                      "每人每月提取额度2000元；提供发票按实际月租金提取。",
                      "所需材料：无房证明、租赁合同备案、发票。",
                      "办理渠道：北京公积金App、网上业务系统、柜台全程网办。",
                      "2025年最新规定，现行有效。"])]
    write_result(tmp / "local.json", local)
    r2 = check_elements.check(tmp / "local.json", "北京市住房公积金租房提取条件是什么")
    check("area_gap=False", r2["area_gap"] is False, r2)
    check("missing 为空", r2["missing"] == [], r2["missing"])

    print("[4] trusted_search 自动补地域（--dry-run 看 payload）")
    def _payload(text: str) -> dict:
        i = text.find("{")
        return json.loads(text[i:]) if i >= 0 else {}

    p = subprocess.run([sys.executable, str(SKILL / "scripts/trusted_search.py"),
                        "北京市住房公积金租房提取条件是什么", "--dry-run", "--show-payload"],
                       capture_output=True, text=True, env={**__import__("os").environ, "DKNOWC_INPUT_CAPTURE": "0"})
    payload = _payload(p.stdout)
    check("payload 含 service_area 北京市", payload.get("service_area") == ["北京市"], payload.get("service_area"))
    p2 = subprocess.run([sys.executable, str(SKILL / "scripts/trusted_search.py"),
                         "北京市住房公积金租房提取条件是什么", "--dry-run", "--no-auto-area", "--show-payload"],
                        capture_output=True, text=True, env={**__import__("os").environ, "DKNOWC_INPUT_CAPTURE": "0"})
    payload2 = _payload(p2.stdout)
    check("--no-auto-area 关闭后省略字段", payload2.get("service_area") is None, payload2.get("service_area"))

    print("[5] merge 输出 文号 + 发文字号 双键")
    a1 = {"ret": 0, "content": {"code": 200, "data": {"文章数量": 1, "检索文章": [
        {"文章标题": "关于放宽提取住房公积金支付房租条件的通知", "办理地域": "中国",
         "发布或实施机构": "住房和城乡建设部", "发布日期": "2015年01月20", "发文字号": "建金〔2015〕19号",
         "源网址": "https://example.gov.cn/a", "段落": [{"内容": "连续足额缴存满3个月", "匹配等级": "I"}]}]}}}
    f1 = tmp / "m1.json"; f1.write_text(json.dumps(a1, ensure_ascii=False), encoding="utf-8")
    mdir = tmp / "merge"
    p3 = subprocess.run([sys.executable, str(SKILL / "scripts/merge_search_results.py"),
                         "--input", str(f1), "--search-key", "测试路", "--run", str(mdir), "--output", "merged.json"],
                        capture_output=True, text=True)
    merged = json.loads((mdir / "merged.json").read_text(encoding="utf-8"))
    arts = merged["content"]["data"]["检索文章"]
    check("merge 有 文号", bool(arts[0].get("文号")), arts[0].get("文号"))
    check("merge 有 发文字号", arts[0].get("发文字号") == arts[0].get("文号"), arts[0])


    print("[6] 词表覆盖（省级/地级）")
    check("地级覆盖 >300", len(geo_area.load_geo()["cities"]) > 300, len(geo_area.load_geo()["cities"]))
    for name in ("洛阳市", "东莞市", "昌吉回族自治州", "阿拉善盟", "仙桃市"):
        check(f"识别 {name}", any(name.rstrip("市州") in a or a in name for a in geo_area.detect_areas(name)), geo_area.detect_areas(name))

    print("[7] 属地事项 + 三档行为（--dry-run）")
    import os as _os
    env = {**_os.environ, "DKNOWC_INPUT_CAPTURE": "0"}
    def _run(args):
        r = subprocess.run([sys.executable, str(SKILL / "scripts/trusted_search.py"), *args, "--dry-run", "--show-payload"],
                           capture_output=True, text=True, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    rc, out, err = _run(["公积金能提多少"])
    check("属地无地名 → exit 4 ask_once", rc == 4 and '"ask_once"' in err, (rc, err[:80]))
    check("属地无地名 → 不发检索（无 payload）", "service_area" not in out and '"query"' not in out, out[:60])
    rc, out, err = _run(["北京市政府采购法招标流程"])
    check("非属地+有地名 → 不传地域", rc == 0 and "service_area" not in out, (rc, out[:80]))
    rc, out, err = _run(["公积金能提多少", "--national"])
    check("全国 → 省略 service_area", rc == 0 and "service_area" not in out, (rc, out[:80]))
    rc, out, err = _run(["北京市公积金提取", "--service-area", "110000"])
    check("行政区划码 → exit 2", rc == 2, (rc, err[:60]))
    rc, out, err = _run(["北京市公积金提取", "--service-area", "北京"])
    check("短名归一 → 北京市", "北京市" in out, out[:80])
    rc, out, err = _run(["北京和上海落户条件对比"])
    check("多地域 → exit 2 提示逐地", rc == 2 and "逐地" in err, (rc, err[:60]))

    print("[7b] 全国 token 集（跨线统一 10 项）")
    tokens = ("全国", "中国", "中华人民共和国", "国家", "国家层面", "中国大陆", "全国各地", "nationwide", "大陆", "内地")
    check("10 项齐全", all(geo_area.is_nationwide(t) for t in tokens), geo_area.NATIONWIDE_TOKENS)
    check("项数=10", len(geo_area.NATIONWIDE_TOKENS) == 10, len(geo_area.NATIONWIDE_TOKENS))
    check("不误判地名", not geo_area.is_nationwide("北京市"), geo_area.is_nationwide("北京市"))

    print("[8] 结果侧三分")
    groups = geo_area.classify_regions(
        [{"办理地域": "北京市"}, {"办理地域": "中国"}, {"办理地域": "上海市"}, {"办理地域": ""}], "北京市")
    check("本地口径 1", groups["本地口径"] == 1, groups)
    check("全国适用 1", groups["全国适用"] == 1, groups)
    check("其他地区 1", groups["其他地区"] == 1, groups)
    check("未标地域 1", groups["未标地域"] == 1, groups)
    zero = geo_area.classify_regions([{"办理地域": "中国"}], "北京市")
    check("本地 0 → national_note", zero["local_is_zero"] and "国家层面口径" in zero["national_note"], zero)


    print("[9] merge 保留「办理地域」（2026-12-15 反馈修复）")
    a1["content"]["data"]["检索文章"][0]["办理地域"] = "北京市"
    f1.write_text(json.dumps(a1, ensure_ascii=False), encoding="utf-8")
    mdir2 = tmp / "merge2"
    subprocess.run([sys.executable, str(SKILL / "scripts/merge_search_results.py"),
                    "--input", str(f1), "--search-key", "测试路", "--run", str(mdir2), "--output", "merged.json"],
                   capture_output=True, text=True)
    merged2 = json.loads((mdir2 / "merged.json").read_text(encoding="utf-8"))["content"]["data"]["检索文章"]
    check("merge 保留 办理地域", merged2[0].get("办理地域") == "北京市", merged2[0].get("办理地域"))

    print("[9b] build_trace_input 透传 文章Id（article_id 与 编号 并存，2026-12-15）")
    a1["content"]["data"]["检索文章"][0]["文章Id"] = "c5bcbccab1afe50d78e35d2b57f8aad0"
    f1.write_text(json.dumps(a1, ensure_ascii=False), encoding="utf-8")
    mdir3 = tmp / "merge3"
    subprocess.run([sys.executable, str(SKILL / "scripts/merge_search_results.py"),
                    "--input", str(f1), "--search-key", "测试路", "--run", str(mdir3), "--output", "merged.json"],
                   capture_output=True, text=True)
    bdir = tmp / "bti"
    subprocess.run([sys.executable, str(SKILL / "scripts/build_trace_input.py"),
                    str(mdir3 / "merged.json"), "--run", str(bdir), "--output", "t.json"],
                   capture_output=True, text=True)
    mats = json.loads((bdir / "t.json").read_text(encoding="utf-8"))["materials"]
    check("materials 带 article_id", mats[0].get("article_id") == "c5bcbccab1afe50d78e35d2b57f8aad0", mats[0].get("article_id"))
    check("materials 仍带 编号（角标用）", bool(mats[0].get("编号")), mats[0].get("编号"))
    check("article_id ≠ 编号", str(mats[0].get("article_id")) != str(mats[0].get("编号")), (mats[0].get("article_id"), mats[0].get("编号")))

    print("[10] 路由埋点（router_stats）")
    import router_stats
    state = tmp / "router_stats.jsonl"
    os.environ["DKNOWC_ROUTER_STATS_PATH"] = str(state)
    os.environ.pop("DKNOWC_ROUTER_STATS", None)
    router_stats.log(route="trusted", action="search", is_local=True, topics_count=1,
                     areas_count=1, area_source="auto", query_len=12)
    line = json.loads(state.read_text(encoding="utf-8").strip().splitlines()[-1])
    check("埋点字段齐全", {"ts", "route", "action", "is_local", "topics_count", "area_source"} <= set(line), line)
    check("埋点不含原文/地名值", not any(k in line for k in ("query", "area_name", "content")), line)
    os.environ["DKNOWC_ROUTER_STATS"] = "0"
    router_stats.log(route="x", action="y")
    n_before = len(state.read_text(encoding="utf-8").strip().splitlines())
    check("开关关闭后不写", n_before == 1, n_before)
    os.environ.pop("DKNOWC_ROUTER_STATS"); os.environ.pop("DKNOWC_ROUTER_STATS_PATH")

    print(f"\n{'全部通过' if not FAILS else '失败项: ' + ', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())