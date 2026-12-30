#!/usr/bin/env bash
# Smoke test of a built image: real builds in the container, as another user than root, with no network.
#   docker/smoke.sh IMAGE [tex] [office]
# `tex` says the image has TeX Live (the document is then built with lualatex as well), `office` that it has Calibre and
# LibreOffice (a Word, an EPUB and an ODT file are made, and Calibre and LibreOffice are run).
set -euo pipefail
image="$1"
variant=" ${*:2} "
work="$(mktemp -d "${SMOKE_TMP:-${TMPDIR:-/tmp}}/pdfmd-smoke.XXXXXX")"   # SMOKE_TMP: a folder the Docker VM shares (Colima shares only $HOME)
trap 'rm -rf "$work"' EXIT
chmod 777 "$work"
# shellcheck disable=SC2016  # the dollar signs are TeX math, not variables
printf '# Smoke\n\nText with $x^2$ and a table.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n' > "$work/s.md"

run() { docker run --rm --network none --user "$(id -u):$(id -g)" -v "$work":/work "$image" "$@"; }

# one output file per engine: a file removed on the host is not always gone at once inside a VM's shared folder (Colima)
run --version
run s.md -o default.pdf --no-stamp --no-backup
test -s "$work/default.pdf"
for engine in typst tectonic; do
  run s.md -e "$engine" -o "$engine.pdf" --no-stamp --no-backup
  test -s "$work/$engine.pdf"
done
if [[ "$variant" == *" tex "* ]]; then
  run s.md -e lualatex -o lualatex.pdf --no-stamp --no-backup
  test -s "$work/lualatex.pdf"
fi
if [[ "$variant" == *" office "* ]]; then
  for format in docx epub odt; do
    run s.md --to "$format" -o "s.$format" --no-stamp --no-backup
    test -s "$work/s.$format"
  done
  # the programs themselves, as the user pdfmd runs them as: Calibre (its own folder, off PATH) and LibreOffice
  docker run --rm --network none --user "$(id -u):$(id -g)" -v "$work":/work --entrypoint sh "$image" -c \
    'cd /work && /opt/pdfmd/data/pdfmd/calibre/*/ebook-convert s.epub s.mobi >/dev/null && soffice -env:UserInstallation=file:///tmp/lo --headless --convert-to pdf --outdir /work s.docx >/dev/null'
  test -s "$work/s.mobi"
  test -s "$work/s.pdf"
fi

# Colophon's page (pdfmd 3.36.123 and later): a browser outside opens it, writes a text and builds it, and the files belong to the
# person. curl is the browser: the address trades its secret for a cookie. The port is the same inside and outside.
port="${SMOKE_PORT:-8765}"
page="$(docker run -d --network bridge --user "$(id -u):$(id -g)" -p "127.0.0.1:$port:$port" -e PDFMD_SERVE_PORT="$port" -v "$work":/work "$image" --serve)"
trap 'docker rm -f "$page" >/dev/null; rm -rf "$work"' EXIT
url=""
for _ in $(seq "${SMOKE_TRIES:-60}"); do
  url="$(docker logs "$page" 2>&1 | sed -n 's/^Colophon: open //p')"
  [[ -n "$url" ]] && break
  sleep 1
done
[[ -n "$url" ]] || { docker logs "$page"; echo "the page gave no address"; exit 1; }
ask() { curl -sS --fail-with-body -b "$work/cookies" -c "$work/cookies" "$@"; }
ask -L "$url" | grep -q 'name="colophon-version"'
[[ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/api/project")" == 403 ]]                       # without the secret
[[ "$(curl -s -o /dev/null -w '%{http_code}' -b "$work/cookies" -H 'Host: example.org' "http://127.0.0.1:$port/")" == 403 ]]
# shellcheck disable=SC2016  # TeX math again
ask "http://127.0.0.1:$port/api/file" -d '{"path":"page.md","text":"# From the page\n\nText with $x^2$.\n"}' >/dev/null
job="$(ask "http://127.0.0.1:$port/api/build" -d '{"file":"page.md"}' | sed -n 's/.*"job": *"\([0-9a-f]*\)".*/\1/p')"
[[ -n "$job" ]] || { echo "the page started no build"; exit 1; }
answer=""
for _ in $(seq "${SMOKE_TRIES:-60}"); do
  answer="$(ask "http://127.0.0.1:$port/api/job/$job")"
  [[ "$answer" == *'"state": "ended"'* ]] && break
  sleep 1
done
test -s "$work/page.pdf" || { echo "$answer"; echo "the page built nothing"; exit 1; }
[[ -O "$work/page.md" && -O "$work/page.pdf" ]] || { ls -ln "$work"; echo "the files belong to somebody else"; exit 1; }
docker stop -t 20 "$page" >/dev/null
[[ "$(docker inspect -f '{{.State.ExitCode}}' "$page")" == 0 ]] || { docker logs "$page"; echo "the page did not end by itself"; exit 1; }
echo "smoke test passed: $image"
