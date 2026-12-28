#!/bin/sh
# Runs the app from the source tree, without Meson or installing anything.
set -eu
cd "$(dirname "$0")"
id=io.github.josh_reimer.OllamaChat
out="$PWD/.run"
version=$(sed -n "s/^  version: '\(.*\)',/\1/p" meson.build)

mkdir -p "$out/share/glib-2.0/schemas" "$out/share/icons"
ln -sfn "$PWD/src" "$out/ollama_chat"
ln -sfn "$PWD/data/icons/hicolor" "$out/share/icons/hicolor"
cp "data/$id.gschema.xml" "$out/share/glib-2.0/schemas/"
glib-compile-schemas "$out/share/glib-2.0/schemas"
glib-compile-resources --sourcedir=src --target="$out/ollama-chat.gresource" \
  src/ollama-chat.gresource.xml
sed "s|@APP_ID@|$id|; s|@VERSION@|$version|; s|@SEARXNG_DIR@|$PWD/vendor|" src/config.py.in > src/config.py
sed "s|@PKGDATADIR@|$out|; s|@LOCALEDIR@|$out/share/locale|" src/ollama-chat.in > "$out/ollama-chat"

export XDG_DATA_DIRS="$out/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
export OLLAMA_CHAT_PROFILE="${OLLAMA_CHAT_PROFILE-experiment}"
exec python3 "$out/ollama-chat" "$@"
