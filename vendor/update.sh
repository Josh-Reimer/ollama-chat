#!/bin/sh
# Rebuilds vendor/searxng from pinned upstream versions. Needs git, pip and strip.
#
# The other dependencies of SearXNG are Debian packages, see debian/control. Only
# curl_cffi (x86-64 binary) and valkey are missing in Debian 13.
set -eu
commit=34c191342322802232b0769e07c3bf5c48e22a93
version=2026.12.26
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

git init -q "$work/src"
git -C "$work/src" fetch -q --depth 1 https://github.com/searxng/searxng.git $commit
git -C "$work/src" checkout -q FETCH_HEAD
python3 -m venv "$work/venv"
"$work/venv/bin/pip" install -q --no-deps --no-compile --only-binary :all: \
  --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 \
  --platform manylinux2014_x86_64 --target "$work/lib" \
  curl_cffi==0.17.1 valkey==6.1.1

out="$work/searxng"
mkdir "$out"
cp -r "$work/src/searx" "$work/src/LICENSE" "$work/src/AUTHORS.rst" "$out"
for name in curl_cffi valkey; do
  cp -r "$work/lib/$name" "$work/lib/$name"-*.dist-info "$out"
done
rm -f "$out"/*.dist-info/RECORD "$out"/*.dist-info/INSTALLER "$out"/*.dist-info/REQUESTED
strip --strip-unneeded "$out/curl_cffi/_wrapper.abi3.so"
chmod 644 "$out/curl_cffi/_wrapper.abi3.so"

# The app only uses the JSON API, so the web interface is left out. SearXNG does not
# start without the two folders.
rm -rf "$out/searx/static" "$out/searx/translations"
mkdir "$out/searx/static" "$out/searx/translations"
echo "Left out, see vendor/update.sh" | tee "$out/searx/static/README" \
  > "$out/searx/translations/README"
cat > "$out/searx/version_frozen.py" <<EOF
# SPDX-License-Identifier: AGPL-3.0-or-later
VERSION_STRING = VERSION_TAG = DOCKER_TAG = "$version+$(echo $commit | cut -c1-9)"
GIT_URL = "https://github.com/searxng/searxng"
GIT_BRANCH = "master"
EOF
find "$out" -name __pycache__ -prune -exec rm -rf {} +
find "$out" -type f ! -perm 644 -exec chmod 644 {} +

rm -rf searxng
mv "$out" searxng
