#!/bin/bash
# Rehearses the hub as a macOS LaunchAgent on a throwaway machine with an empty store: open-file limit, time to stop,
# clean restart, and the dashboard addresses that local helpers read. No accounts, no keys, nothing real.
set -u
ROOT="$PWD"; D="${RUNNER_TEMP:?}/hub"; mkdir -p "$D/home"; U="$(id -u)"; DOM="gui/$U"
echo "== machine"; sw_vers; uname -r; echo "shell's own open-file limit: $(ulimit -n)"
launchctl print "$DOM" >/dev/null 2>&1 || DOM="user/$U"; echo "domain: $DOM"

echo; echo "== 1. how long does launchd wait after SIGTERM, and is the file limit applied?"
cat > "$D/slow.py" <<'PY'
import os, resource, signal, sys, time
log = open(sys.argv[1], "a", buffering=1)
def say(*words): print(f"{time.time():.1f}", *words, file=log)
say("start, open files", resource.getrlimit(resource.RLIMIT_NOFILE)[0])
def stop(*_):
    say("SIGTERM")
    for n in range(1, 61):
        time.sleep(0.5); say(f"still finishing {n / 2:.1f} s")
    say("finished by itself"); os._exit(0)
signal.signal(signal.SIGTERM, stop)
while True: time.sleep(0.1)
PY
plist() { # label, extra keys, program words as <string>…
  printf '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>Label</key><string>%s</string>%s<key>RunAtLoad</key><true/><key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict><key>ThrottleInterval</key><integer>30</integer><key>ProcessType</key><string>Interactive</string><key>ProgramArguments</key><array>%s</array></dict></plist>\n' "$1" "$2" "$3" > "$D/$1.plist"
  plutil -lint "$D/$1.plist"; }
PYBIN="$(command -v python3)"
NEW='<key>ExitTimeOut</key><integer>60</integer><key>SoftResourceLimits</key><dict><key>NumberOfFiles</key><integer>8192</integer></dict>'
for which in asnow new; do
  extra=""; [ "$which" = new ] && extra="$NEW"
  plist "hub.slow.$which" "$extra" "<string>$PYBIN</string><string>$D/slow.py</string><string>$D/slow.$which.log</string>"
  launchctl bootstrap "$DOM" "$D/hub.slow.$which.plist"
done
sleep 3
for which in asnow new; do (/usr/bin/time -p launchctl kickstart -k "$DOM/hub.slow.$which" 2>&1 | sed "s/^/$which kickstart -k: /") & done; wait
sleep 3
for which in asnow new; do echo "-- $which"; grep -v 'still finishing' "$D/slow.$which.log"; echo "last sign: $(grep 'still finishing' "$D/slow.$which.log" | tail -1)"; launchctl bootout "$DOM/hub.slow.$which" & done; wait

