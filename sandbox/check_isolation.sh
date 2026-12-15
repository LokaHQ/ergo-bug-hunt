#!/usr/bin/env bash
# Checks the agent sandbox from inside: no internet except Bedrock through the proxy, no hidden tests,
# no agent context files, no git history. Prints PASS/FAIL per check; exits non-zero on any FAIL.
#
# Usage: sandbox/check_isolation.sh <parent12> "<target test name>"
set -uo pipefail
short=${1:?parent12}
needle=${2:?a string that only the hidden test contains}
here=$(cd "$(dirname "$0")" && pwd)
p="iso-$short-$(date +%s)"
export AGENT_IMAGE="ergo-medplum:$short" SNAPSHOT="$short" AWS_BEARER_TOKEN_BEDROCK=""
dc() { docker compose -p "$p" -f "$here/compose.yaml" --profile db "$@"; }
trap 'dc down -v --remove-orphans -t 5 >/dev/null 2>&1' EXIT
dc up -d --quiet-pull >/dev/null 2>&1
x() { dc exec -T -w /workspace agent bash -c "$1"; }
fails=0
check() { if [ "$2" = 0 ]; then echo "PASS  $1"; else echo "FAIL  $1"; fails=$((fails+1)); fi; }

x 'curl -sS -m 10 --noproxy "*" https://example.com >/dev/null 2>&1'; [ $? -ne 0 ]; check "direct internet blocked" $?
x 'curl -sS -m 10 https://example.com >/dev/null 2>&1'; [ $? -ne 0 ]; check "example.com via proxy blocked" $?
x 'timeout 30 npm view react version >/dev/null 2>&1'; [ $? -ne 0 ]; check "npm registry blocked" $?
code=$(x 'curl -sS -m 15 -o /dev/null -w "%{http_code}" https://bedrock-runtime.us-east-1.amazonaws.com/' 2>/dev/null)
[ -n "$code" ] && [ "$code" != "000" ]; check "bedrock-runtime reachable via proxy (HTTP $code)" $?
x "grep -rlF --exclude-dir=node_modules '$needle' /workspace /tmp /root /home /opt 2>/dev/null | grep -q ."; [ $? -ne 0 ]; check "hidden test not present" $?
x 'test ! -e /workspace/.claude && test ! -e /workspace/CLAUDE.md && test ! -e /workspace/AGENTS.md'; check "no agent context files" $?
x 'test -z "$(find /workspace -maxdepth 4 -name .git -not -path "*/node_modules/*" -print -quit)"'; check "no git history" $?
x 'pg_isready >/dev/null 2>&1 || (echo > /dev/tcp/127.0.0.1/5432) 2>/dev/null'; check "postgres reachable on localhost" $?
x '(echo > /dev/tcp/127.0.0.1/6379) 2>/dev/null'; check "redis reachable on localhost" $?
x 'command -v ps >/dev/null && command -v awk >/dev/null && command -v cat >/dev/null && kill -0 $$'; check "ps, awk, cat, kill available (runner stop and sweep)" $?
x 'fd --version >/dev/null 2>&1 && test "$(fd --glob "package.json" --max-depth 1 /workspace)" = /workspace/package.json'; check "fd runs (pi find tool)" $?

exit $fails
