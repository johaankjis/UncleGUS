#!/usr/bin/env bash
# Fill Gus's stomach (pantry) to trigger STUFFED. Size per dish: DISH_SIZE (default 400M).
set -euo pipefail
PANTRY="${GUS_HOME:-$HOME/.gus}/pantry"
SIZE="${DISH_SIZE:-400M}"
mkdir -p "$PANTRY"
for dish in turkey stuffing yams pie gravy; do
  fallocate -l "$SIZE" "$PANTRY/$dish.bin" 2>/dev/null || truncate -s "$SIZE" "$PANTRY/$dish.bin"
  echo "fed $dish ($SIZE)"
  sleep "${FEED_DELAY:-2}"
done