echo; echo "== 2. the hub itself under the same LaunchAgent"
ENVS="<key>WorkingDirectory</key><string>$ROOT</string><key>EnvironmentVariables</key><dict><key>HOME</key><string>$D/home</string><key>PATH</key><string>$ROOT/.venv/bin:/usr/bin:/bin</string><key>HOST</key><string>127.0.0.1</string><key>PORT</key><string>2455</string><key>CODEX_LB_OAUTH_CALLBACK_HOST</key><string>127.0.0.1</string><key>CODEX_LB_TELEMETRY_ENABLED</key><string>false</string><key>CODEX_LB_PROXY_ACCOUNT_STREAM_LIMIT</key><string>96</string><key>CODEX_LB_PROXY_ACCOUNT_RESPONSE_CREATE_LIMIT</key><string>32</string></dict><key>StandardOutPath</key><string>$D/hub.out.log</string><key>StandardErrorPath</key><string>$D/hub.err.log</string>"
plist hub.rehearsal "$NEW$ENVS" "<string>/bin/bash</string><string>-c</string><string>echo \"open files \$(ulimit -n)\" &gt;&gt; $D/limit.txt; exec $ROOT/.venv/bin/codex-lb --host 127.0.0.1 --port 2455</string>"
ready() { local t0; t0=$(date +%s); for _ in $(seq 1 600); do [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:2455/health)" = 200 ] && { echo "$1: answers after $(( $(date +%s) - t0 )) s"; return 0; }; sleep 0.5; done; echo "$1: NO ANSWER"; tail -40 "$D/hub.err.log"; return 1; }
launchctl bootstrap "$DOM" "$D/hub.rehearsal.plist"; ready "first start" || exit 1
cat "$D/limit.txt"
python3 - <<'PY'
import json, time, urllib.request, urllib.error
B = "http://127.0.0.1:2455"
def ask(path, body=None, method=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(B + path, data=data, headers={"Content-Type": "application/json"} if data else {}, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as a: return a.status, json.load(a)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
t0 = time.time()
while True:
    s, d = ask("/api/dashboard/overview?timeframe=1d")
    if s == 200 or time.time() - t0 > 240: break
    first = locals().get("first") or print("overview at first:", s, json.dumps(d)[:300]) or True
    time.sleep(0.5)
print(f"overview: {s} after {time.time() - t0:.1f} s; snapshot", json.dumps(d.get("snapshot")), "| lastSyncAt" in d or "lastSyncAt" in d, "| cost points", len(d.get("trends", {}).get("cost", [])), "| bucket", d.get("timeframe", {}).get("bucketSeconds"), "| secondaryWindow", sorted((d.get("summary", {}).get("secondaryWindow") or {}).keys()))
if d.get("trends", {}).get("cost"): print("cost point keys", sorted(d["trends"]["cost"][-1]))
for p in ("/health", "/api/accounts", "/api/request-logs?limit=1000", "/api/request-logs?limit=1000&offset=1000", "/api/request-logs?limit=1000&since=2026-12-31T00:00:00Z", "/api/sticky-sessions?limit=1&accountQuery=nobody%40example.test", "/api/api-keys/", "/api/dashboard-auth/session"):
    s, d = ask(p); print(p, s, sorted(d) if isinstance(d, dict) else type(d).__name__)
print("unpin", *ask("/api/sticky-sessions/delete-filtered", {"staleOnly": False, "accountQuery": "nobody@example.test", "keyQuery": ""}))
print("settings put", ask("/api/settings", {"proxyAccountStreamLimit": 96, "proxyAccountResponseCreateLimit": 32}, "PUT")[0])
s, d = ask("/api/settings"); print("settings", s, {k: v for k, v in d.items() if k.startswith(("proxyAccountStreamLimit", "proxyAccountResponseCreateLimit"))})
print("pause of an unknown account", ask("/api/accounts/nobody/pause", {}, "POST")[0], "| reactivate", ask("/api/accounts/nobody/reactivate", {}, "POST")[0])
s, d = ask("/openapi.json")
want = {"AccountSummary": "accountId email status planType usage remainingCreditsSecondary capacityCreditsSecondary availableResetCredits resetAtSecondary deactivationReason routingPolicy", "AccountUsage": "primaryRemainingPercent secondaryRemainingPercent", "RequestLogEntry": "requestedAt conversationId accountId requestId archiveRequestId model useragentGroup status errorCode costUsd requestedServiceTier actualServiceTier"}
for name, fields in want.items():
    have = d.get("components", {}).get("schemas", {}).get(name, {}).get("properties", {})
    print(name, "missing:", [f for f in fields.split() if f not in have] or "none", "of", len(fields.split()))
PY
echo "-- restart the way we do it"
( /usr/bin/time -p launchctl kickstart -k "$DOM/hub.rehearsal" ) 2>&1 | sed 's/^/kickstart -k: /'; ready "after kickstart -k"
grep -E 'quick_check|Started server|Finished server|startup complete|shutdown complete|Logging configured|Skipping' "$D/hub.err.log" | sed "s#$D#D#g"
cat "$D/limit.txt"; grep -c -E 'Traceback' "$D/hub.err.log"
launchctl bootout "$DOM/hub.rehearsal"; echo done
