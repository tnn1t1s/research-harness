"""check_paper.sh fails closed on the mechanical problems it claims to catch (no TeX needed)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parent.parent / "skills" / "paper-writing" / "scripts" / "check_paper.sh"

CLEAN = r"""\input{numbers.tex}
\begin{document}
Ridge MSE is \NRidgeCvMse{} with $\lambda=\NLambda$. % a comment may say 0.1
\includegraphics[width=0.62\linewidth]{figures/fig.pdf}
\vspace{2.5pt}
As in their equation 7.35. % literal-ok: equation label in the source
\cite{efron2016_casi}
\end{document}
"""


def run_check(tmp_path: Path, tex: str, log: str = "note: Running TeX ...\n") -> subprocess.CompletedProcess:
    (tmp_path / "main.tex").write_text(tex)
    (tmp_path / "build.log").write_text(log)
    return subprocess.run(["bash", str(CHECK), str(tmp_path)], capture_output=True, text=True)


def test_clean_source_passes(tmp_path: Path) -> None:
    res = run_check(tmp_path, CLEAN)
    assert res.returncode == 0, res.stdout


@pytest.mark.parametrize(
    ("tex", "log", "expected"),
    [
        (CLEAN.replace(r"\NRidgeCvMse{}", "2981.71"), None, "decimal literal"),
        (CLEAN.replace(r"\cite{efron2016_casi}", r"\cite{PLACEHOLDER_smith2024}"), None, "placeholder"),
        (CLEAN.replace("Ridge MSE", "Ridge MSE \u2014 note"), None, "non-ASCII"),
        (CLEAN, "warning: main.tex:3: Overfull \\hbox (4.2pt too wide) in paragraph\n", "overfull"),
        (CLEAN, "warning: Citation `nobody2020' on page 1 undefined\n", "undefined"),
    ],
)
def test_each_problem_fails(tmp_path: Path, tex: str, log: str | None, expected: str) -> None:
    res = run_check(tmp_path, tex, log or "note: Running TeX ...\n")
    assert res.returncode == 1
    assert expected in res.stdout
