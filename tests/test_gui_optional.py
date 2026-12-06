from __future__ import annotations

import os
import subprocess
import sys


def test_cli_import_does_not_load_optional_qt() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import datumtrace.cli; "
                "assert not any(name.startswith('PySide6') for name in sys.modules)"
            ),
        ],
        check=False,
        capture_output=True,
        env={**os.environ, "PYTHONPATH": ""},
        text=True,
    )

    assert result.returncode == 0, result.stderr
