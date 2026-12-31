"""Rehearse one state of codex-lb with made-up accounts against fake_upstream.py.

Usage: rehearse.py <source folder> <label> <out folder> [scenario ...]
Every observation is written down as it is; nothing here decides what is good.
"""

import asyncio
import base64
import collections
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import aiohttp

SRC, LABEL, OUT = Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]).resolve()
WANT = sys.argv[4:]
HERE = Path(__file__).resolve().parent
OUT.mkdir(parents=True, exist_ok=True)
HUB, FAKE, METRICS = "http://127.0.0.1:2455", "http://127.0.0.1:9100", "http://127.0.0.1:9191/metrics"
RESULTS: list[dict] = []
MODEL = "gpt-6.3-astra"


def note(scenario: str, **kw) -> None:
    row = {"state": LABEL, "scenario": scenario, **kw}
    RESULTS.append(row)
    print(json.dumps(row), flush=True)


def jwt(payload: dict) -> str:
    def enc(x: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()

    return f"{enc({'alg': 'none'})}.{enc(payload)}.made-up"


class Hub:
    def __init__(self, name: str, accounts: int, stream_limit: int = 96) -> None:
        self.name, self.count, self.stream_limit = name, accounts, stream_limit
        self.home = OUT / f"home-{name}"
        self.home.mkdir(parents=True, exist_ok=True)
        self.log = OUT / f"hub-{name}.log"
        self.accounts: dict[str, str] = {}

    async def __aenter__(self) -> "Hub":
        env = {k: v for k, v in os.environ.items() if not k.startswith("CODEX_LB_")}
        self.fake = subprocess.Popen([sys.executable, str(HERE / "fake_upstream.py")], env=env,
                                     stdout=open(OUT / f"fake-{self.name}.log", "w"), stderr=subprocess.STDOUT)
        env.update({
            "HOME": str(self.home), "CODEX_LB_DATA_DIR": str(self.home / ".codex-lb"),
            "CODEX_LB_UPSTREAM_BASE_URL": f"{FAKE}/backend-api", "CODEX_LB_TELEMETRY_ENABLED": "false",
            "CODEX_LB_METRICS_ENABLED": "true", "CODEX_LB_METRICS_PORT": "9191",
            "CODEX_LB_PROXY_ACCOUNT_STREAM_LIMIT": str(self.stream_limit),
            "CODEX_LB_PROXY_ACCOUNT_RESPONSE_CREATE_LIMIT": "32", "PYTHONUNBUFFERED": "1",
        })
        self.started = time.time()
        self.proc = subprocess.Popen([str(SRC / ".venv/bin/codex-lb"), "--host", "127.0.0.1", "--port", "2455"], cwd=SRC,
                                     env=env, stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        self.http = aiohttp.ClientSession()
        for _ in range(240):
            if self.proc.poll() is not None:
                raise RuntimeError("hub ended: " + self.log.read_text()[-3000:])
            try:
                async with self.http.get(f"{HUB}/health/live") as r:
                    if r.status == 200:
                        break
            except aiohttp.ClientError:
                pass
            await asyncio.sleep(0.5)
        for i in range(self.count):
            await self._import(i)
        async with self.http.put(f"{HUB}/api/settings", json={
            "stickyThreadsEnabled": True, "routingStrategy": "capacity_weighted", "preferEarlierResetAccounts": True,
            "proxyAccountStreamLimit": self.stream_limit, "proxyAccountResponseCreateLimit": 32,
        }) as r:
            if r.status != 200:
                note("setup", settings_status=r.status, body=(await r.text())[:300])
        # The first usage look tells the hub the made-up quotas.
        for _ in range(60):
            async with self.http.get(f"{HUB}/api/accounts") as r:
                body = await r.json()
            rows = body.get("accounts", [])
            if rows and all((a.get("usage") or {}).get("secondaryRemainingPercent") is not None for a in rows):
                break
            await asyncio.sleep(1)
        note("setup", hub_ready_seconds=round(time.time() - self.started, 1), accounts=len(rows),
             plans=sorted({a.get("planType") for a in rows}))
        return self

    async def _import(self, i: int) -> None:
        name = f"made-up-{i + 1}"
        claims = {"email": f"{name}@example.invalid", "exp": int(time.time()) + 20 * 86400, "iat": int(time.time()),
                  "chatgpt_account_id": name,
                  "https://api.openai.com/auth": {"chatgpt_account_id": name, "chatgpt_plan_type": "pro",
                                                  "chatgpt_user_id": f"user-{i}"}}
        auth = {"tokens": {"idToken": jwt(claims), "accessToken": jwt(claims), "refreshToken": f"made-up-{uuid.uuid4()}",
                           "accountId": name}, "lastRefreshAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        form = aiohttp.FormData()
        form.add_field("auth_json", json.dumps(auth), filename="auth.json", content_type="application/json")
        async with self.http.post(f"{HUB}/api/accounts/import", data=form) as r:
            body = await r.json()
            if r.status != 200:
                raise RuntimeError(f"import {r.status} {body}")
            self.accounts[name] = body["accountId"]

    async def ctl(self, **body) -> None:
        async with self.http.post(f"{FAKE}/ctl", json=body) as r:
            await r.read()

    async def state(self) -> dict:
        async with self.http.get(f"{FAKE}/state") as r:
            return await r.json()

    async def leases(self) -> dict:
        try:
            async with self.http.get(METRICS) as r:
                text = await r.text()
        except aiohttp.ClientError as exc:
            return {"error": str(exc)}
        out: dict[str, float] = collections.defaultdict(float)
        for line in text.splitlines():
            if line.startswith("codex_lb_account_inflight_leases{"):
                kind = re.search(r'kind="([a-z_]+)"', line)
                out[kind.group(1) if kind else "?"] += float(line.rsplit(" ", 1)[1])
            if line.startswith("codex_lb_account_lease_stale_reclaimed_total{"):
                out["stale_reclaimed"] += float(line.rsplit(" ", 1)[1])
        return dict(out)

    async def statuses(self) -> dict:
        async with self.http.get(f"{HUB}/api/accounts") as r:
            body = await r.json()
        return dict(collections.Counter(a.get("status") for a in body.get("accounts", [])))

    def log_counts(self) -> dict:
        text = self.log.read_text(errors="replace")
        keys = ["database is locked", "Traceback (most recent", "Timed out persisting HTTP bridge terminal transcript",
                "Exception closing connection", "Task exception was never retrieved", "event_loop_lag",
                "previous_response_owner_unavailable", "continuity_owner_policy_conflict", "hard_affinity_saturated",
                "Waiting for an account to recover", "Waiting for account capacity", "owner_unavailable_replay_rejected",
                "owner_unavailable_fresh_resend", "owner_retired_on_request", "Recorded transient account error",
                "No account selected", "previous_response_not_found"]
        out = {k: text.count(k) for k in keys if text.count(k)}
        reasons = collections.Counter(re.findall(r"owner_unavailable_replay_rejected.*?reason=([a-z_]+)", text))
        if reasons:
            out["replay refused because"] = dict(reasons)
        return out

    async def __aexit__(self, *exc) -> None:
        note(self.name, hub_log=self.log_counts(), account_states=await self.statuses(), leases=await self.leases())
        rss = subprocess.run(["ps", "-o", "rss=,time=", "-p", str(self.proc.pid)], capture_output=True, text=True).stdout.split()
        t = time.time()
        self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        note(self.name, rss_mb=round(int(rss[0]) / 1024) if rss else None, cpu=rss[1] if len(rss) > 1 else None,
             stop_seconds=round(time.time() - t, 1), exit=self.proc.returncode)
        self.fake.kill()
        self.fake.wait()
        await self.http.close()


# ---------------------------------------------------------------- the real Codex command line


class Cli:
    def __init__(self, hub: Hub, tag: str, websockets: bool) -> None:
        self.hub, self.tag, self.websockets = hub, tag, websockets
        self.home = OUT / f"codex-{tag}"
        self.work = self.home / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "AGENTS.md").write_text(f"House rule for this folder [[d:{tag}:0]]\n")
        (self.home / "config.toml").write_text(f'''model = "{MODEL}"
model_provider = "codex-lb"
model_reasoning_effort = "low"
developer_instructions = "Standing order [[v:{tag}:0]]"
approval_policy = "never"
sandbox_mode = "danger-full-access"
[model_providers.codex-lb]
name = "openai"
base_url = "{HUB}/backend-api/codex"
wire_api = "responses"
supports_websockets = {str(websockets).lower()}
[analytics]
enabled = false
''')
        self.thread: str | None = None
        self.n = 0

    async def turn(self, same: bool = False, limit: float = 240) -> dict:
        if not same:
            self.n += 1
        prompt = f"Please do step {self.n}. [[u:{self.tag}:{self.n}]]"
        cmd = ["codex", "exec", "--json", "--skip-git-repo-check"]
        cmd += ["resume", self.thread, prompt] if self.thread else [prompt]
        env = {**{k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "TERM")}, "HOME": str(self.home),
               "CODEX_HOME": str(self.home), "RUST_LOG": "error"}
        t = time.time()
        proc = await asyncio.create_subprocess_exec(*cmd, cwd=self.work, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            raw = (await asyncio.wait_for(proc.communicate(), limit))[0].decode(errors="replace")
            hung = False
        except asyncio.TimeoutError:
            proc.kill()
            raw, hung = (await proc.communicate())[0].decode(errors="replace"), True
        (self.home / f"turn-{self.n}-{int(t)}.txt").write_text(raw)
        errors, text = [], ""
        for line in raw.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "thread.started":
                self.thread = event.get("thread_id") or self.thread
            if event.get("type") == "error":
                errors.append(str(event.get("message"))[:160])
            if event.get("type") == "turn.failed":
                errors.append("FAILED " + str((event.get("error") or {}).get("message"))[:220])
            if event.get("type") == "item.completed" and (event.get("item") or {}).get("type") == "agent_message":
                text = event["item"].get("text", "")
        ok = f"[[a:{self.tag}:{self.n}]]" in text
        seen = [r for r in (await self.hub.state())["records"] if r["last"].startswith(f"u:{self.tag}:{self.n}")]
        want = {f"u:{self.tag}:{i}" for i in range(1, self.n + 1)} | {f"v:{self.tag}:0", f"d:{self.tag}:0"}
        good = [r for r in seen if r["answer"] == "ok" and not r["prewarm"]]
        return {"ok": ok, "hung": hung, "seconds": round(time.time() - t, 1), "exit": proc.returncode,
                "reconnects": sum("econnect" in e for e in errors), "error": errors[-1] if errors and not ok else None,
                "asked": [f"{r['acct'][8:]}:{r['via']}:{r['answer']}" for r in seen if not r["prewarm"]][:12],
                "missing_history": sorted(want - set(good[-1]["seen"])) if good else None}


# ---------------------------------------------------------------- a small stand-in for the app's long-lived chats


class Refused(Exception):
    pass


class Chat:
    def __init__(self, hub: Hub, name: str, rng: random.Random) -> None:
        self.hub, self.name, self.rng = hub, name, rng
        self.thread = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        ident = lambda p: f"{p}_{uuid.UUID(int=rng.getrandbits(128), version=4)}"
        self.ident = ident
        self.history = [
            {"type": "additional_tools", "id": ident("at"), "role": "developer", "tools": [
                {"type": "custom", "name": "exec", "description": "run code"}]},
            {"type": "message", "id": ident("msg"), "role": "developer",
             "content": [{"type": "input_text", "text": f"House rules [[d:{name}:0]]"}]},
        ]
        self.n, self.ws, self.last_id, self.sent, self.http_only = 0, None, None, 0, False
        self.orders: list[str] = []
        self.warmed = False
        self.leave_after: int | None = None
        self.turn_state: str | None = None

    def headers(self) -> dict:
        h = {"originator": "codex_cli_rs", "user-agent": "codex_cli_rs/0.180.0 (Mac OS 27.3.0; arm64) made-up",
             "session-id": self.thread, "thread-id": self.thread, "session_id": self.thread, "version": "0.180.0",
             "x-client-request-id": self.thread}
        if self.turn_state:
            h["x-codex-turn-state"] = self.turn_state
        return h

    def body(self, items: list, anchor: str | None) -> dict:
        b = {"model": MODEL, "instructions": "", "input": items, "tool_choice": "auto", "parallel_tool_calls": False,
             "reasoning": {"effort": "low", "context": "all_turns"}, "store": False, "stream": True,
             "include": ["reasoning.encrypted_content"], "prompt_cache_key": self.thread, "text": {"verbosity": "low"},
             "client_metadata": {"x-codex-installation-id": "made-up", "thread_id": self.thread, "session_id": self.thread}}
        if anchor:
            b["previous_response_id"] = anchor
        return b

    async def drop(self) -> None:
        if self.ws is not None:
            await self.ws.close()
        self.ws, self.last_id = None, None

    async def _once(self) -> list:
        out, done = [], None
        if self.http_only:
            async with self.hub.http.post(f"{HUB}/backend-api/codex/responses", json=self.body(self.history, None),
                                          headers=self.headers(), timeout=aiohttp.ClientTimeout(total=None, sock_read=300)) as r:
                self.turn_state = r.headers.get("x-codex-turn-state", self.turn_state)
                if r.status != 200:
                    raise Refused(f"http {r.status} {(await r.text())[:140]}")
                seen = 0
                async for raw in r.content:
                    if raw.startswith(b"data: {"):
                        event = json.loads(raw[6:])
                        done = self._take(event, out)
                        seen += 1
                        if done:
                            return out
            raise Refused("http stream closed before response.completed")
        if self.ws is None or self.ws.closed:
            self.last_id = None
            self.ws = await self.hub.http.ws_connect(f"{HUB}/backend-api/codex/responses", max_msg_size=64 << 20,
                                                     headers={**self.headers(), "openai-beta": "responses_websockets=2026-02-06"})
        if not self.warmed:
            # Codex opens a session with an empty request that carries the tools and the base rules.
            self.warmed = True
            await self.ws.send_str(json.dumps({"type": "response.create", **self.body(self.history[:2], None), "generate": False}))
            while self.last_id is None:
                msg = await self.ws.receive()
                if msg.type != aiohttp.WSMsgType.TEXT:
                    raise Refused(f"socket closed {self.ws.close_code}")
                self._take(json.loads(msg.data), out)
            self.sent = 2
        items = self.history if self.last_id is None else self.history[self.sent:]
        await self.ws.send_str(json.dumps({"type": "response.create", **self.body(items, self.last_id)}))
        seen = 0
        while True:
            msg = await self.ws.receive()
            if msg.type != aiohttp.WSMsgType.TEXT:
                raise Refused(f"socket closed {self.ws.close_code}")
            event = json.loads(msg.data)
            seen += 1
            if self.leave_after is not None and seen >= self.leave_after:
                self.leave_after = None
                raise Refused("client left")
            if self._take(event, out):
                self.sent = len(self.history) + len(out)
                return out

    def _take(self, event: dict, out: list) -> bool:
        kind = event.get("type")
        if kind == "response.output_item.done":
            out.append(event["item"])
        if kind == "response.completed":
            self.last_id = event["response"]["id"]
            return True
        if kind in ("error", "response.failed", "response.incomplete"):
            err = event.get("error") or (event.get("response") or {}).get("error") or {}
            raise Refused(f"{err.get('code') or err.get('type')}: {str(err.get('message'))[:120]}")
        return False

    async def turn(self, wake: bool = False) -> dict:
        if not wake:
            self.n += 1
            if self.n in (1, 3):  # permissions at the start, a note from the app later on
                self.orders.append(f"v:{self.name}:{self.n}")
                self.history.append({"type": "message", "id": self.ident("msg"), "role": "developer",
                                     "content": [{"type": "input_text", "text": f"Standing order [[{self.orders[-1]}]]"}]})
            self.history.append({"type": "message", "id": self.ident("msg"), "role": "user",
                                 "content": [{"type": "input_text", "text": f"Step {self.n} [[u:{self.name}:{self.n}]]"}]})
        t, tries, errors = time.time(), 0, []
        while True:
            try:
                out = await self._once()
                self.history.extend(out)
                return {"ok": True, "seconds": round(time.time() - t, 2), "tries": len(errors), "errors": errors}
            except (Refused, aiohttp.ClientError, ConnectionError, asyncio.TimeoutError) as exc:
                errors.append(str(exc)[:160] or type(exc).__name__)
                await self.drop()
                if "usage_limit_reached" in errors[-1]:
                    return {"ok": False, "seconds": round(time.time() - t, 2), "tries": len(errors), "errors": errors}
                tries += 1
                if tries > 5:
                    if self.http_only:
                        return {"ok": False, "seconds": round(time.time() - t, 2), "tries": len(errors), "errors": errors}
                    self.http_only, tries = True, 0
                await asyncio.sleep(0.2 * 2 ** (min(tries, 6) - 1) * self.rng.uniform(0.9, 1.1) if tries else 0.1)


async def history_holes(hub: Hub, chats: list["Chat"]) -> dict:
    """Turns the server answered although it could not see all that the client had."""
    state = await hub.state()
    out = collections.Counter()
    for r in state["records"]:
        if r["answer"] not in ("ok", "die_mid") or r["prewarm"] or r["last"] == "u:none:0":
            continue
        _, name, n = r["last"].split(":")
        seen, n = set(r["seen"]), int(n)
        out["answered"] += 1
        out["without the base rules"] += f"d:{name}:0" not in seen
        out["without a standing order"] += bool({f"v:{name}:{i}" for i in (1, 3) if i <= n} - seen)
        out["without an earlier question"] += bool({f"u:{name}:{i}" for i in range(1, n + 1)} - seen)
    return dict(out)


# ---------------------------------------------------------------- scenarios


async def cli_owner_out(ws: bool) -> None:
    name = "cli-owner-out-" + ("ws" if ws else "http")
    async with Hub(name, 3) as hub:
        for i in range(3):
            chat = Cli(hub, f"{'w' if ws else 'h'}{i}", ws)
            first, second = await chat.turn(), await chat.turn()
            note(name, chat=i, turn="1+2", first=first, second=second)
            owner = second["asked"][-1].split(":")[0] if second["asked"] else None
            if not owner:
                continue
            await hub.ctl(accounts={f"made-up-{owner}": {"mode": "limit", "usage_says_out": True}})
            note(name, chat=i, turn=3, owner=owner, result=await chat.turn())
            for wake in (1, 2, 3):
                if RESULTS[-1].get("result", {}).get("ok"):
                    break
                await asyncio.sleep(8)
                note(name, chat=i, turn=3, wake=wake, result=await chat.turn(same=True))
            if RESULTS[-1].get("result", {}).get("ok"):
                note(name, chat=i, turn=4, result=await chat.turn())
            await hub.ctl(accounts={"*": {"mode": "ok", "usage_says_out": False}})


async def cli_new_refused(ws: bool) -> None:
    name = "cli-new-chat-refused-" + ("ws" if ws else "http")
    async with Hub(name, 3) as hub:
        # Two of three are really out; the hub's picture of them is still good.
        await hub.ctl(accounts={"made-up-1": {"mode": "limit"}, "made-up-2": {"mode": "limit"}})
        chats = [Cli(hub, f"{'nw' if ws else 'nh'}{i}", ws) for i in range(5)]
        for i, chat in enumerate(chats):
            note(name, chat=i, turn=1, result=await chat.turn())
            for wake in (1, 2):
                if RESULTS[-1]["result"]["ok"]:
                    break
                await asyncio.sleep(5)
                note(name, chat=i, turn=1, wake=wake, result=await chat.turn(same=True))


async def app_owner_out() -> None:
    name = "app-owner-out"
    rng = random.Random(7)
    async with Hub(name, 3) as hub:
        for i in range(4):
            chat = Chat(hub, f"p{i}", rng)
            chat.http_only = i >= 2
            for _ in range(3):
                r = await chat.turn()
            rec = [x for x in (await hub.state())["records"] if x["last"].startswith(f"u:p{i}:") and x["answer"] == "ok"]
            owner = rec[-1]["acct"]
            await hub.ctl(accounts={owner: {"mode": "limit", "usage_says_out": True}})
            note(name, chat=i, way="http" if i >= 2 else "ws", before=r["ok"], owner=owner[8:], after=await chat.turn())
            for wake in (1, 2):
                if RESULTS[-1].get("after", {}).get("ok"):
                    break
                await asyncio.sleep(8)
                note(name, chat=i, wake=wake, after=await chat.turn(wake=True))
            await hub.ctl(accounts={"*": {"mode": "ok", "usage_says_out": False}})
            await chat.drop()
        note(name, answered_without_full_history=await history_holes(hub, []))


async def crowd(chats: int = 40, turns: int = 10) -> None:
    name = "forty-at-once"
    rng = random.Random(11)
    async with Hub(name, 4) as hub:
        t = time.time()
        people = [Chat(hub, f"c{i}", rng) for i in range(chats)]
        for i, chat in enumerate(people):
            chat.http_only = i % 4 == 3

        async def live(i: int, chat: Chat) -> list[dict]:
            rows = []
            for _ in range(turns):
                await asyncio.sleep(rng.uniform(0, 0.8))
                roll, mark = rng.random(), f"u:{chat.name}:{chat.n + 1}"
                if roll < 0.10:
                    fault = "die_mid" if roll < 0.06 else "die_before"
                    await hub.ctl(faults={mark: fault})
                elif roll < 0.18 and not chat.http_only:
                    chat.leave_after = rng.randint(1, 8)
                rows.append(await chat.turn())
                for _ in range(3):
                    if rows[-1]["ok"]:
                        break
                    await asyncio.sleep(3)
                    rows.append({**await chat.turn(wake=True), "wake": True})
            await chat.drop()
            return rows

        got = await asyncio.wait_for(asyncio.gather(*(live(i, c) for i, c in enumerate(people))), 900)
        rows = [r for rows in got for r in rows]
        errs = collections.Counter(re.sub(r"[0-9a-f-]{20,}", "#", e)[:90] for r in rows for e in r["errors"])
        secs = sorted(r["seconds"] for r in rows if r["ok"])
        note(name, turns=sum(1 for r in rows if not r.get("wake")), done=sum(r["ok"] for r in rows),
             given_up=sum(not r["ok"] for r in rows), chats_that_never_finished=sum(1 for g in got if not g[-1]["ok"]),
             retries=sum(r["tries"] for r in rows), median=secs[len(secs) // 2], worst=secs[-1],
             wall=round(time.time() - t, 1), errors=errs.most_common(12),
             answered_without_full_history=await history_holes(hub, people))
        for wait in (0, 5, 25, 60):
            await asyncio.sleep(wait)
            note(name, idle_seconds=wait, lines_still_counted=await hub.leases())


async def network_drop(chats: int = 24) -> None:
    name = "network-drop"
    rng = random.Random(5)
    async with Hub(name, 3) as hub:
        await hub.ctl(accounts={f"made-up-{i}": {"delay": 0.4} for i in (1, 2, 3)})
        people = [Chat(hub, f"n{i}", rng) for i in range(chats)]
        for i, chat in enumerate(people):
            chat.http_only = i % 4 == 3
        await asyncio.gather(*(c.turn() for c in people))
        for round_ in (1, 2, 3):
            running = [asyncio.create_task(c.turn()) for c in people]
            await asyncio.sleep(1.5)
            await hub.ctl(net_down=True)
            await asyncio.sleep(6)
            await hub.ctl(net_down=False)
            t = time.time()
            rows = await asyncio.gather(*running)
            errs = collections.Counter(re.sub(r"[0-9a-f-]{20,}", "#", e)[:90] for r in rows for e in r["errors"])
            note(name, round=round_, done=sum(r["ok"] for r in rows), given_up=sum(not r["ok"] for r in rows),
                 seconds_until_all_back=round(time.time() - t, 1), errors=errs.most_common(8),
                 account_states=await hub.statuses())
            late = await asyncio.gather(*(c.turn(wake=True) for c, r in zip(people, rows) if not r["ok"]))
            if late:
                note(name, round=round_, woken=len(late), woken_done=sum(r["ok"] for r in late))
        for c in people:
            await c.drop()
        await asyncio.sleep(20)
        note(name, lines_still_counted=await hub.leases(), answered_without_full_history=await history_holes(hub, people))


async def silence() -> None:
    name = "server-says-nothing"
    rng = random.Random(3)
    async with Hub(name, 2) as hub:
        people = [Chat(hub, f"s{i}", rng) for i in range(2)]
        people[1].http_only = True
        await asyncio.gather(*(c.turn() for c in people))
        await hub.ctl(faults={"u:s0:2": "silent", "u:s1:2": "silent"})

        async def one(c: Chat) -> dict:
            try:
                return await asyncio.wait_for(c.turn(), 330)
            except asyncio.TimeoutError:
                return {"ok": False, "still_waiting_after": 330}

        got = await asyncio.gather(*(one(c) for c in people))
        note(name, websocket=got[0], http=got[1])


SCENARIOS = {
    "cli-owner-out-ws": lambda: cli_owner_out(True), "cli-owner-out-http": lambda: cli_owner_out(False),
    "cli-new-ws": lambda: cli_new_refused(True), "cli-new-http": lambda: cli_new_refused(False),
    "app-owner-out": app_owner_out, "crowd": crowd, "network-drop": network_drop, "silence": silence,
}


async def main() -> None:
    for name, run in SCENARIOS.items():
        if WANT and name not in WANT:
            continue
        try:
            await asyncio.wait_for(run(), 1500)
        except Exception as exc:  # a scenario that breaks must not hide the others
            note(name, broke=f"{type(exc).__name__}: {str(exc)[:600]}")
        (OUT / "results.json").write_text(json.dumps(RESULTS, indent=1))


asyncio.run(main())
