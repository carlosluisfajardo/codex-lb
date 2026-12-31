"""A made-up ChatGPT backend for rehearsing codex-lb. Made-up accounts only.

It keeps the rules of the real one that matter for a chat: a response id is
known only to the connection that made it (store=false), encrypted items can be
read only by the account that wrote them, and an account can run out of quota
before the first word. It also notes which marks of a thread the model could
see, so that a turn that lost its history shows.
"""

import asyncio
import json
import os
import re
import secrets
import time

from aiohttp import WSMsgType, web

PORT = int(os.environ.get("FAKE_PORT", "9100"))
MODELS = json.load(open(os.environ["FAKE_MODELS"]))
MARK = re.compile(r"\[\[([a-z]+:[A-Za-z0-9_-]+:\d+)\]\]")
accounts: dict[str, dict] = {}
net = {"down": False}
faults: dict[str, str] = {}
records: list[dict] = []
sockets: set = set()
counters = {"ws_open": 0, "ws_total": 0, "http_total": 0, "created": 0, "completed": 0}


def account(name: str) -> dict:
    return accounts.setdefault(
        name,
        {"mode": "ok", "used": 20.0, "week": 20.0, "reset": int(time.time()) + 4 * 86400, "served": 0, "refused": 0,
         "delay": 0.02},
    )


def marks(value) -> list[str]:
    return sorted(set(MARK.findall(json.dumps(value, ensure_ascii=False))))


def foreign_cipher(value, name: str) -> bool:
    stack = [value]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            cipher = cur.get("encrypted_content")
            if isinstance(cipher, str) and cipher.startswith("enc.") and cipher.split(".")[1] != name:
                return True
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return False


def headers_for(a: dict) -> dict:
    return {
        "x-codex-primary-used-percent": str(a["used"]),
        "x-codex-primary-window-minutes": "300",
        "x-codex-primary-reset-at": str(int(time.time()) + 9000),
        "x-codex-secondary-used-percent": str(a["week"]),
        "x-codex-secondary-window-minutes": "10080",
        "x-codex-secondary-reset-at": str(a["reset"]),
    }


def limit_error(a: dict) -> dict:
    return {
        "type": "usage_limit_reached",
        "message": "The usage limit has been reached",
        "plan_type": "pro",
        "resets_at": a["reset"],
        "resets_in_seconds": max(0, a["reset"] - int(time.time())),
    }


def turn_events(name: str, thread_marks: list[str], text: str, slow: float):
    hexa = secrets.token_hex(25)
    rid = "resp_" + hexa
    seq = 0

    def ev(kind, **kw):
        nonlocal seq
        seq += 1
        return {"type": kind, "sequence_number": seq, **kw}

    base = {"id": rid, "object": "response", "created_at": int(time.time()), "model": "gpt-6.3-astra"}
    reasoning = {
        "type": "reasoning",
        "id": "rs_" + secrets.token_hex(25),
        "summary": [],
        "encrypted_content": f"enc.{name}.{secrets.token_hex(40)}",
    }
    mid = "msg_" + secrets.token_hex(25)
    part = {"type": "output_text", "text": text, "annotations": [], "logprobs": []}
    message = {"type": "message", "id": mid, "role": "assistant", "status": "completed", "phase": "final_answer",
               "content": [part]}
    yield ev("response.created", response={**base, "status": "in_progress", "output": []}), 0.0
    yield ev("response.in_progress", response={**base, "status": "in_progress", "output": []}), slow
    yield ev("response.output_item.added", output_index=0, item={**reasoning, "encrypted_content": ""}), 0.0
    yield ev("response.output_item.done", output_index=0, item=reasoning), slow
    yield ev("response.output_item.added", output_index=1,
             item={**message, "status": "in_progress", "content": []}), 0.0
    yield ev("response.content_part.added", output_index=1, content_index=0, item_id=mid,
             part={"type": "output_text", "text": "", "annotations": [], "logprobs": []}), 0.0
    for i in range(0, len(text), 12):
        yield ev("response.output_text.delta", output_index=1, content_index=0, item_id=mid, delta=text[i : i + 12],
                 logprobs=[]), slow
    yield ev("response.output_text.done", output_index=1, content_index=0, item_id=mid, text=text, logprobs=[]), 0.0
    yield ev("response.content_part.done", output_index=1, content_index=0, item_id=mid, part=part), 0.0
    yield ev("response.output_item.done", output_index=1, item=message), 0.0
    usage = {"input_tokens": 1200, "input_tokens_details": {"cached_tokens": 1000}, "output_tokens": 40,
             "output_tokens_details": {"reasoning_tokens": 10}, "total_tokens": 1240}
    yield ev("response.completed",
             response={**base, "status": "completed", "output": [reasoning, message], "usage": usage}), 0.0


