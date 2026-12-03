# Product Requirements Document (PRD): `mvq` — A Lightweight Maven Query CLI Built for AI Agents

| Attribute | Value |
| --- | --- |
| **Product name** | `mvq` (Maven Query CLI) |
| **Version** | v1.0.0 (revised) |
| **Target audience** | AI coding agents (Claude Code, Cursor, Codex, custom LLM agents) and developer automation scripts |
| **Tech stack** | Python 3.10+ (standard library only, zero external dependencies) + Nuitka (`--standalone` directory distribution by default, optional `--onefile` single binary) |
| **Core objective** | Replace slow native `mvn` invocations and token-heavy full reads of `pom.xml` |

---

## 1. Problem Statement

### 1.1 Current Pain Points

1. **Severe token waste**: To check a project version or a dependency, AI agents often read an entire `pom.xml` (full of XML boilerplate and comments) or run an unfiltered `mvn dependency:tree` (padded with `[INFO]` build logs). This bloats the context window, raises cost, and dilutes the model's attention.
2. **High query latency**: Every `mvn help:evaluate` or `mvn dependency:tree` run starts a JVM and loads plugins, taking 3–10 seconds per query. This drags down the feedback loop of multi-turn agent tool calling.
3. **Limits of purely static tooling**: Generic XML query tools and regular expressions cannot handle multi-module parent POM inheritance, `${property}` interpolation, or the BOM-import version management that modern frameworks (e.g., Quarkus, Spring Boot) rely on heavily.

### 1.2 Value Proposition

A zero-dependency, read-only, low-latency Maven project query CLI that lets AI agents resolve single- and multi-module Maven structures in tens of milliseconds — including parents and BOMs found in the local `~/.m2/repository` cache — and compresses the output into dense plain text or single-line compact JSON, cutting token consumption by 80%–95%.

---

## 2. Goals & Non-Goals

### 2.1 Goals (In Scope)

* **Low-latency queries**: No JVM startup. For small-to-medium projects (up to 20 modules), total run time under 80 ms in a `--standalone` build.
* **High token efficiency**: A terse plain-text default and a `--json` mode (single-line JSON with no whitespace), eliminating XML boilerplate and log noise.
* **Complete local version resolution**: Multi-module `relativePath` inheritance, recursive `properties` interpolation, `dependencyManagement`, and BOM imports, with read-only lookups in the local `~/.m2/repository` cache to minimize versions left as `managed`.
* **Zero-dependency cross-platform distribution**: Python standard library only, packaged with Nuitka for Linux, macOS, and Windows; no Python installation required on the target machine.

### 2.2 Non-Goals (Out of Scope)

* No building, compiling, testing, or writing to `pom.xml` (strictly read-only).
* No network requests to Maven Central or private repositories (fully offline).
* No emulation of the full Maven build lifecycle, dynamic `<profiles>` activation, or transitive dependency mediation.

---

## 3. Functional Requirements

### 3.1 CLI Interface

Basic syntax: `mvq <command> [query] [options]`

#### Subcommands

| Command | Arguments | Description | Default plain-text example | `--json` compact example |
| --- | --- | --- | --- | --- |
| `info` | none | List every module's coordinates (`groupId:artifactId:version`) and relative path | `com.app:core:1.0.0 (core/pom.xml)` | `[{"mod":"com.app:core:1.0.0","file":"core/pom.xml"}]` |
| `deps` | `[keyword]` | List the direct dependencies each module declares, optionally filtered by keyword | `[core]`, newline, `  org.slf4j:slf4j-api:2.0.9 (compile)` | `[{"mod":"core","deps":["org.slf4j:slf4j-api:2.0.9:compile"]}]` |
| `search` | `<keyword>` | Search for a package across all modules; only modules with matches are printed | `[user-svc]`, newline, `  com.auth0:java-jwt:4.4.0 (compile)` | `[{"mod":"user-svc","deps":["com.auth0:java-jwt:4.4.0:compile"]}]` |
| `props` | `[keyword]` | Show each module's effective `<properties>` key/value pairs (including those inherited from parents) | `[core] java.version=21, quarkus.version=3.15.1` | `[{"mod":"core","props":{"java.version":"21"}}]` |

