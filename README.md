# mvq — Maven Query CLI for AI agents

Read-only, offline, zero-dependency queries over Maven projects. It resolves
parent chains, `${property}` interpolation, `dependencyManagement` and BOM
imports (from the workspace and the local `~/.m2/repository`), and prints
compact text or single-line JSON instead of whole `pom.xml` files or
`mvn dependency:tree` logs.

## Usage

```
mvq info                 # modules: groupId:artifactId:version (pom path)
mvq deps [keyword]       # direct dependencies per module
mvq search <keyword>     # only modules with matching dependencies
mvq props [keyword]      # effective properties (incl. inherited)

-p, --path PATH          pom.xml or project directory (default: .)
--json                   compact single-line JSON
--no-m2                  do not read the local Maven repository
```

The local repository is `$MAVEN_REPO_LOCAL` if set, otherwise `~/.m2/repository`.
Versions that cannot be resolved locally are shown as `managed`.

Exit codes: `0` success (including no matches), `1` bad path / no `pom.xml` /
bad arguments, `2` every `pom.xml` failed to parse. Errors and warnings are
single lines on stderr.

## Run from source

Requires Python 3.10+, no packages.

```
python -m mvq info -p path/to/project
```

## Development

The environment is managed with [mise](https://mise.jdx.dev/): `mise.toml`
pins Python 3.12 and uv; `uv.lock` pins the development tools (Nuitka for
builds, ruff and ty for checks). mvq itself has no dependencies.

```
mise install                 # Python 3.12 and uv
mise run test                # unit tests
mise run lint                # ruff lint and format check, ty type check
mise run fmt                 # format and apply safe lint fixes
mise run bench               # latency, memory and output size
mise run build               # dist/standalone/mvq.dist/mvq  (Nuitka)
mise run build:onefile       # dist/onefile/mvq  (single file)
mise run docs                # documentation site into docs/_site (needs Docker)
```

Without mise, the same commands are `python -m unittest discover -s tests`,
`python scripts/bench.py`, and `uv run --group build python scripts/build.py`.
Add `--name NAME` to the build for another executable name: the program never
depends on its own name, so renaming the binary is enough to coexist with
another tool called `mvq`.

## For agents (AGENTS.md snippet)

```markdown
### Maven Project Queries
When inspecting a local Maven project's structure, properties, or dependency versions, **never read an entire `pom.xml` or run an unfiltered `mvn dependency:tree`**. Use the `mvq` CLI instead:
- All modules and versions: `mvq info --json`
- Whether a package is used, and its version: `mvq search <package keyword>`
- All direct dependencies: `mvq deps --json`
- Effective property values: `mvq props <property keyword>`

Only when `mvq` reports a version as `managed` and the final transitive dependency tree must be confirmed, fall back to:
`mvn dependency:tree -q -Dincludes=<groupId:artifactId>`
```
