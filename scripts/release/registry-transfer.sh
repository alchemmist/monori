#!/usr/bin/env bash
# Reserve exit 75 for an unambiguous transport failure during a registry write.
set -euo pipefail
case "$1 $2 $3" in
'skopeo copy '* | 'regctl image import') ;;
*) exit 1 ;;
esac
exec 3>&1
if error=$("$@" 2>&1 >&3); then
  if [[ -n $error ]]; then printf '%s\n' "$error" >&2; fi
  exit 0
else
  status=$?
fi
printf '%s\n' "$error" >&2
# Reject mixed diagnostics, auth errors, signals and unknown client failures.
[[ $status == 1 && $error != *$'\n'* ]] || exit 1
shopt -s nocasematch
[[ ! $error =~ (denied|auth|token|forbidden|certificate|mismatch|invalid|401|403) ]] || exit 1
transient='(^|: |status code |status: )(502 Bad Gateway|503 Service Unavailable|504 Gateway Timeout|connection reset by peer|i/o timeout|TLS handshake timeout)"?$'
if [[ $error =~ $transient ]]; then exit 75; fi
exit 1
