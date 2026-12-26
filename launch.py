"""Desktop entrypoint. Keep launch failures visible when started without a terminal."""

import os
import sys
import traceback
from pathlib import Path

if sys.platform == "win32" and sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
    sys.stdout = sys.stderr
try:
    from desktop import main

    main()
except Exception:
    note = Path.home() / "Peerweft-startup.log"
    note.write_text(traceback.format_exc(), encoding="utf-8")
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, str(note), "Peerweft", 16)
    elif sys.platform == "darwin":
        import subprocess

        subprocess.run(
            [
                "osascript",
                "-e",
                'display dialog "Peerweft: błąd uruchamiania. Szczegóły w ~/Peerweft-startup.log" buttons {"OK"}',
            ]
        )
    raise
