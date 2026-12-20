#!/bin/bash
# Build check for a staged job (docs/handoff/STAGED.md rule 4) in one command:
#   tools/stage_build.sh <id> <stage-checkout> <scratch-worktree> [lines]
# Resets the scratch worktree to origin/main, runs handoff/<id>/apply.py from the stage checkout into it, compiles,
# prints the first [lines] (default 80) error lines with paths shortened, and the error count.
set -u
id=$1; st=$2; wt=$3; n=${4:-80}
git -C "$wt" reset -q --hard origin/main && git -C "$wt" clean -qfd src
(cd "$st" && python3 "handoff/$id/apply.py" --root "$wt" 2>&1 | tail -1)
out=$(cd "$wt" && timeout 580 ./gradlew compileJava -q 2>&1)
echo "$out" | grep -E 'error:' -A1 | sed "s#$wt/src/main/java/com/simibubi/create/##" | head -"$n"
echo "errors: $(echo "$out" | grep -c 'error:')"
