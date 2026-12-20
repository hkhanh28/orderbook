"""CLI tests: golden file compared byte-for-byte, plus usage errors."""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

from orderbook.__main__ import main, run

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def test_basic_example_matches_golden_file_byte_for_byte() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "orderbook", "examples/basic.txt"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode()
    assert proc.stderr == b""
    assert proc.stdout == (EXAMPLES / "basic.expected").read_bytes()


def test_errors_do_not_stop_processing() -> None:
    out = io.StringIO()
    run(["LIMIT 1 BUY", "", "  # only a comment", "LIMIT 1 BUY 100 2", "CANCEL x", "PRINT 3"], out)
    assert out.getvalue() == (
        "ERROR line=1 usage: LIMIT <id> <BUY|SELL> <price> <qty>\n"
        "RESTING id=1 qty=2\n"
        "ERROR line=5 order_id: expected an integer, got 'x'\n"
        "ERROR line=6 usage: PRINT\n"
    )


def test_missing_argument_or_file_exits_2(capsys) -> None:
    assert main([]) == 2
    assert main(["does/not/exist.txt"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage" in captured.err
