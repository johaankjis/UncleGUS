#!/usr/bin/env bash
# SIMULATED checkpoint/restore of Gus's local disk (GUS_HOME) for local testing.
# This is NOT a Fly Sprite checkpoint: it only copies a directory. External memory
# (<GUS_HOME>-external-memory.json, or Upstash) is deliberately left alone.
#   scripts/sim_rollback.sh checkpoint   # copy GUS_HOME aside
#   scripts/sim_rollback.sh restore      # put the copy back (stop Gus first, start him after)
set -euo pipefail
HOME_DIR="${GUS_HOME:-$HOME/.gus}"
SNAP="${SIM_CHECKPOINT_DIR:-${HOME_DIR}.checkpoint}"
case "${1:-}" in
  checkpoint)
    rm -rf "$SNAP"; cp -a "$HOME_DIR" "$SNAP"
    echo "checkpoint: $HOME_DIR -> $SNAP (seq $(cat "$HOME_DIR/seq" 2>/dev/null || echo '?'))" ;;
  restore)
    [ -d "$SNAP" ] || { echo "no checkpoint at $SNAP" >&2; exit 1; }
    rm -rf "$HOME_DIR"; cp -a "$SNAP" "$HOME_DIR"
    echo "restored: $SNAP -> $HOME_DIR (seq $(cat "$HOME_DIR/seq" 2>/dev/null || echo '?'))" ;;
  *) echo "usage: $0 checkpoint|restore" >&2; exit 2 ;;
esac
