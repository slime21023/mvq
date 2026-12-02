"""Build mvq with Nuitka.

Usage:
  python scripts/build.py                 # --standalone directory build (default)
  python scripts/build.py --onefile       # single-file build
  python scripts/build.py --name NAME     # another executable name (avoid PATH clashes)

Output goes to dist/standalone/mvq.dist/ or dist/onefile/ (separate folders, since a
onefile build removes its intermediate mvq.dist). Requires Nuitka (`mise run build`, or
`uv run --group build python scripts/build.py`) and a C compiler
(Nuitka downloads one on Windows when --assume-yes-for-downloads is set).
"""

import glob
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# PRD §4.3 exclusions, plus modules reachable only through lazy, function-level
# imports in the stdlib (os.popen -> subprocess -> threading -> traceback ->
# argparse -> shutil -> zipfile -> pathlib -> urllib -> ssl ...). mvq never
# executes those code paths; following them would ship OpenSSL, sockets and
# compression libraries for nothing.
EXCLUDE = ",".join(
    (
        "tkinter",
        "unittest",
        "pydoc",
        "test",
        "email",
        "http",
        "subprocess",
        "threading",
        "traceback",
        "tokenize",
        "argparse",
        "shutil",
        "zipfile",
        "pathlib",
        "urllib",
        "ssl",
        "socket",
        "select",
        "hashlib",
        "lzma",
        "bz2",
        "zlib",
        "decimal",
        "unicodedata",
        "tempfile",
        "random",
        "statistics",
        "multiprocessing",
        "asyncio",
        "concurrent",
        "logging",
        "platform",
    )
)


def main():
    args = sys.argv[1:]
    onefile = "--onefile" in args
    name = args[args.index("--name") + 1] if "--name" in args else "mvq"
    dist = os.path.join(ROOT, "dist", "onefile" if onefile else "standalone")
    cmd = [
        sys.executable,
        "-m",
        "nuitka",
        "--onefile" if onefile else "--standalone",
        "--python-flag=-m",
        "--python-flag=no_site",
        f"--nofollow-import-to={EXCLUDE}",
        f"--output-dir={dist}",
        f"--output-filename={name}",
        "--assume-yes-for-downloads",
        "--remove-output",
        os.path.join(ROOT, "mvq"),
    ]
    print(" ".join(cmd), flush=True)
    code = subprocess.call(cmd, cwd=ROOT)
    if code:
        sys.exit(code)
    exe = name + (".exe" if os.name == "nt" else "")
    pattern = os.path.join(dist, exe) if onefile else os.path.join(dist, "*.dist", exe)
    hits = [p for p in glob.glob(pattern) if os.path.isfile(p)]
    if not hits:
        sys.exit(f"build finished but {pattern} was not found")
    print(f"built: {hits[0]}")


if __name__ == "__main__":
    main()
