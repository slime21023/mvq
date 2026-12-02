"""Generate docs/index.md for the Jekyll site from README.md.

The README stays the single source of the documentation page. Its content is
wrapped in {% raw %} so that any {{ }} or {% %} in it is shown as written
instead of being run as Liquid.

Usage: python scripts/docs_index.py
"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    page = "---\nlayout: default\n---\n{% raw %}\n" + readme.rstrip() + "\n{% endraw %}\n"
    out = os.path.join(ROOT, "docs", "index.md")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    print(f"wrote {os.path.relpath(out, ROOT)}")


if __name__ == "__main__":
    main()