def plan(body: dict, name: str, memory: dict | None, via: str) -> tuple[dict, list[str]]:
    """Decide the answer; the second value is what a later turn on this connection inherits."""
    a = account(name)
    prev = body.get("previous_response_id")
    # The real API carries the input of a response forward, never its instructions.
    carried = set(marks(body.get("input")))
    known = memory is not None and prev in memory
    if known:
        carried |= set(memory[prev])
    seen = carried | set(marks(body.get("instructions")))
    users = sorted((m for m in seen if m.startswith("u:")), key=lambda m: int(m.rsplit(":", 1)[1]))
    last = users[-1] if users else "u:none:0"
    rec = {
        "t": round(time.time(), 3), "acct": name, "via": via, "anchored": bool(prev), "anchor_known": known,
        "last": last, "seen": sorted(seen), "items": len(body.get("input") or []) if isinstance(body.get("input"), list) else 1,
        "prewarm": body.get("generate") is False, "keys": sorted(body.keys()),
        "types": sorted({str(i.get("type")) for i in body.get("input") or [] if isinstance(i, dict)}),
        "context": (body.get("reasoning") or {}).get("context") if isinstance(body.get("reasoning"), dict) else None,
    }
    shapes = set()
    for item in body.get("input") or []:
        if isinstance(item, dict):
            shapes.add(f"{item.get('type')}/{item.get('role')}:" + ",".join(sorted(item.keys())))
            for part in item.get("content") or [] if isinstance(item.get("content"), list) else []:
                if isinstance(part, dict):
                    shapes.add(f"  {item.get('type')}/{item.get('role')} part {part.get('type')}:" + ",".join(sorted(part.keys())))
    rec["shapes"] = sorted(shapes)
    records.append(rec)
    mode = a["mode"]
    once = None if body.get("generate") is False else faults.pop(last, None)
    if once:
        mode = once
    if prev and not known and via == "ws":
        rec["answer"] = "previous_response_not_found"
        return {"error": {"type": "invalid_request_error", "code": "previous_response_not_found", "param": "previous_response_id",
                          "message": f"Previous response with id '{prev}' not found."}, "status": 400}, sorted(carried)
    if prev and via == "http":
        rec["answer"] = "unsupported_anchor"
        return {"error": {"type": "invalid_request_error", "code": "unsupported_parameter", "param": "previous_response_id",
                          "message": "Unsupported parameter: previous_response_id"}, "status": 400}, sorted(carried)
    if mode == "limit":
        a["refused"] += 1
        rec["answer"] = "usage_limit_reached"
        return {"error": limit_error(a), "status": 429, "headers": headers_for(a)}, sorted(carried)
    if mode == "overloaded":
        rec["answer"] = "server_is_overloaded"
        return {"error": {"type": "service_unavailable_error", "code": "server_is_overloaded",
                          "message": "Our servers are currently overloaded. Please try again later."}, "status": 503}, sorted(carried)
    if foreign_cipher(body.get("input"), name):
        rec["answer"] = "invalid_encrypted_content"
        return {"error": {"type": "invalid_request_error", "code": "invalid_encrypted_content",
                          "message": "The encrypted content could not be verified. Reason: Encrypted content could not be decrypted or parsed."},
                "status": 400}, sorted(carried)
    rec["answer"] = mode if mode != "ok" else "ok"
    a["served"] += 1
    return {"go": mode}, sorted(carried)


def reply_text(last: str) -> str:
    _, thread, n = last.split(":")
    return f"Noted, step {n} is done. [[a:{thread}:{n}]]"


async def ws_responses(request: web.Request) -> web.StreamResponse:
    name = request.headers.get("chatgpt-account-id", "none")
    a = account(name)
    if net["down"] or a["mode"] == "refuse":
        request.transport.abort()
        return web.Response(status=503)
    ws = web.WebSocketResponse(max_msg_size=64 * 1024 * 1024, autoping=True)
    for key, value in headers_for(a).items():
        ws.headers[key] = value
    await ws.prepare(request)
    counters["ws_open"] += 1
    counters["ws_total"] += 1
    sockets.add(request.transport)
    memory: dict[str, list[str]] = {}
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            body = json.loads(msg.data)
            if body.get("type") != "response.create":
                continue
            answer, seen = plan(body, name, memory, "ws")
            await asyncio.sleep(a["delay"])
            if "error" in answer:
                await ws.send_str(json.dumps({"type": "error", **answer}))
                continue
            mode = answer["go"]
            if mode == "silent":
                continue
            if mode == "die_before":
                request.transport.abort()
                break
            if body.get("generate") is False:
                rid = "resp_" + secrets.token_hex(25)
                memory[rid] = seen
                b = {"id": rid, "object": "response", "status": "completed", "output": [], "model": "gpt-6.3-astra",
                     "usage": {"input_tokens": 100, "output_tokens": 0, "total_tokens": 100}}
                await ws.send_str(json.dumps({"type": "response.created", "sequence_number": 1, "response": {**b, "status": "in_progress"}}))
                await ws.send_str(json.dumps({"type": "response.completed", "sequence_number": 2, "response": b}))
                continue
            last = records[-1]["last"] if records else "u:none:0"
            last = max((m for m in seen if m.startswith("u:")), key=lambda m: int(m.rsplit(":", 1)[1]), default="u:none:0")
            text = reply_text(last)
            n = 0
            counters["created"] += 1
            for event, pause in turn_events(name, seen, text, a["delay"]):
                n += 1
                if mode == "die_mid" and n == 7:
                    request.transport.abort()
                    return ws
                await ws.send_str(json.dumps(event))
                if event["type"] == "response.completed":
                    memory[event["response"]["id"]] = sorted(set(seen) | set(marks(text)))
                    counters["completed"] += 1
                if pause:
                    await asyncio.sleep(pause)
    except (ConnectionError, RuntimeError):
        pass
    finally:
        counters["ws_open"] -= 1
        sockets.discard(request.transport)
    return ws


