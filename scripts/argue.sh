#!/usr/bin/env bash
# Spike CPU on all cores for ARGUE_S seconds (default 40) to trigger HEATED.
for i in $(seq "$(nproc)"); do timeout "${ARGUE_S:-40}" sh -c 'while :; do :; done' & done; wait
