"""Build the documentation site locally with GitHub's own Jekyll image.

Uses the same container as actions/jekyll-build-pages in CI, so the local
result matches what GitHub Pages serves. Output goes to docs/_site/ and uses
the /mvq base URL; run scripts/docs_index.py first (or `mise run docs`).

Usage: python scripts/docs_build.py
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMAGE = "ghcr.io/actions/jekyll-build-pages:v1.0.13"


def main():
    if not os.path.isfile(os.path.join(ROOT, "docs", "index.md")):
        sys.exit("docs/index.md is missing: run python scripts/docs_index.py first")
    env = {
        "GITHUB_WORKSPACE": "/github/workspace",
        "INPUT_SOURCE": "./docs",
        "INPUT_DESTINATION": "./docs/_site",
        "INPUT_FUTURE": "false",
        "INPUT_BUILD_REVISION": "local",
        "INPUT_VERBOSE": "false",
        "INPUT_TOKEN": "",
        "GITHUB_REPOSITORY": "slime21023/mvq",
        "PAGES_REPO_NWO": "slime21023/mvq",
        "JEKYLL_ENV": "production",
    }
    cmd = ["docker", "run", "--rm", "-v", f"{ROOT}:/github/workspace", "-w", "/github/workspace"]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    cmd.append(IMAGE)
    try:
        code = subprocess.call(cmd)
    except FileNotFoundError:
        sys.exit("docker not found: install Docker to build the site locally")
    if code:
        sys.exit(code)
    print(f"built: {os.path.join('docs', '_site')}")


if __name__ == "__main__":
    main()
