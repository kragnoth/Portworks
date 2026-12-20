#!/usr/bin/env bash
# Fetches the pinned Create-Fly (Fabric, MC 26.1.2) snapshot used as a reference for Catnip / Ponder / Flywheel and
# 26.1 rendering code. Read-only reference: never build against it. Usage: bash tools/fly/fetch.sh [dir]
set -e
DIR="${1:-${MODKIT_FLY:-/home/claude/src/create-fly}}"
COMMIT=797422db248e873af58e860dbbfd8e05d4d35ab9   # branch 26.1, 2026-06-15, mod 6.0.9, MC 26.1.2
if [ -d "$DIR/.git" ] && [ "$(git -C "$DIR" rev-parse HEAD)" = "$COMMIT" ]; then echo "ok: $DIR"; exit 0; fi
rm -rf "$DIR"; mkdir -p "$DIR"
git -C "$DIR" init -q
git -C "$DIR" remote add origin https://github.com/ZurrTum/Create-Fly
git -C "$DIR" fetch -q --depth 1 origin "$COMMIT"
git -C "$DIR" checkout -q FETCH_HEAD
echo "fetched Create-Fly $COMMIT -> $DIR"
