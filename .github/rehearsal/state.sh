#!/usr/bin/env bash
# Put one state of codex-lb into ./src
set -euo pipefail
NEWEST="${NEWEST:-42fec2a294d12088ec22a20ed4b8f00ea21e5a06}"
RUNNING_BASE="${RUNNING_BASE:-b264b4aa39207548b668643f81d56b2699578aee}"
here="$(cd "$(dirname "$0")" && pwd)"
git clone --quiet --filter=blob:none https://github.com/Soju06/codex-lb.git src
cd src
git config user.name rehearsal
git config user.email rehearsal@example.invalid
case "$1" in
  running)
    git fetch --quiet https://github.com/carlosluisfajardo/codex-lb.git "$RUNNING_BASE"
    git checkout --quiet --detach "$RUNNING_BASE"
    git apply --index "$here/running-tip.patch"
    ;;
  newest) git checkout --quiet --detach "$NEWEST" ;;
  newest-with-open-repairs)
    git checkout --quiet --detach "$NEWEST"
    for sha in 697d684d9d20d6f0f250c2dff684cc9dd23dd7aa:2875 4a243775986c52ddb94d10b15a698f59ef210a54:2876 \
               3c52d7fcaad4c988f8fb545fe8b319331b3b9a78:2877 45169b36b9742248a2b567500b1bb936bcf2aa33:2878 \
               206861bdb580d30f2dd0c8c4bfc3fac785704c8e:2882 d90e18d3dcfdbcdcfbe1847cd47b1bfcfd7b3f58:2883 \
               9d0452dc78f7ef00c3f6a14be2ad550e65759161:2884 ba9dccd9fc143d4db3b0a494e263a4d94885b9b8:2886 \
               20af383276891840704344a6859ff7d232115e16:2888 d91560b80008577b3fa2cc95357284ca4b1deea6:2889 \
               75c8214042d02590e6e5a4d5991dfbcb84757899:2896; do
      git fetch --quiet origin "pull/${sha#*:}/head"
      git merge --quiet --no-edit "${sha%%:*}"
    done
    ;;
  *) echo "unknown state $1" >&2; exit 2 ;;
esac
git log --oneline -1
