#!/usr/bin/env bash
# Regenerates the mechanical columns of catalogue/candidates.tsv from Medplum's public git history.
# The category_seed column is a manual label and is not produced here.
#
# Usage: scan_medplum_fixes.sh <medplum-clone> [pinned-head] [since] [snapshot-date]
# A blobless clone is enough: git clone --filter=blob:none --no-checkout https://github.com/medplum/medplum.git
# Note: the script rewrites the clone's index (git read-tree) to run the apply checks.
set -euo pipefail

repo=${1:?path to a medplum clone}
head=${2:-bb8e5aa1ce9c5efd1d05dbf61826e2ae15093d75}
since=${3:-2026-10-01}
snapshot_date=${4:-2026-10-01T00:00:00}

pattern='(access ?polic|compartment|authoriz|permission|security|leak|redact|hidden field|audit|smart scope|scope|membership|privilege|redirect|pkce|password|expunge|export|binary|attachment)'
test_re='\.test\.ts$'
cd "$repo"
snapshot=$(git rev-list -1 --before="$snapshot_date" "$head")

printf 'commit\tdate\tprovenance\tsrc_diff(files,+,-)\treverts_on_pinned_head\tbug_code_at_snapshot\tsubject\n'

git log "$head" --since="$since" -i -E --grep="$pattern" --format=%h \
  -- packages/server packages/core packages/fhir-router |
while read -r h; do
  subject=$(git log -1 --format=%s "$h" | sed -E 's/^ +//')
  grep -qiE '^fix|fix\(' <<<"$subject" || continue
  all_files=$(git show --name-only --format= "$h")
  grep -qE "$test_re" <<<"$all_files" || continue

  body=$(git log -1 --format=%B "$h")
  if grep -qiE 'co-authored-by: claude' <<<"$body"; then prov=C
  elif grep -qiE 'copilot|codex|cursor|devin|gemini|openai|kiro' <<<"$body"; then prov=O
  else prov=H; fi

  src=()
  while IFS= read -r f; do [ -n "$f" ] && src+=("$f"); done < <(grep -vE "$test_re|^packages/docs/|\.md$" <<<"$all_files" || true)
  [ ${#src[@]} -eq 0 ] && continue
  stat=$(git show --shortstat --format= "$h" -- "${src[@]}" | sed -E 's/ files? changed//; s/ insertions?\(\+\)//; s/ deletions?\(-\)//; s/^ +//')

  git read-tree "$head"
  if git diff "$h^" "$h" -- "${src[@]}" | git apply --cached -R --check 2>/dev/null; then rev=clean; else rev=conflict; fi
  git read-tree "$snapshot"
  if git diff "$h^" "$h" -- "${src[@]}" | git apply --cached --check 2>/dev/null; then fwd=present; else fwd=drifted; fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$h" "$(git log -1 --format=%ad --date=short "$h")" "$prov" "$stat" "$rev" "$fwd" "$subject"
done
