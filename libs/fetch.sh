#!/usr/bin/env bash
# Fetches the sources of the Create team libraries the port depends on (Catnip, Ponder, Flywheel; their own NeoForge
# 26.1.2 builds from maven.createmod.net) for reading and for tools/port_imports.py. Versions come from
# gradle.properties. Usage: bash tools/libs/fetch.sh [dir]   (default $MODKIT_LIBS or /home/claude/src/createmod-libs)
set -e
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DIR="${1:-${MODKIT_LIBS:-/home/claude/src/createmod-libs}}"
prop() { grep "^$1=" "$ROOT/gradle.properties" | cut -d= -f2-; }
M=https://maven.createmod.net
get() {  # group-path artifact version
  local out="$DIR/$2"
  [ -f "$out/.version" ] && [ "$(cat "$out/.version")" = "$3" ] && { echo "ok: $2 $3"; return; }
  rm -rf "$out"; mkdir -p "$out"
  curl -sfL -o "$out.jar" "$M/$1/$2/$3/$2-$3-sources.jar"
  (cd "$out" && unzip -q -o "$out.jar") && rm "$out.jar" && echo "$3" > "$out/.version"
  echo "fetched $2 $3 -> $out"
}
mkdir -p "$DIR"
get net/createmod/catnip catnip-neoforge "$(prop catnip_version)"
get net/createmod/ponder ponder-neoforge "$(prop ponder_version)"
get dev/engine-room/flywheel flywheel-neoforge "$(prop flywheel_version)"
