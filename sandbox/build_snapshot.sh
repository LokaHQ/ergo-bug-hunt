#!/usr/bin/env bash
# Builds the task snapshot for one fix commit: the tree at the fix's parent, with no git history and
# no agent context files, baked into the image ergo-medplum:<parent12>.
# The pristine source stays in sandbox/build/<parent12>/src for diffing agent changes later.
#
# Usage: sandbox/build_snapshot.sh <medplum-clone> <fix-commit>
set -euo pipefail

clone=${1:?path to a medplum clone}
fix=${2:?fix commit}
here=$(cd "$(dirname "$0")" && pwd)

parent=$(git -C "$clone" rev-parse "$fix^")
short=${parent:0:12}
ctx="$here/build/$short"

rm -rf "$ctx"
mkdir -p "$ctx/src"
git -C "$clone" archive --format=tar "$parent" | tar -x -C "$ctx/src"

# Agent context files would steer some models more than others. List what is removed.
removed=()
while IFS= read -r p; do
  removed+=("${p#"$ctx/src/"}")
  rm -rf "$p"
done < <(find "$ctx/src" \( -name CLAUDE.md -o -name AGENTS.md -o -name GEMINI.md -o -name .claude -o -name .cursor -o -name .kiro -o -name copilot-instructions.md -o -name .windsurfrules -o -name .codex \) -prune -print)
printf '%s\n' "${removed[@]:-}" > "$ctx/removed_context_files.txt"
echo "removed agent context files: ${removed[*]:-none}"

cp "$here/Dockerfile" "$ctx/Dockerfile"
docker build --platform linux/arm64 -t "ergo-medplum:$short" "$ctx"
echo "built ergo-medplum:$short (fix $fix, parent $parent)"