async def http_responses(request: web.Request) -> web.StreamResponse:
    if request.headers.get("upgrade", "").lower() == "websocket":
        return await ws_responses(request)
    name = request.headers.get("chatgpt-account-id", "none")
    a = account(name)
    if net["down"] or a["mode"] == "refuse":
        request.transport.abort()
        return web.Response(status=503)
    counters["http_total"] += 1
    body = await request.json()
    answer, seen = plan(body, name, None, "http")
    await asyncio.sleep(a["delay"])
    if "error" in answer:
        return web.json_response({"error": answer["error"]}, status=answer["status"], headers=headers_for(a))
    resp = web.StreamResponse(headers={"content-type": "text/event-stream", **headers_for(a)})
    await resp.prepare(request)
    mode = answer["go"]
    if mode == "silent":
        await asyncio.sleep(600)
        return resp
    last = max((m for m in seen if m.startswith("u:")), key=lambda m: int(m.rsplit(":", 1)[1]), default="u:none:0")
    n = 0
    counters["created"] += 1
    for event, pause in turn_events(name, seen, reply_text(last), a["delay"]):
        n += 1
        if mode in ("die_before", "die_mid") and n == (1 if mode == "die_before" else 7):
            request.transport.abort()
            return resp
        await resp.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        if event["type"] == "response.completed":
            counters["completed"] += 1
        if pause:
            await asyncio.sleep(pause)
    return resp


async def usage(request: web.Request) -> web.Response:
    a = account(request.headers.get("chatgpt-account-id", "none"))
    if net["down"]:
        request.transport.abort()
        return web.Response(status=503)
    now = int(time.time())
    out = a.get("usage_says_out", False)
    u5, uw = (100.0, 100.0) if out else (a["used"], a["week"])
    return web.json_response({
        "plan_type": "pro",
        "rate_limit": {
            "allowed": not out, "limit_reached": out,
            "primary_window": {"used_percent": u5, "limit_window_seconds": 18000, "reset_after_seconds": 9000, "reset_at": now + 9000},
            "secondary_window": {"used_percent": uw, "limit_window_seconds": 604800,
                                 "reset_after_seconds": a["reset"] - now, "reset_at": a["reset"]},
        },
        "credits": {"has_credits": False, "unlimited": False, "balance": "0"},
        "rate_limit_reset_credits": {"available_count": 0},
    })


async def models(request: web.Request) -> web.Response:
    return web.json_response(MODELS)


async def ctl(request: web.Request) -> web.Response:
    body = await request.json()
    if "net_down" in body:
        net["down"] = bool(body["net_down"])
        if net["down"]:
            for transport in list(sockets):
                transport.abort()
    for name, patch in (body.get("accounts") or {}).items():
        for target in list(accounts) if name == "*" else [name]:
            account(target).update(patch)
    faults.update(body.get("faults") or {})
    if body.get("clear"):
        records.clear()
    return web.json_response({"ok": True})


async def state(request: web.Request) -> web.Response:
    return web.json_response({"accounts": accounts, "counters": counters, "records": records, "net": net})


async def nothing(request: web.Request) -> web.Response:
    return web.json_response({"detail": "Not Found"}, status=404)


app = web.Application(client_max_size=64 * 1024 * 1024)
app.router.add_route("*", "/backend-api/codex/responses", http_responses)
app.router.add_get("/backend-api/wham/usage", usage)
app.router.add_get("/backend-api/codex/models", models)
app.router.add_post("/ctl", ctl)
app.router.add_get("/state", state)
app.router.add_route("*", "/{tail:.*}", nothing)
web.run_app(app, host="127.0.0.1", port=PORT, print=None, access_log=None)
