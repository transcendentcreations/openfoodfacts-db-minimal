#!/bin/bash
# Packages the barcode pack as an Apple-hosted asset pack (yum-ios: docs/research/background-assets.md).
#
#   scripts/apple_asset_pack.sh <pack-folder> <out.aar>
#
# <pack-folder> holds world.sqlite and manifest.json as build.py writes them
# (the manifest's "format", "exported", "products", "installedSha256" are what
# the app reads; world.sqlite must be the UNCOMPRESSED database: Apple compresses the archive).
# Needs `xcrun ba-package` (Xcode 26 or later, macOS 26). Uploads nothing.
set -euo pipefail

folder="${1:?pack folder}"
out="${2:?output .aar}"
[ -f "$folder/world.sqlite" ] && [ -f "$folder/manifest.json" ] || { echo "need world.sqlite and manifest.json in $folder" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/BarcodePack"
# A clone on APFS, a copy elsewhere.
cp -c "$folder/world.sqlite" "$work/BarcodePack/world.sqlite" 2>/dev/null || cp "$folder/world.sqlite" "$work/BarcodePack/world.sqlite"
cp "$folder/manifest.json" "$work/BarcodePack/manifest.json"

# `essential` for both a first install and an app update, so phones already on an older Yum get it with the update that reads it (1.1).
cat > "$work/Manifest.json" <<'JSON'
{
  "assetPackID": "BarcodePack",
  "downloadPolicy": {
    "essential": { "installationEventTypes": ["firstInstallation", "subsequentUpdate"] }
  },
  "fileSelectors": [
    { "file": "BarcodePack/world.sqlite" },
    { "file": "BarcodePack/manifest.json" }
  ],
  "platforms": ["iOS"]
}
JSON

( cd "$work" && xcrun ba-package evaluate Manifest.json >/dev/null && xcrun ba-package package Manifest.json --output-path "$(cd "$(dirname "$out")" && pwd)/$(basename "$out")" --quiet )
ls -l "$out"