#### Query Matching & Module Identification

* **Keyword matching**: The `[keyword]` for `deps` and `search` is a **case-insensitive substring match** against `groupId`, `artifactId`, and the combined `groupId:artifactId` string.
* **Module name disambiguation**: Modules are displayed by `artifactId` by default. If the same `artifactId` appears more than once in a project, the module's path relative to the root (e.g., `services/api`) is used as its identifier instead, to avoid ambiguous output.
* **Declared dependencies only**: `deps` and `search` list the dependencies a module declares itself. Dependencies inherited from a parent POM's `<dependencies>` are listed once, under the parent module, rather than repeated under every child.
* **Empty results**: `deps`, `search`, and `props` omit modules with no (matching) entries; when nothing matches, plain text prints nothing and `--json` prints `[]`.

#### Global Options

* `-p, --path <path>`: Target `pom.xml` file or project root directory (defaults to the current working directory `.`).
* `--json`: Emit single-line compact JSON with no indentation or extra whitespace (`separators=(",", ":")`), for LLM structured tool output.
* `--no-m2`: Disable lookups in the local `~/.m2/repository` cache; only parse files inside the workspace.
* `-h, --help`: Print minimal usage, strictly capped at 15 lines, so agents don't waste tokens reading help text.

---

### 3.2 Parsing Engine & Edge Cases

#### 1. Directory Traversal & Filtering

* If `--path` is a directory, recursively find every `pom.xml`, skipping non-source directories such as `target/`, `.git/`, `.idea/`, `node_modules/`, and `.mvn/`.
* Modules are emitted in stable lexicographic order of their relative paths, so repeated runs produce deterministic output.

#### 2. Namespace-Agnostic XML Parsing

* Strip XML namespace prefixes from element tags during parsing (e.g., `xmlns="http://maven.apache.org/POM/4.0.0"`), so POMs of any model version are read reliably.

#### 3. Inheritance Chain & Safeguards

* **Parent lookup order**: For each `<parent>`, try in order:
  1. The file at `<relativePath>` (defaulting to `../pom.xml` when not declared; a directory means its `pom.xml`), accepted only if its `groupId:artifactId` matches the declared parent.
  2. A workspace module with the same `groupId:artifactId`.
  3. The local `~/.m2/repository` cache (see §3.2.4).
* **Empty tag handling**: An empty `<relativePath/>` or `<relativePath></relativePath>` means "do not look in parent directories": step 1 is skipped and lookup starts at the workspace modules, then the local repository cache.
* **Cycle protection**: Track the set of absolute file paths already resolved. On detecting a cycle, stop walking upward immediately, print a single-line warning to `stderr`, and keep the data gathered so far.
* **Coordinate inheritance**: If a child module omits `<groupId>` or `<version>`, inherit it from the parent POM.

#### 4. Read-Only Local `~/.m2/repository` Cache & BOM Resolution

* When a parent POM or an imported BOM (`<type>pom</type>` with `<scope>import</scope>` in `<dependencyManagement>`) is not a workspace module, look it up at `<repo>/<groupId-path>/<artifactId>/<version>/<artifactId>-<version>.pom`, where `<repo>` is the `MAVEN_REPO_LOCAL` environment variable if set, otherwise `~/.m2/repository`.
* A BOM is resolved in its own context: its parent chain, its own properties, and any BOMs it imports in turn, not the importing project's properties. Repeated or circular imports are resolved once and never loop.
* After reading a BOM, flatten its `<dependencyManagement>` version table and merge BOMs in declaration order (first declared wins, matching Maven semantics). Entries declared explicitly in `<dependencyManagement>` always take precedence over entries imported from a BOM.
* If the local cache has no matching file, or `--no-m2` is set, do not fail; versions that cannot be resolved remain marked as `managed`.

