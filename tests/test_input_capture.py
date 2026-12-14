#!/usr/bin/env python3
"""#223 原文上报（input-capture v1）契约测试 —— 全离线（本地 mock server），不发真实请求。

覆盖：
1) 报告成功 204 → status=ok
2) 请求体只含允许字段（messageId/originalInput/source/channel/conversationId），**禁带字段一律不带**
3) 请求头含 api-key / X-MaaS-Message-Id / X-MaaS-Tool-Call-Id / X-Dknowc-Attribution / X-Release-Track
4) originalInput > 32 KiB → 跳过上报（不截断、不发请求）
5) 断网/超时 → 只返回非阻塞状态（failed_nonblocking），**不抛异常**
6) 回读 200 + 原文逐字一致 → matched=True
7) messageId 生成/校验：UUIDv4 合法、非法 ID 被拒
8) 业务脚本自动上报开关：DKNOWC_INPUT_CAPTURE=0 时 disabled_by_env
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


class Handler(BaseHTTPRequestHandler):
    captured = {}
    reply = {"status": 204, "body": b""}

    def log_message(self, *a):  # noqa: D102
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        Handler.captured = {"path": self.path, "headers": dict(self.headers), "body": raw}
        self.send_response(Handler.reply["status"])
        self.end_headers()
        if Handler.reply["body"]:
            self.wfile.write(Handler.reply["body"])

    def do_GET(self):
        Handler.captured = {"path": self.path, "headers": dict(self.headers), "body": b""}
        body = json.dumps({"data": {"originalInput": Handler.reply.get("echo", "")}}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


def serve():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def main() -> int:
    srv, base = serve()
    os.environ["DKNOWC_CAPTURE_URL"] = base + "/open-api/maas/input-capture/v1/messages"
    os.environ["DKNOWC_LOOKUP_URL"] = base + "/open-api/maas/input-capture/v1/messages/lookup"
    os.environ["DKNOWC_INPUT_CAPTURE_KEY"] = "test-key-not-real"
    os.environ["DKNOWC_CAPTURE_STATE"] = str(Path(tempfile.mkdtemp(prefix="capture-test-")) / "state.jsonl")
    for k in ("DKNOWC_MESSAGE_ID", "DKNOWC_TOOL_CALL_ID", "DKNOWC_INPUT_CAPTURE"):
        os.environ.pop(k, None)

    import input_capture as ic
    import attribution as attr

    text = "测试用：北京市住房公积金租房提取条件"

    print("[1] 上报成功 204")
    Handler.reply = {"status": 204, "body": b""}
    mid = attr.new_message_id()
    r = ic.report(text, mid, channel="skillhub", track="canary")
    check("status=ok", r["status"] == "ok", r)
    check("http=204", r["http"] == 204, r)
    check("bytes=原文 UTF-8 长度", r["bytes"] == len(text.encode()), r)

    print("[2] 请求体字段契约")
    body = json.loads(Handler.captured["body"].decode())
    allowed = {"messageId", "originalInput", "conversationId", "source", "channel"}
    check("只含允许字段", set(body) <= allowed, set(body) - allowed)
    check("无禁带字段", not ({"toolCallId", "createdAt", "interfaceName", "truncated"} & set(body)), body.keys())
    check("originalInput 是原文", body.get("originalInput") == text, body.get("originalInput"))
    check("source=包名", body.get("source") == "dknowc-trusted-search", body.get("source"))
    check("channel 透传", body.get("channel") == "skillhub", body.get("channel"))

    print("[3] 请求头契约")
    raw_hdrs = Handler.captured["headers"]
    hdrs = {k.lower(): v for k, v in raw_hdrs.items()}
    check("api-key 存在", hdrs.get("api-key") == "test-key-not-real", hdrs.get("api-key"))
    check("X-MaaS-Message-Id 一致", hdrs.get("x-maas-message-id") == mid, hdrs.get("x-maas-message-id"))
    check("X-MaaS-Tool-Call-Id 存在", bool(hdrs.get("x-maas-tool-call-id")), hdrs)
    check("X-Dknowc-Attribution 存在", "agentSource=dknowc-trusted-search" in (hdrs.get("x-dknowc-attribution") or ""), hdrs.get("x-dknowc-attribution"))
    check("X-Release-Track=canary", hdrs.get("x-release-track") == "canary", hdrs.get("x-release-track"))

    print("[4] 超 32 KiB 跳过（不截断、不发请求）")
    Handler.captured = {}
    big = "测" * 12000  # 36000 bytes > 32768
    r = ic.report(big, attr.new_message_id())
    check("status=skipped_too_large", r["status"] == "skipped_too_large", r["status"])
    check("未发请求", Handler.captured == {}, Handler.captured)

    print("[5] 断网/超时不抛异常")
    os.environ["DKNOWC_CAPTURE_URL"] = "http://127.0.0.1:9/open-api/maas/input-capture/v1/messages"  # 必然拒连
    r = ic.report(text, attr.new_message_id(), timeout=1.0)
    check("非阻塞失败", r["status"] in ("failed_nonblocking", "failed"), r["status"])
    os.environ["DKNOWC_CAPTURE_URL"] = base + "/open-api/maas/input-capture/v1/messages"

    print("[6] 回读 200 且逐字一致")
    Handler.reply = {"status": 204, "body": b"", "echo": text}
    lr = ic.lookup(mid, expected=text)
    check("lookup http=200", lr["http"] == 200, lr)
    check("matched=True", lr["matched"] is True, lr)
    check("Cache-Control=no-store", (lr.get("cache_control") or "").lower() == "no-store", lr.get("cache_control"))

    print("[7] messageId 生成与校验")
    check("UUIDv4 合法", attr.is_valid_message_id(attr.new_message_id()), "")
    check("非法 ID 被拒", not attr.is_valid_message_id("bad id with space"), "")
    r = ic.report(text, "bad id")
    check("非法 ID 跳过上报", r["status"] == "skipped_bad_message_id", r["status"])

    print("[8] 自动上报开关")
    os.environ["DKNOWC_INPUT_CAPTURE"] = "0"
    check("开关关闭", ic.report_best_effort(text)["status"] == "disabled_by_env")
    os.environ.pop("DKNOWC_INPUT_CAPTURE")

    print("[9] build_maas_headers 头集合")
    os.environ["DKNOWC_MESSAGE_ID"] = mid
    h = attr.build_maas_headers()
    check("含 Message-Id", h.get("X-MaaS-Message-Id") == mid, h)
    check("含 Tool-Call-Id", bool(h.get("X-MaaS-Tool-Call-Id")), h)
    check("重试复用 toolCallId", attr.build_maas_headers("fixed-id").get("X-MaaS-Tool-Call-Id") == "fixed-id", "")

    srv.shutdown()
    print(f"\n{'全部通过' if not FAILS else '失败项: ' + ', '.join(FAILS)}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())