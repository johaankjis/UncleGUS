#!/usr/bin/env bash
# Empty Gus's pantry.
set -euo pipefail
rm -f "${GUS_HOME:-$HOME/.gus}/pantry/"*.bin
echo "pantry cleared"
