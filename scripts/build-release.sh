#!/usr/bin/env bash
# Package the committed tree only. Untracked files and local state never enter the archive.
set -euo pipefail
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
OUT=${1:-"$ROOT/dist"}
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
cd "$ROOT"
git diff --quiet HEAD -- || { echo "Commit tracked changes before packaging." >&2; exit 1; }
version=$(git show HEAD:appsbx/__init__.py | sed -n 's/^__version__ = "\([0-9a-z.]*\)"$/\1/p')
[[ -n "$version" ]] || { echo "Missing release version." >&2; exit 1; }
name="appsbx-$version-linux-x86_64"
tmp=$(mktemp "$OUT/.archive.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
git archive --format=tar --prefix="$name/" HEAD | gzip -n -9 > "$tmp"
mv "$tmp" "$OUT/$name.tar.gz"
cd "$OUT"
sha256sum "$name.tar.gz" > "$name.tar.gz.sha256"
printf 'Created %s/%s.tar.gz\n' "$OUT" "$name"
