#!/usr/bin/env sh
# Deterministic one-command report builder: runs generate_figures.py, compiles pure-ASCII
# LaTeX via tectonic, fails on undefined references or Overfull \hbox, and optionally
# renders PNG page previews via pdftoppm.
set -eu

if [ $# -lt 1 ]; then
  echo "usage: $0 <paper-dir> [--skip-figs] [--preview] [--open]" >&2
  exit 2
fi

PAPER_DIR="$1"
shift
SKIP_FIGS=0
PREVIEW=0
OPEN_PDF=0

for arg in "$@"; do
  case "$arg" in
    --skip-figs) SKIP_FIGS=1 ;;
    --preview) PREVIEW=1 ;;
    --open) OPEN_PDF=1 ;;
    *) echo "unknown flag: $arg" >&2; exit 2 ;;
  esac
done

cd "$PAPER_DIR"

if [ "$SKIP_FIGS" -eq 0 ] && [ -f generate_figures.py ]; then
  python3 generate_figures.py .
fi

TEX_FILE="$(ls *.tex 2>/dev/null | grep -v '^numbers\.tex$' | grep -v '^tab_' | head -n 1 || true)"
if [ -z "$TEX_FILE" ]; then
  echo "FAIL: no main .tex file found in $PAPER_DIR" >&2
  exit 1
fi

if ! command -v tectonic >/dev/null 2>&1; then
  echo "FAIL: tectonic is not installed (brew install tectonic)" >&2
  exit 1
fi

LOG_FILE="$(mktemp)"
trap 'rm -f "$LOG_FILE"' EXIT

tectonic -X compile "$TEX_FILE" >"$LOG_FILE" 2>&1 || {
  cat "$LOG_FILE" >&2
  exit 1
}

if grep -E "Overfull \\\\hbox|LaTeX Warning: Citation .* undefined|LaTeX Warning: Reference .* undefined" "$LOG_FILE" >/dev/null 2>&1; then
  echo "FAIL: layout or reference warnings detected:" >&2
  grep -E "Overfull \\\\hbox|LaTeX Warning:" "$LOG_FILE" >&2
  exit 1
fi

PDF_FILE="${TEX_FILE%.tex}.pdf"

if [ "$PREVIEW" -eq 1 ]; then
  if command -v pdftoppm >/dev/null 2>&1; then
    mkdir -p preview
    rm -f preview/page-*.png
    pdftoppm -png -r 150 "$PDF_FILE" preview/page
    echo "rendered page previews under $PAPER_DIR/preview/"
  else
    echo "note: pdftoppm not installed; skipping PNG preview" >&2
  fi
fi

if [ "$OPEN_PDF" -eq 1 ] && command -v open >/dev/null 2>&1; then
  open "$PDF_FILE"
fi

echo "ok: built $PAPER_DIR/$PDF_FILE"
