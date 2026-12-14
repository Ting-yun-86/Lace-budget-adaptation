#!/usr/bin/env bash
# Encrypt before upload. The worker receives the public certificate only.
set -euo pipefail
scope="$1"
case "$scope" in
  verification) member="$GITHUB_SHA" ;;
  eng0[1-4]) member="$GITHUB_SHA/matrix/$scope" ;;
  *) exit 2 ;;
esac
[[ "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ]]
directory=artifacts/m3/acceptance
test -d "$directory/$member"
tar -C "$directory" -cf - "$member" | xz -T 1 -4 > "$RUNNER_TEMP/$scope.txz"
openssl cms -encrypt -binary -aes-256-gcm -in "$RUNNER_TEMP/$scope.txz" \
  -outform DER -out "$RUNNER_TEMP/$scope.cms" -recip configs/m3/ci-recipient.pem \
  -keyopt rsa_padding_mode:oaep -keyopt rsa_oaep_md:sha256
sha256sum "$RUNNER_TEMP/$scope.cms"
