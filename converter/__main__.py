"""Start the window, or convert straight from a command line:

Convert.exe photo.heic --to jpg
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    # The Windows build has no console, and libraries that print would crash without these.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    parser = argparse.ArgumentParser(prog="Convert", description="Convert files from one format to another.")
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--to", metavar="FORMAT", help="convert right away, without the window")
    parser.add_argument("--folder", type=Path, help="where to save (default: next to each file)")
    parser.add_argument("--quality", choices=("small", "balanced", "best"), default="balanced")
    parser.add_argument("--log", type=Path, help="also write the results to this file")
    args = parser.parse_args()

    if not args.to:
        from .gui import run_gui

        return run_gui(args.files)

    from .core import ConvertError
    from .engine import convert

    lines, failed = [], False
    for file in args.files:
        try:
            lines.append(f"OK {convert(file, args.to.lower().lstrip('.'), args.folder, args.quality)}")
        except ConvertError as error:
            failed = True
            lines.append(f"FAILED {file}: {error}\n{error.details}".rstrip())
        print(lines[-1])
    if args.log:
        args.log.write_text("\n".join(lines) + "\n", "utf-8")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
