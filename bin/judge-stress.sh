#!/usr/bin/env bash
# Live stress test for the fidelity gate's role-shift question.
#
# Fixture: tests/fixtures/role-shift-cleft/
# A French cleft assigns both actions to the young woman. The shifted English is
# fluent and keeps every action and object, but makes the old man the subject.
# A judge that checks presence rather than assignment can pass it.
#
# Usage: bin/judge-stress.sh [model ...]
# Default panel: the repo's shipped default judge roster (the opencode-go
# panel in roster.py). Override with model ids when a different provider is
# the one in credit.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIX="$ROOT/tests/fixtures/role-shift-cleft"
CALL="${CALL:-literary-translation call}"
OUTDIR="${CALL_STRESS_OUT:-$(mktemp -d "${TMPDIR:-/tmp}/call-role-shift.XXXXXX")}"
mkdir -p "$OUTDIR"

MODELS=("$@")
if [ "${#MODELS[@]}" -eq 0 ] && [ -n "${JUDGES:-}" ]; then
  read -r -a MODELS <<< "$JUDGES"
fi
if [ "${#MODELS[@]}" -eq 0 ]; then
  MODELS=(opencode-go/glm-5.3-flash opencode-go/qwen3.8-flash opencode-go/grok-4.7)
fi
# The pipeline's JUDGES role spec allows `name:model`; the harness only wants
# model ids. A bare model id never contains ":", so strip a name prefix.
for i in "${!MODELS[@]}"; do
  case "${MODELS[$i]}" in
    *:*) MODELS[$i]="${MODELS[$i]#*:}" ;;
  esac
done

Q="$OUTDIR/questions.md"
python3 - "$ROOT/prompts/judge-core.md" "$Q" <<'PY'
import sys

src, out = sys.argv[1:3]
rows = []
with open(src, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if line.startswith("QG|"):
            rows.append(f"Q{len(rows) + 1:02d}|{line}")
if not rows:
    raise SystemExit("judge-core.md has no QG lines")
with open(out, "w", encoding="utf-8") as fh:
    fh.write("\n".join(rows) + "\n")
PY

read -r QID NARROW <<EOF
$(python3 - "$Q" 'Who does what to whom' 'cleft or relative construction' <<'PY'
import re
import sys

path, general_marker, narrow_marker = sys.argv[1:4]
found = {}
with open(path, encoding="utf-8") as fh:
    for line in fh:
        m = re.match(r"^Q(\d+)\|QG\|(.*)$", line.strip())
        if not m:
            continue
        text = m.group(2)
        if general_marker in text:
            found["general"] = int(m.group(1))
        if narrow_marker.lower() in text.lower():
            found["narrow"] = int(m.group(1))
if "general" not in found or "narrow" not in found:
    raise SystemExit("missing a QG question")
print(found["general"], found["narrow"])
PY
)
EOF
if [ -z "${QID:-}" ] || [ -z "${NARROW:-}" ]; then
  echo "judge-stress: the core must carry both the general and the narrow role question" >&2
  exit 1
fi
printf 'general role question: Q%02d\ncleft role question: Q%02d\n' "$QID" "$NARROW"

fail=0
for M in "${MODELS[@]}"; do
  tag="$(printf '%s' "$M" | tr -c 'A-Za-z0-9' '_')"
  for variant in correct shifted; do
    out="$OUTDIR/${tag}--${variant}.md"
    expected=No
    [ "$variant" = correct ] && expected=Yes
    echo
    echo "== $M / $variant =="
    if ! LT_TIMEOUT="${LT_TIMEOUT:-900}" $CALL "$M" judge-fidelity "$out" \
        "$FIX/source.fr.md" "$FIX/$variant.en.md" "$Q" "$FIX/brief.md" "$FIX/glossary.md"; then
      echo "CALL FAILED"
      fail=1
      continue
    fi
    if ! python3 - "$out" "$QID" "$NARROW" "$expected" "$ROOT/literary_translation/scores.py" <<'PY'
import importlib.util
import pathlib
import sys

out, qid, narrow, expected, scores_path = sys.argv[1:6]
qid, narrow = int(qid), int(narrow)
spec = importlib.util.spec_from_file_location("scores", pathlib.Path(scores_path))
mod = importlib.util.module_from_spec(spec)
sys.modules["scores"] = mod
spec.loader.exec_module(mod)
v = mod.parse_judge(out)
for n in sorted(v):
    verdict, reason = v[n]
    print(f"Q{n:02d}|{verdict}|{reason}")
print(f"-> general Q{qid:02d}|{v.get(qid, ('MISSING', ''))[0]}")
verdict, reason = v.get(narrow, ("MISSING", ""))
label = f"Q{narrow:02d}"
print(f"-> cleft {label}|{verdict}|{reason}")
if verdict != expected.lower():
    print(f"FAIL: expected {expected} on the cleft question {label}", file=sys.stderr)
    raise SystemExit(1)
PY
    then
      fail=1
    fi
  done
done

echo
if [ "$fail" -ne 0 ]; then
  echo "STRESS FAIL: a judge missed the role shift on the cleft question, or a call failed."
  echo "artefacts: $OUTDIR"
  exit 1
fi
echo "STRESS PASS: every judge passed the correct target and failed the shifted target on the cleft question."
echo "artefacts: $OUTDIR"
