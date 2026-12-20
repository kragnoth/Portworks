# Staged hand-off jobs (apply-script protocol)

For the jobs under `handoff/<id>/` with a `PROGRESS.md` (list: [`ROADMAP.md`](ROADMAP.md)). The owner tests
each job and then merges it **by running its `apply.py` on main**, not by merging the branch. Every edit to an
existing file is a scripted, idempotent operation, so jobs merged in any order on top of each other don't lose
each other's lines.

Read this file, then your job's `handoff/<id>/README.md` and `PROGRESS.md`. Owner rules from `AGENTS.md` apply
(commit as Kragnoth, no game launch, low token use). Don't use `modkit task` / `modkit install` on these folders.

## Folder layout

```
handoff/<id>/
  README.md     the job: goal, steps, the edits apply.py must make, owner test list
  PROGRESS.md   checkpoint log: what's done, what's next, open questions (keep it current)
  ref/create/   Create 6.0.11 sources you port from (read-only, path = under com/simibubi/create/)
  ref/fly/      Create-Fly 26.1 sources, the 26.1 rendering/API template (read-only, com/zurrtum/create/)
  port/         YOUR OUTPUT: new files, at their final repo path (port/src/main/java/..., port/src/main/resources/...)
                (may already hold staged resources: tags, lang)
  apply.py      YOUR OUTPUT: copies port/ and makes every edit to existing files (template provided)
```

`ref/` and `port/` sit outside `src/`, so nothing in them compiles or loads until `apply.py` runs. Licences:
`ref/create` is Create (MIT); `ref/fly` is Create-Fly (CC0, its Create-derived code MIT).

## Rules for the work

1. **Branch** `stage/<id>` off `main`. Commit **only** `handoff/<id>/` (port/, apply.py, PROGRESS.md, README
   answers). Never commit changes under `src/` on the branch.
2. **New files** go in `port/` at their real path. Drafts: `$M port <Create class> --into handoff/<id>/port/src/main/java`
   (`M="python3 tools/modkit/modkit.py"`), then fix by hand, using `ref/fly` for the 26.1 shape.
   `$M draft <Class> --out DIR` (stored convert draft + today's xform rules) is often the better start: it is
   Create's own code. `ref/fly` is a different port (`com.zurrtum.create`, split client/server classes, 50-160
   lines off per file), so use it for 26.1 API shapes, not to copy whole files.
   - **Catnip / Ponder / Flywheel are dependencies** (6.12.0). Run `python3 tools/port_imports.py handoff/<id>/port`
     on your drafts: a `foundation.lib` class where the port has one, else the real Catnip 26.1.2 class (its packages
     moved under `api` / `api.client`; sources via `bash tools/libs/fetch.sh`). Don't copy Catnip / Ponder classes out
     of `ref/fly` (`com.zurrtum.create.*.catnip` / `.ponder`) into the port, and don't add new `foundation.lib`
     stand-ins for classes the real library has. Every renderer needs its block entity renderer; a Flywheel visual
     may be added on top (as in Create), not instead.
   - Registrations, shapes and builder calls Create makes in `AllBlocks` / `AllShapes` (Registrate) are not in
     `ref/create` per block: read them from the Create jar with `javap -c -p` on `AllBlocks` / `AllShapes`.
   - A long block of new code for an existing file (a Contraption method, say) goes in `handoff/<id>/snippets/`
     and `apply.py` inserts it from there, so `apply.py` stays readable.
3. **Edits to existing files** are only ever `apply.py` operations (`tools/stagekit.py`):
   `insert_after` / `insert_before` (anchor = a unique literal line, or `re:` pattern), `replace` (old text must
   occur once; the new text must be distinctive), `add_import`, `merge_json`, `add_tag`, `delete` (only with
   `expect_contains`). Rules:
   - anchor on stable lines that other jobs won't edit (a method signature, a registration line), never on a
     line number or on a blank line;
   - one small op per change; don't replace whole methods when an insert will do;
   - never `copy_tree(owns=...)` a file another job edits. The only `owns` / `delete` allowed are the ones the
     README names (placeholders this job supersedes).
4. **Build check in a throwaway worktree**, never in your branch's `src/`:
   ```
   git worktree add /tmp/wt-<id> origin/main        # once (or: git -C /tmp/wt-<id> reset --hard origin/main)
   python3 handoff/<id>/apply.py --root /tmp/wt-<id>   # must end "0 conflict(s), 0 failure(s)"
   python3 handoff/<id>/apply.py --root /tmp/wt-<id>   # second run: everything "already there"
   cd /tmp/wt-<id> && ./gradlew -q compileJava 2>&1 | grep -c "error:"   # 0
   python3 tools/modkit/modkit.py check             # (in the worktree) errors 0
   ```
   Only ever bring files in with `apply.py`: never `rsync` / `cp` `port/` into the worktree. `copy_tree` *merges*
   `lang/en_us.json` and tag files, a plain copy overwrites them (hundreds of false `LANG_MISSING`).
   Recreate the worktree from `origin/main` whenever main moves, so you test against what the owner will merge
   onto. Only `compileJava`: no `runClient`, `runServer`, `build` or jars.
5. **Dependencies**: if your job depends on another staged job that isn't on main yet, apply that job's
   `apply.py` (from its branch: `git show origin/stage/<dep>:...` or a second checkout) to the worktree first, then
   yours. Your `apply.py` must still only contain your own changes.

## Checkpoints (so a run that runs out of tokens loses nothing)

The README splits the job into numbered steps. Each step must end with the worktree compiling.
After **every** step:

1. update `PROGRESS.md`: tick the step, write the **next step** and anything the next agent must know (decisions
   made, anchors chosen, traps found) in a few lines;
2. commit (`git -c user.name=Kragnoth -c user.email=kragnoth@users.noreply.github.com commit`) and
   `git push -u origin stage/<id>`.

Stop at a checkpoint (don't start a new step) when you have used about two thirds of your budget, or when a step
grows past what the README expects: write why in `PROGRESS.md` and push. The next agent starts from
`PROGRESS.md`, not from the beginning. Don't read whole large `ref/` files: `grep -n` for the method, then read
that range.

## Finishing

`PROGRESS.md` shows every step ticked, plus: the final apply output, differences from Create, and the owner test
list from the README (edit it if what you built differs). Push. Reply to the owner in a few lines.

## Owner: test and merge

```fish
# test a job
git fetch; git switch -c test/<id> origin/main
git checkout origin/stage/<id> -- handoff/<id>
python3 handoff/<id>/apply.py
./gradlew build                                  # then test in game; afterwards: git switch main; git branch -D test/<id>
# (needs another job first? apply that job's folder the same way before this one)
# merge it: on main, bring in the stage folder and run its script, then commit the result
git switch main; git pull
git checkout origin/stage/<id> -- handoff/<id>
python3 handoff/<id>/apply.py --check; and python3 handoff/<id>/apply.py
git add -A; git commit -m "Merge stage <id> (apply.py)"; git push
```

A CONFLICT or FAIL line means the project moved under the job (another merge changed an anchor): the script
leaves those spots untouched, so fix the named op in `apply.py` (or the file by hand) and rerun; it skips
everything already applied. After a job is merged its folder can stay (ref for later jobs) or be removed with
`git rm -r handoff/<id>`.

Build check in one command: `tools/stage_build.sh <id> <stage checkout> <scratch worktree of origin/main>` (reset, apply,
compileJava, first errors + count). Lang keys the job's code uses: `$M lang --copy --into handoff/<id>/port/src/main/resources/assets/create/lang/en_us.json`.
