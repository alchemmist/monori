#!/usr/bin/env bash
# Both isolated harnesses supply probe and migrate functions and own cleanup.
rehearse_ledger() {
  local predecessor=$1 candidate=$2 log=$3 live start=$SECONDS
  probe "$predecessor" seed >"$log" &
  live=$!
  for i in {1..120}; do
    if grep -qx 'predecessor ready' "$log"; then break; fi
    kill -0 "$live" || return 1
    [[ $i != 120 ]] || return 1
    sleep 1
  done
  migrate
  probe "$candidate" candidate
  wait "$live"
  cat "$log"
  probe "$predecessor" predecessor
  probe "$candidate" confirm
  echo "Ledger rehearsal: $((SECONDS - start))s"
}
