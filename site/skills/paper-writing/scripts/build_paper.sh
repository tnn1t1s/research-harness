#!/usr/bin/env bash
# build_paper.sh <paper-dir> [--preview] [--open]
#
# Derives numbers and figures, compiles the PDF with tectonic, and runs the mechanical
# checks. Exits non-zero on any failure. Expects <paper-dir>/main.tex, <paper-dir>/figures.py
# (optional only for a paper that quotes no numbers), and <paper-dir>/SOURCE_DATE_EPOCH.
set -euo pipefail

usage() { echo "usage: $0 <paper-dir> [--preview] [--open]" >&2; exit 2; }
[ $# -ge 1 ] || usage
DIR="$(cd "$1" && pwd)"
shift
HERE="$(cd "$(dirname "$0")" && pwd)"
PREVIEW=0
OPEN_PDF=0
for arg in "$@"; do
  case "$arg" in
    --preview) PREVIEW=1 ;;
    --open) OPEN_PDF=1 ;;
    *) usage ;;
  esac
done

cd "$DIR"
[ -f main.tex ] || { echo "build_paper: $DIR has no main.tex" >&2; exit 2; }

# The build date is a property of the paper, not the wall clock. matplotlib and tectonic both
# stamp a date into the PDFs they write; with the clock, every rebuild changes their bytes.
[ -s SOURCE_DATE_EPOCH ] || { echo "build_paper: $DIR has no SOURCE_DATE_EPOCH; create it with: date +%s > SOURCE_DATE_EPOCH" >&2; exit 2; }
SOURCE_DATE_EPOCH="$(tr -d '[:space:]' < SOURCE_DATE_EPOCH)"
export SOURCE_DATE_EPOCH
command -v tectonic >/dev/null || { echo "build_paper: tectonic not found (macOS: brew install tectonic; Linux: https://tectonic-typesetting.github.io)" >&2; exit 2; }

if [ -f figures.py ]; then
  echo "== figures.py -> numbers.tex, numbers.json, figures/"
  if command -v uv >/dev/null; then
    run_figures() { uv run --no-project --with matplotlib python3 figures.py; }
  else
    run_figures() { python3 figures.py; }
  fi
  run_figures > figures.log 2>&1 || { tail -20 figures.log >&2; exit 1; }
  for f in numbers.json numbers.tex; do
    [ -s "$f" ] || { echo "build_paper: figures.py did not write $f" >&2; exit 1; }
  done
else
  echo "note: no figures.py; the paper must quote no measured numbers"
fi

echo "== tectonic main.tex"
tectonic main.tex > build.log 2>&1 || { tail -40 build.log >&2; exit 1; }

"$HERE/check_paper.sh" "$DIR"

if [ "$PREVIEW" -eq 1 ]; then
  if command -v pdftoppm >/dev/null; then
    mkdir -p preview
    rm -f preview/page-*.png
    pdftoppm -png -r 110 main.pdf preview/page
    echo "== page renders in $DIR/preview/ (delete before committing)"
  else
    echo "note: pdftoppm not installed (brew install poppler); skipping page renders" >&2
  fi
fi

if [ "$OPEN_PDF" -eq 1 ] && command -v open >/dev/null; then
  open main.pdf
fi

echo "== built $DIR/main.pdf; now read every page, which the checks cannot do"
