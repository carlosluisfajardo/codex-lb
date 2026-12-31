#!/bin/bash
# The store rehearsal at the real size, on a machine that is not the owner's Mac. Made-up rows only; the rehearsal itself has no network.
#   run.sh shape | size [GB]        REHEARSE_WARM= before it: nothing of the store in memory (a scan then takes over 13 minutes on a rented disk)
#   NEW_AT=<full hash> (and NEW_FROM=<repository>): another state than 42fec2a2, for instance one with more steps
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$PWD/out; mkdir -p "$out"
work=$(mktemp -d /tmp/store-XXXXXX); cd "$work"
df -h "$work" | tail -1
[ "$(df --output=avail -B1G "$work" | tail -1)" -ge 62 ] || { echo "less than 62 GB free here: not begun"; exit 3; }
mkdir uv && curl -fsSL "https://github.com/astral-sh/uv/releases/download/0.14.0/uv-$(uname -m)-unknown-linux-gnu.tar.gz" | tar -xz -C uv --strip-components 1
export PATH="$work/uv:$PATH" UV_CACHE_DIR="$work/uv-cache"
get() { git init -q "$1" && git -C "$1" fetch -q --depth 1 "$2" "$3" && git -C "$1" checkout -q --detach FETCH_HEAD && git -C "$1" log -1 --format="$1 %H"; }
get old https://github.com/carlosluisfajardo/codex-lb.git b264b4aa39207548b668643f81d56b2699578aee
get new "${NEW_FROM:-https://github.com/Soju06/codex-lb.git}" "${NEW_AT:-42fec2a294d12088ec22a20ed4b8f00ea21e5a06}"
for tree in old new; do (cd "$tree" && uv sync --frozen --no-dev -q --managed-python --python 3.14); done
mkdir store
status=0
sudo -n unshare --net -- bash -c 'ip link set lo up; exec setpriv --reuid="$1" --regid="$2" --init-groups env HOME="$3" PATH="$4" REHEARSE_WARM="$5" REHEARSAL="$3/store" OLD_TREE="$3/old" NEW_TREE="$3/new" "$3/old/.venv/bin/python" "${@:6}"' \
  - "$(id -u)" "$(id -g)" "$work" "$PATH" "${REHEARSE_WARM-1}" "$here/rehearse.py" "$@" || status=$?
cp store/logs/* "$out/" 2>/dev/null || true
exit $status
