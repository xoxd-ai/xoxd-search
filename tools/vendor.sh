#!/usr/bin/env bash
# Re-vendor a pinned upstream tree from a local git checkout. No network.
#
#   tools/vendor.sh searxng  /path/to/searxng-checkout  <commit>
#   tools/vendor.sh xoxd_theme /path/to/xoxd-theme-checkout <commit>
#
# It extracts the paths named in third_party/<name>.vendor.json at <commit>,
# rewrites the per-file manifest and prints the archive sha256 to put in the
# vendor json. The overlay files of searxng are then re-applied by hand and
# reviewed as their own commit, so the pristine import stays one commit.
set -euo pipefail

name="$1"
src="$2"
commit="$3"
root="$(cd "$(dirname "$0")/.." && pwd)"
meta="$root/third_party/$name.vendor.json"
dest="$root/third_party/$name"

mapfile -t paths < <(python3 -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["paths"]))' "$meta")

rm -rf "$dest"
mkdir -p "$dest"
git -C "$src" archive --format=tar "$commit" "${paths[@]}" | tar -x -C "$dest"
echo "archive sha256: $(git -C "$src" archive --format=tar "$commit" "${paths[@]}" | sha256sum | cut -d' ' -f1)"

(
  cd "$dest"
  find . -type f | LC_ALL=C sort | sed 's|^\./||' | while read -r f; do
    printf '%s  %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$f"
  done
) >"$root/third_party/$name.upstream.sha256"
echo "manifest sha256: $(sha256sum "$root/third_party/$name.upstream.sha256" | cut -d' ' -f1)"
