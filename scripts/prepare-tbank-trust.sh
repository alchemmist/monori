#!/bin/sh
set -eu
umask 077
target=${1:?Specify a new private directory for the T-Bank trust store}
mkdir -m 700 "$target"
cd "$target"
curl -fsSL --proto '=https' --proto-redir '=https' --max-time 30 \
    https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt -o root.pem
openssl x509 -in root.pem -outform DER -out root.der
pin=d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31
[ "$(openssl dgst -sha256 -r root.der | cut -d ' ' -f 1)" = "$pin" ] || exit 1
certutil -N -d sql:. --empty-password
certutil -A -d sql:. -n 'Russian Trusted Root CA' -t 'C,,' -i root.der
certutil -L -d sql:. -n 'Russian Trusted Root CA' -r > installed.der
cmp root.der installed.der
