#!/usr/bin/env bash
# miktex.sh FOLDER: the LaTeX packages that pdfmd and its tests load, installed before the tests (the windows-latex job of test.yml).
#
# MiKTeX fetches a missing package during a build, from a server that it draws by lot, and says only "File `geometry.sty' not found" when that
# server fails or another build is fetching at the same moment. Here one server that answers now is chosen, and whether each file really is there is
# looked up. Nothing here ends the job: what is still missing is named, and MiKTeX may yet fetch it during a build.
#
# FOLDER holds MiKTeX's programs. MIKTEX_MIRRORS: other servers, with spaces between them.
set -uo pipefail
bin=$1
read -r -a mirrors <<< "${MIKTEX_MIRRORS:-https://mirrors.rit.edu/CTAN https://mirror.math.princeton.edu/pub/CTAN https://ctan.math.illinois.edu https://ftp.rrze.uni-erlangen.de/ctan}"
# PACKAGE, or PACKAGE=FILE where the file is not PACKAGE.sty
packages=(adjustbox babel=babel.sty beamer=beamer.cls biblatex bookmark booktabs cancel caption chemgreek cleveref colortbl csquotes etoolbox fancyvrb
  float fontspec footmisc footnotehyper fvextra geometry hyperref iftex listings lm=lmodern.sty lua-ul lualatex-math luacolor luaotfload mdframed mhchem
  microtype multirow natbib parskip pgf=tikz.sty preview selnolig setspace siunitx soul svg tabularray tcolorbox titlesec ucharclasses ulem unicode-math
  upquote xcolor xkeyval xurl)

missing() {     # the packages whose file is not there, one per line
  local item file
  for item in "${packages[@]}"; do
    file=${item#*=}
    [ "$file" = "$item" ] && file=$item.sty
    "$bin/kpsewhich" "$file" > /dev/null 2>&1 || echo "${item%%=*}"
  done
}

"$bin/initexmf" --admin --set-config-value='[MPM]AutoInstall=1' || echo "WARN MiKTeX could not be told to fetch packages by itself"
left=$(missing)
for mirror in "${mirrors[@]}"; do
  [ -z "$left" ] && break
  server=$mirror/systems/win32/miktex/tm/packages/
  if ! curl -fsSL -m 60 -o /dev/null "${server}miktex-zzdb1-2.9.tar.lzma"; then
    echo "WARN $mirror does not answer"
    continue
  fi
  echo "MiKTeX's packages come from $mirror"
  "$bin/mpm" --admin --set-repository="$server" || echo "WARN the server was not set for everybody"
  "$bin/mpm" --set-repository="$server" || echo "WARN the server was not set for this user"
  "$bin/mpm" --admin --update-db || echo "WARN the list of packages was not fetched"
  for name in $left; do
    "$bin/mpm" --admin --install="$name" 2>&1 | grep -v "deprecated" || true
  done
  "$bin/initexmf" --admin --update-fndb || echo "WARN the list of files was not made anew"
  left=$(missing)
done
if [ -n "$left" ]; then echo "WARN not installed: $(echo "$left" | tr '\n' ' ')"; else echo "OK every package is there (${#packages[@]})"; fi
exit 0
