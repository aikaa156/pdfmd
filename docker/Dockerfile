# syntax=docker/dockerfile:1
# pdfmd in a container: Markdown to PDF with nothing installed on the host but Docker.
#
#   docker run --rm -v "$PWD":/work ghcr.io/aliperdehan/pdfmd report.md
#
# Colophon in the browser, for the folder (the address with its secret stands in the output):
#
#   docker run --rm -it -p 127.0.0.1:8765:8765 -v "$PWD":/work ghcr.io/aliperdehan/pdfmd --serve
#
# One file, four variants chosen by build arguments (CI builds them all; see .github/workflows/publish.yml):
#   slim   (the default)  Pandoc, Typst, Tectonic, pdfmd's default fonts
#   TEX=1                 + TeX Live's LuaTeX and XeTeX, for documents that need lualatex (`engine: lualatex`)
#   OFFICE=1              + Calibre and LibreOffice, for `--to epub|docx|odt` and the office input formats
#   TEX=1 OFFICE=1        both
# The release is installed from PyPI, so PDFMD_VERSION must be a version that is already there.
FROM python:3.13-slim

ARG PDFMD_VERSION
ARG TEX=0
ARG OFFICE=0
ARG INSTALL_TIMEOUT=300

LABEL org.opencontainers.image.source="https://github.com/aliperdehan/pdfmd" \
      org.opencontainers.image.description="pdfmd: Markdown to a good-looking PDF (Pandoc wrapper)" \
      org.opencontainers.image.licenses="MIT"

# pdfmd keeps the tools it downloads under XDG_DATA_HOME and its caches under XDG_CACHE_HOME. Both live outside any
# user's home and are writable by everyone, so `docker run --user "$(id -u):$(id -g)"` works, and HOME is a folder
# that exists whoever runs it.
ENV XDG_DATA_HOME=/opt/pdfmd/data \
    XDG_CACHE_HOME=/opt/pdfmd/cache \
    HOME=/tmp \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    QT_QPA_PLATFORM=offscreen \
    CALIBRE_CONFIG_DIRECTORY=/tmp/calibre

RUN test -n "$PDFMD_VERSION" || { echo "build argument PDFMD_VERSION is required"; exit 1; }; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates fontconfig xz-utils; \
    if [ "$TEX" = 1 ]; then \
      apt-get install -y --no-install-recommends latexmk lmodern texlive-luatex texlive-xetex \
        texlive-latex-recommended texlive-latex-extra texlive-fonts-recommended texlive-science texlive-pictures; \
    fi; \
    if [ "$OFFICE" = 1 ]; then \
      apt-get install -y --no-install-recommends libreoffice-writer-nogui \
        libegl1 libopengl0 libglx0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xkb1 libxcb-image0 \
        libxcb-render-util0 libxkbcommon0 libxkbcommon-x11-0 libnss3 libxdamage1 libxcomposite1 libxrandr2 libxtst6 libasound2t64; \
    fi; \
    rm -rf /var/lib/apt/lists/*

# pip may need a few seconds before a release that was uploaded a minute ago is listed.
RUN for attempt in 1 2 3 4 5 6; do \
      pip install "pdfmd-cli==$PDFMD_VERSION" && break; \
      [ "$attempt" = 6 ] && exit 1; \
      sleep 20; \
    done

# Pandoc and Typst (`full`), Tectonic (`core:tex`), the default fonts (both bring them), and Calibre when asked, all fetched into
# $XDG_DATA_HOME/pdfmd, each file checked against its SHA-256.
# The release lookups ask GitHub's API, which refuses anonymous callers from busy runners (the amd64 builds of 3.33.333 got
# no Tectonic with a checksum): CI hands its token in as a build secret, mounted for this step only, never in the image.
# The fonts may come from a CTAN mirror picked at random, and one that stalls would stall the build: each try gets a time limit,
# and a failed one is repeated. All of it is ONE step: a second install replaces the fonts' folders by renaming them, and Docker
# lets no later step rename a folder of an earlier one ("Invalid cross-device link").
RUN --mount=type=secret,id=github_token,required=false \
    mkdir -p "$XDG_DATA_HOME" "$XDG_CACHE_HOME" \
    && if [ -s /run/secrets/github_token ]; then GITHUB_TOKEN="$(cat /run/secrets/github_token)"; export GITHUB_TOKEN; fi \
    && fetch() { \
         for attempt in 1 2 3 4 5; do \
           timeout "$INSTALL_TIMEOUT" pdfmd --install "$1" && return 0; \
           echo "$1: try $attempt failed"; \
         done; \
         return 1; \
       } \
    && fetch full \
    && fetch core:tex \
    && if [ "$OFFICE" = 1 ]; then pdfmd --install calibre; fi

# One build of a small document fills Tectonic's cache with the files it fetches on first use, so the first real run needs
# no network; the folders are then opened to every user.
RUN printf '# Warm\n\nText with $x^2$ and a table.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n' > /tmp/warm.md \
    && pdfmd /tmp/warm.md -e tectonic --no-stamp --no-backup \
    && rm -f /tmp/warm.* \
    && chmod -R a+rwX /opt/pdfmd

# `--serve` listens where Docker can hand a port to it: the container's own 127.0.0.1 is out of reach from outside. Who gets that far
# is decided by `-p 127.0.0.1:8765:8765`. There is no EXPOSE on purpose: `docker run -P` would open the port to the whole network.
ENV PDFMD_SERVE_ADDRESS=0.0.0.0 \
    PDFMD_SERVE_PORT=8765

WORKDIR /work
ENTRYPOINT ["pdfmd"]
