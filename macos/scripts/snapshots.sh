#!/bin/sh
# Render every main SkyDive screen to PNG, light and dark, at real size (2x),
# with sample state: popover, Settings panes, History, receipt, disclosure,
# onboarding steps and the companion overlay states.
#
#   scripts/snapshots.sh OUT_DIR [NAME,...]
#
# NAME keeps only the shots whose name contains it (for example
# `popover,settings-voice`). Windows are drawn far off every screen, so
# nothing appears on the display. No brain, CLI, microphone, Keychain or
# user settings are touched (see Tests/SkyDiveAppTests/UISnapshotsTests.swift).
set -eu
if [ $# -lt 1 ] || [ -z "$1" ]; then
  echo "usage: $0 OUT_DIR [NAME,...]" >&2
  exit 2
fi
mkdir -p "$1"
OUT="$(cd "$1" && pwd)"
cd "$(dirname "$0")"
SKYDIVE_SNAPSHOT_DIR="$OUT" SKYDIVE_SNAPSHOT_ONLY="${2:-}" ./test.sh --filter UISnapshots
ls "$OUT"/*.png
