#!/usr/bin/env bash
# check_paper.sh <paper-dir>
#
# Mechanical checks on one build, reading build.log (written by build_paper.sh) and the .tex
# sources. Proves: no overfull hbox; no undefined reference or citation; no decimal literal in
# main.tex outside comments and lengths; no citation placeholder left; pure-ASCII .tex files.
set -euo pipefail
DIR="${1:?usage: check_paper.sh <paper-dir>}"
cd "$DIR"
[ -f build.log ] || { echo "check_paper: no build.log; run build_paper.sh" >&2; exit 2; }
fail=0

if grep -q 'Overfull \\hbox' build.log; then
  echo "FAIL overfull horizontal box(es):"
  grep 'Overfull \\hbox' build.log | sort -u | sed 's/^/  /'
  fail=1
else
  echo "ok   no overfull horizontal box"
fi

if grep -qiE 'undefined (reference|citation)|(citation|reference) .* undefined|There were undefined' build.log; then
  echo "FAIL undefined reference or citation:"
  grep -iE 'undefined' build.log | sort -u | sed 's/^/  /'
  fail=1
else
  echo "ok   no undefined reference or citation"
fi

# A decimal literal in main.tex is a number typed by hand. Excluded: comments, lengths (pt, in,
# em, cm, mm, bp, ex), fractions of \linewidth / \textwidth / \columnwidth, width= options, and
# \input lines. A line that must keep a literal, such as a verbatim quotation of someone else's
# figure, ends with "% literal-ok: <reason>" so the exception is visible in review.
lits=$(grep -n -v 'literal-ok:' main.tex \
  | sed 's/\([^\\]\)%.*$/\1/' \
  | grep '[0-9]\.[0-9]' \
  | grep -v '[0-9]\.[0-9]*\(pt\|in\|em\|cm\|mm\|bp\|ex\)\b' \
  | grep -v '[0-9]\.[0-9]*\\\(linewidth\|textwidth\|columnwidth\)' \
  | grep -v 'width=\|\\input\|\\include' || true)
if [ -n "$lits" ]; then
  echo "FAIL decimal literal(s) in main.tex; quote a macro from numbers.tex instead:"
  echo "$lits" | cut -c1-160 | sed 's/^/  /'
  fail=1
else
  echo "ok   no decimal literal in main.tex outside comments"
fi

ph=$(grep -n -i 'PLACEHOLDER\|CITATION NEEDED' ./*.tex 2>/dev/null | grep -v '^[^:]*:[0-9]*:[[:space:]]*%' || true)
if [ -n "$ph" ]; then
  echo "FAIL unresolved citation placeholder(s); verify the source with research papers add:"
  echo "$ph" | cut -c1-160 | sed 's/^/  /'
  fail=1
else
  echo "ok   no citation placeholder"
fi

nonascii=$(LC_ALL=C grep -n '[^[:print:][:space:]]' ./*.tex 2>/dev/null || true)
if [ -n "$nonascii" ]; then
  echo "FAIL non-ASCII characters in .tex (use --- -- \`\`...'' \\\"{u} etc.):"
  echo "$nonascii" | cut -c1-160 | sed 's/^/  /'
  fail=1
else
  echo "ok   .tex sources are pure ASCII"
fi

[ "$fail" = 0 ] || exit 1
