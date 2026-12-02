# mq — Maven Query CLI for AI agents

Read-only, offline, zero-dependency queries over Maven projects. It resolves
parent chains, `${property}` interpolation, `dependencyManagement` and BOM
imports (from the workspace and the local `~/.m2/repository`), and prints
compact text or single-line JSON instead of whole `pom.xml` files or
`mvn dependency:tree` logs.

## Usage

```
mq info                 # modules: groupId:artifactId:version (pom path)
mq deps [keyword]       # direct dependencies per module
mq search <keyword>     # only modules with matching dependencies
mq props [keyword]      # effective properties (incl. inherited)

-p, --path PATH         pom.xml or project directory (default: .)
--json                  compact single-line JSON
--no-m2                 do not read the local Maven repository
```

The local repository is `$MAVEN_REPO_LOCAL` if set, otherwise `~/.m2/repository`.
Versions that cannot be resolved locally are shown as `managed`.

Exit codes: `0` success (including no matches), `1` bad path / no `pom.xml` /
bad arguments, `2` every `pom.xml` failed to parse. Errors and warnings are
single lines on stderr.

## Run from source

Requires Python 3.10+, no packages.

```
python -m mq info -p path/to/project
python -m unittest discover -s tests
python scripts/bench.py
```

## Build a native executable

```
pip install nuitka
python scripts/build.py                # dist/…/mq  (standalone directory)
python scripts/build.py --onefile      # single file
python scripts/build.py --name mvnq    # avoid clashing with another `mq` on PATH
```

The program never depends on its own executable name, so renaming the binary
(or adding an alias) is enough to coexist with other tools called `mq`.

## For agents (AGENTS.md snippet)

```markdown
### Maven Project Queries
When inspecting a local Maven project's structure, properties, or dependency versions, **never read an entire `pom.xml` or run an unfiltered `mvn dependency:tree`**. Use the `mq` CLI instead:
- All modules and versions: `mq info --json`
- Whether a package is used, and its version: `mq search <package keyword>`
- All direct dependencies: `mq deps --json`
- Effective property values: `mq props <property keyword>`

Only when `mq` reports a version as `managed` and the final transitive dependency tree must be confirmed, fall back to:
`mvn dependency:tree -q -Dincludes=<groupId:artifactId>`
```
