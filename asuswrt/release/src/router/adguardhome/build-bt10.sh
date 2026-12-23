#!/bin/sh
# Build the tagged upstream source with the BT10 integration. GPL-3.0.
# Run on the build host with Go >= 1.27.5, Node 24, npm and GNU patch.
set -eu
test "$#" = 1 || { echo "Usage: $0 OUTPUT" >&2; exit 2; }
out=$(realpath -m "$1")
host=${BT10_AGH_HOST_OUT:-}
if [ -n "$host" ]; then
    host=$(realpath -m "$host")
    test "$out" != "$host" || { echo "Use separate ARM and host outputs" >&2; exit 2; }
fi
cd "$(dirname "$0")"
src=$PWD
grep '  AdGuardHome-1.0.3.tar.gz$' SHA256SUMS | sha256sum -c -
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tar -xzf AdGuardHome-1.0.3.tar.gz -C "$work"
cd "$work/AdGuardHome-1.0.3"
patch --batch --fuzz=0 -p1 < "$src/bt10/native.patch"
cp "$src/bt10/settings.go" internal/home/bt10.go
cp "$src/bt10/subscriptions.go" internal/filtering/bt10.go
(
    cd client_v2
    npm ci --no-audit --no-fund --no-progress
    npm run build-prod
)
test -s build/static/login.html && test -s build/static/index.html || exit 1
v=github.com/AdguardTeam/AdGuardHome/internal/version
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 go build -mod=readonly -buildvcs=false -trimpath \
    -ldflags="-s -w -X $v.version=v1.0.3 -X $v.channel=release -X $v.goarm=7" -o "$out" .
if [ -n "$host" ]; then
    CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -mod=readonly -buildvcs=false -trimpath \
        -ldflags="-s -w -X $v.version=v1.0.3 -X $v.channel=release" -o "$host" .
fi