#### 5. Property Interpolation Edge Cases

* **Built-in variables**: `${project.groupId}`, `${project.artifactId}`, `${project.version}`, `${project.parent.groupId}`, `${project.parent.version}`, plus the legacy `${pom.*}` forms for backward compatibility.
* **CI-friendly versions**: Expand `${revision}`, `${sha1}`, and `${changelist}` when defined in `<properties>`.
* **Recursion depth & cycle protection**: Custom `<properties>` may nest references up to 5 levels deep. Expansion stops beyond 5 levels or when a property cycle is detected.
* **Undefined variables**: If a variable has no definition (e.g., one passed externally via `-D`), **keep the original placeholder** (e.g., `${unknown.prop}`) — do not blank it and do not treat it as an error.

#### 6. Dependency Version Resolution & Field Detail

* **Version resolution precedence** (mirrors Maven's effective model, where inheritance is applied before BOM imports):
  1. The `<version>` declared explicitly on the dependency.
  2. Explicit `<dependencyManagement>` entries, from the current module up through its parent chain (nearest first).
  3. Imported BOMs, from the current module up through its parent chain (nearest first; within one POM, first declared wins).
  4. If nothing matches, mark the version as `managed`.
* **Scope and modifier fields**:
  * When `<scope>` is not declared, use the scope from the matching managed entry (same precedence as versions), as Maven does; if none declares one, default to `compile`.
  * Managed entries are matched on `groupId:artifactId` plus `classifier` when present.
  * When `<classifier>` is declared, append it to the coordinates (format: `groupId:artifactId:version:classifier`).
  * When `<optional>true</optional>` is set, add an explicit `optional` marker in both the plain-text parentheses and the JSON string (e.g., `compile,optional`), so agents don't mistake it for a required runtime dependency.

---

## 4. Non-Functional Requirements

### 4.1 Performance & Footprint

Separate targets reflect the runtime characteristics of Nuitka's two packaging modes:

| Metric | `--standalone` (recommended default) | `--onefile` (optional) |
| --- | --- | --- |
| **Single-file scan (incl. cold start)** | Linux < 40 ms; macOS and Windows < 70 ms | 150–350 ms (incl. self-extraction overhead) |
| **Medium project (15–20 modules), total** | < 80 ms | 200–400 ms |
| **Peak RSS** | < 40 MB | < 45 MB |
| **Distribution size** | Unpacked directory < 25 MB | Single file < 18 MB |

The single-file target differs by platform because cold start of the packaged Python runtime dominates that measurement, and it is slower on macOS and Windows. Measured on v1.0.0 (`scripts/bench.py`, median of 15 runs):

| Platform | Single file | 20 modules | Peak RSS |
| --- | --- | --- | --- |
| Linux x64 / arm64 (GitHub Actions) | 29.7 / 29.9 ms | 32.6 / 32.6 ms | 18.9 / 17.3 MB |
| macOS arm64 / x64 (GitHub Actions) | 64.1 / 58.7 ms | 57.9 / 63.9 ms | 20.5 / 13.8 MB |
| Windows x64 (GitHub Actions / local) | 47.4 / 34.0 ms | 55.8 / 38.3 ms | 16.9 / 21.1 MB |

Sizes on Windows x64: standalone directory 13 MB; onefile 4.3 MB at 134–145 ms per run. Shared CI runners are noisy, so CI reports these numbers without failing the build on them.

**Acceptance threshold**: the latency targets above are design goals. Any `--standalone` latency under **200 ms** is acceptable and needs no follow-up; on CI, macOS x64 has measured up to 99 ms.

> If a future release makes "single file under 10 MB with cold start under 15 ms" a hard requirement, the core engine can be ported to a natively compiled language (e.g., Go or Zig) while keeping exactly the same CLI contract.

### 4.2 Token Efficiency Benchmarks

Baseline: a standard 200-line `pom.xml` (about 1,800 tokens).

* `mvq info` output must be under 30 tokens (> 98% savings).
* `mvq search <keyword>` output must be under 40 tokens (> 97% savings).
* `mvq deps --json` output must be under 350 tokens (> 80% savings).

### 4.3 Build, Cross-Platform & Name-Collision Strategy

* **Zero external dependencies**: At runtime only these Python standard library modules are used: `sys`, `os`, `re`, `json`, `xml.etree.ElementTree`. Argument parsing is hand-written rather than `argparse`, to keep `--help` within 15 lines and invalid arguments on exit code `1` with a single-line error; paths use `os.path` rather than `pathlib`. Tests use the standard library's `unittest`; Nuitka is the only build-time dependency, pinned in `uv.lock` (dependency group `build`). The development environment (Python 3.12, uv) and its commands are defined in `mise.toml`; CI installs the same versions through `jdx/mise-action` and also runs the tests on Python 3.10, the minimum supported version. ruff (lint, format, and required annotations in `mvq/`) and ty (types) check the code in CI; type-only imports sit behind a `TYPE_CHECKING` guard so annotations add no runtime imports.
* **Slim Nuitka builds**: Explicitly exclude unneeded standard library modules at compile time (`tkinter`, `unittest`, `pydoc`, `test`, `email`, `http`), plus modules reachable only through lazy, function-level imports inside the standard library (e.g., `os.popen` → `subprocess` → … → `urllib` → `ssl`). Without these exclusions, the build ships OpenSSL, sockets, and compression libraries that never run (23 MB vs 13 MB on Windows). The full list lives in `scripts/build.py`.
* **Supported platforms**: Linux (x86_64 / arm64), macOS (Apple Silicon / Intel), and Windows (x64).
* **Command name**: The tool was renamed from `mq` to `mvq` because `mq` collides on `PATH` with existing tools (e.g., the Markdown AST query tool `mq`). Release and install scripts must still support an alias or a renamed binary (`scripts/build.py --name`); core logic must not depend on the executable's name.

### 4.4 Error Handling & Exit Codes

Multi-line Python tracebacks are forbidden. All errors and warnings are written to `stderr` as single lines:

| Exit code | Trigger | `stderr` example |
| --- | --- | --- |
| `0` | Query succeeded (including an empty search result, or some modules broken while others parsed fine) | (when a broken file is skipped) `Warn: Invalid XML skipped: broken/pom.xml` |
| `1` | Path does not exist, no `pom.xml` found, or invalid CLI arguments | `Error: No pom.xml found in .` |
| `2` | Every `pom.xml` found failed to parse, leaving no valid data | `Error: All pom.xml files failed to parse` |

When the reader closes `stdout` early (e.g., `mvq deps | head -1`), the rest of the output is dropped silently and the exit code stays `0`. Windows reports this as `EINVAL` rather than `EPIPE`, and buffered output would otherwise fail only at interpreter exit (an "Exception ignored" message and exit code `120`), so output is flushed explicitly and `stdout` is then pointed at the null device.

---

## 5. Agent Integration Guideline

Can be dropped directly into a project's `AGENTS.md` or a system prompt:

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

---

## 6. Milestones & Roadmap

* **Phase 1 (v1.0.0 / MVP), done**: The four subcommands `info`, `deps`, `search`, and `props`; multi-module inheritance chains; read-only local `~/.m2/repository` cache and BOM import resolution; edge-case tests; and the Nuitka build pipeline for all three platforms.
* **Phase 2 (v1.1.0)**: A `plugins` subcommand for querying `<build><plugins>` and `<pluginManagement>`; support for `-Dkey=value` property overrides from the project's `.mvn/maven.config`.
* **Phase 3 (v1.2.0)**: An `--mcp` mode for native Model Context Protocol tool integration; based on measured performance, decide whether to rewrite the parsing core in a natively compiled language.
