"""Effective-model resolution.

Covers workspace discovery, the parent chain (relativePath, workspace, local
repository), property interpolation, BOM imports, and dependency versions.
Everything is read-only and offline.
"""

import os
import re

from .pom import Dep, Key, PomError, RawPom, read_pom

# Typing-only imports: type checkers treat TYPE_CHECKING as true, while at runtime
# nothing is imported (PRD §4.3 keeps the runtime to five stdlib modules).
TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable

# A flattened BOM: managed key -> [version, scope], either possibly unknown.
Managed = dict[Key, list[str | None]]

SKIP_DIRS = frozenset((".git", ".idea", ".mvn", "node_modules", "target"))
MAX_DEPTH = 5
_VAR = re.compile(r"\$\{([^}]+)\}")


class ProjectError(Exception):
    """A fatal problem with the requested path."""


def interpolate(text: str | None, lookup: dict[str, str], max_depth: int = MAX_DEPTH) -> str | None:
    """Expand ${name} references in `text` using `lookup`.

    References nest at most `max_depth` levels. A reference that is undefined,
    deeper than that, or part of a cycle is left as written.
    """
    if not text or "${" not in text:
        return text

    def expand(s: str, depth: int, stack: frozenset[str]) -> str:
        if "${" not in s:
            return s

        def repl(m: re.Match[str]) -> str:
            name = m.group(1)
            if depth >= max_depth or name in stack:
                return m.group(0)
            value = lookup.get(name)
            if value is None:
                return m.group(0)
            return expand(value, depth + 1, stack | {name})

        return _VAR.sub(repl, s)

    return expand(text, 0, frozenset())


def _pathkey(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def repo_root() -> str:
    """The local Maven repository: $MAVEN_REPO_LOCAL, else ~/.m2/repository."""
    return os.environ.get("MAVEN_REPO_LOCAL") or os.path.join(
        os.path.expanduser("~"), ".m2", "repository"
    )


def discover(path: str) -> tuple[str, list[str]]:
    """Return (root_dir, pom_paths) for a pom file or a project directory.

    Directories are walked recursively, skipping SKIP_DIRS and symlinked
    directories. Paths come back in tree order of their relative directory,
    so output is deterministic.
    """
    path = os.path.abspath(path)
    if os.path.isfile(path):
        return os.path.dirname(path), [path]
    if not os.path.isdir(path):
        raise ProjectError("Path not found")
    found: list[str] = []
    stack = [path]
    while stack:
        try:
            it = os.scandir(stack.pop())
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in SKIP_DIRS:
                            stack.append(entry.path)
                    elif entry.name == "pom.xml" and entry.is_file():
                        found.append(entry.path)
                except OSError:
                    continue
    found.sort(key=lambda p: os.path.relpath(os.path.dirname(p), path).split(os.sep))
    return path, found


def _declared_ga(raw: RawPom) -> tuple[str | None, str | None]:
    """(groupId, artifactId) as declared, with groupId falling back to the parent's."""
    group = raw.group or (raw.parent.group if raw.parent else None)
    return group, raw.artifact


class Dependency:
    """A resolved direct dependency."""

    __slots__ = ("artifact", "classifier", "group", "optional", "scope", "version")

    def __init__(
        self, group: str, artifact: str, version: str, classifier: str, scope: str, optional: bool
    ) -> None:
        self.group = group
        self.artifact = artifact
        self.version = version
        self.classifier = classifier
        self.scope = scope
        self.optional = optional

    @property
    def coord(self) -> str:
        c = f"{self.group}:{self.artifact}:{self.version}"
        return f"{c}:{self.classifier}" if self.classifier else c

    @property
    def tag(self) -> str:
        return f"{self.scope},optional" if self.optional else self.scope

    def matches(self, needle: str) -> bool:
        """Case-insensitive substring match; `needle` must be lower case.

        Searching "groupId:artifactId" also covers groupId and artifactId alone.
        """
        return needle in f"{self.group}:{self.artifact}".lower()


class Model:
    """The effective model of one POM: its parent chain and interpolation context."""

    def __init__(self, project: "Project", raw: RawPom) -> None:
        self.project = project
        self.raw = raw
        # Set by Project for workspace modules: pom path relative to the root,
        # and the display name (artifactId, or the path when it is ambiguous).
        self.rel = ""
        self.name = ""

        chain = [raw]
        seen = {_pathkey(raw.path)}
        cur = raw
        while True:
            parent = project.find_parent(cur)
            if parent is None:
                break
            key = _pathkey(parent.path)
            if key in seen:
                project.warn(f"Warn: Circular parent reference at {project.display(cur.path)}")
                break
            seen.add(key)
            chain.append(parent)
            cur = parent
        self.chain = chain

        pd = raw.parent
        group = raw.group or (pd.group if pd else None)
        version = raw.version or (pd.version if pd else None)

        props: dict[str, str] = {}
        for p in reversed(chain):
            props.update(p.props)
        self.props = props

        ctx = dict(props)
        basedir = os.path.dirname(raw.path)
        ctx["basedir"] = basedir
        builtins: dict[str, str | None] = {
            "groupId": group,
            "artifactId": raw.artifact,
            "version": version,
            "basedir": basedir,
        }
        if pd:
            builtins["parent.groupId"] = pd.group
            builtins["parent.artifactId"] = pd.artifact
            builtins["parent.version"] = pd.version
        for k, v in builtins.items():
            if v is not None:
                ctx["project." + k] = v
                ctx["pom." + k] = v
        self.ctx = ctx
        self._memo: dict[str, str] = {}
        self._dynamic: dict[int, dict[Key, list[Dep]]] = {}
        self._imports: list[Managed] | None = None

        self.group = self.interp(group)
        self.artifact = self.interp(raw.artifact)
        self.version = self.interp(version)

    def interp(self, text: str | None) -> str | None:
        if not text or "${" not in text:
            return text
        out = self._memo.get(text)
        if out is None:
            out = self._memo[text] = interpolate(text, self.ctx) or ""
        return out

    def _key(self, d: Dep) -> Key:
        return (
            self.interp(d.group) or "",
            self.interp(d.artifact) or "",
            self.interp(d.classifier) or "",
        )

    def _entries(self, pom: RawPom, key: Key) -> list[Dep]:
        """Managed entries of `pom` that match `key` in this model's context."""
        entries = pom.mgmt_index.get(key) or []
        if pom.mgmt_dynamic:
            dyn = self._dynamic.get(id(pom))
            if dyn is None:
                dyn = {}
                for d in pom.mgmt_dynamic:
                    dyn.setdefault(self._key(d), []).append(d)
                self._dynamic[id(pom)] = dyn
            extra = dyn.get(key)
            if extra:
                entries = entries + extra
        return entries

    def imports(self) -> list[Managed]:
        """Flattened managed maps of every imported BOM, nearest POM first."""
        if self._imports is None:
            result: list[Managed] = []
            seen: set[tuple[str | None, str | None]] = set()
            for pom in self.chain:
                for d in pom.imports:
                    g, a, v = self.interp(d.group), self.interp(d.artifact), self.interp(d.version)
                    if (g, a) in seen:
                        continue
                    seen.add((g, a))
                    flat = self.project.bom(g, a, v)
                    if flat:
                        result.append(flat)
            self._imports = result
        return self._imports

    def managed(self, key: Key) -> tuple[str | None, str | None]:
        """(version, scope) managed for `key`; either may be None.

        Explicit <dependencyManagement> entries along the parent chain win over
        imported BOMs, nearest first in both cases.
        """
        version: str | None = None
        scope: str | None = None
        for pom in self.chain:
            for d in self._entries(pom, key):
                if version is None and d.version:
                    version = self.interp(d.version)
                if scope is None and d.scope:
                    scope = self.interp(d.scope)
            if version is not None and scope is not None:
                return version, scope
        for flat in self.imports():
            hit = flat.get(key)
            if hit:
                version = version or hit[0]
                scope = scope or hit[1]
                if version is not None and scope is not None:
                    break
        return version, scope

    def flatten(self) -> Managed:
        """Every managed key of this model mapped to [version, scope] (for BOM use)."""
        flat: Managed = {}

        def merge(key: Key, version: str | None, scope: str | None) -> None:
            cur = flat.get(key)
            if cur is None:
                flat[key] = [version, scope]
            else:
                cur[0] = cur[0] or version
                cur[1] = cur[1] or scope

        for pom in self.chain:
            for d in pom.mgmt:
                merge(self._key(d), self.interp(d.version), self.interp(d.scope))
        for bom in self.imports():
            for key, (version, scope) in bom.items():
                merge(key, version, scope)
        return flat

    def dependencies(self) -> list[Dependency]:
        """Declared direct dependencies with versions and scopes resolved."""
        out: list[Dependency] = []
        for d in self.raw.deps:
            g, a, cls = self._key(d)
            version = self.interp(d.version)
            scope = self.interp(d.scope)
            if not version or not scope:
                mv, ms = self.managed((g, a, cls))
                version = version or mv
                scope = scope or ms
            optional = (self.interp(d.optional) or "").lower() == "true"
            out.append(Dependency(g, a, version or "managed", cls, scope or "compile", optional))
        return out

    def properties(self, needle: str | None = None) -> list[tuple[str, str]]:
        """Effective <properties>, sorted by key, filtered by a lower-case substring."""
        keys = sorted(self.props)
        if needle:
            keys = [k for k in keys if needle in k.lower()]
        return [(k, self.interp(self.props[k]) or "") for k in keys]


class Project:
    """All modules under a path, resolved against the workspace and local repository."""

    def __init__(
        self, path: str, use_m2: bool = True, warn: "Callable[[str], None] | None" = None
    ) -> None:
        self.root, files = discover(path)
        self.repo = repo_root() if use_m2 else None
        self._warn = warn
        self._warned: set[str] = set()
        self._raw: dict[str, RawPom | None] = {}
        self._boms: dict[str, Managed] = {}
        self._bom_busy: set[str] = set()
        self.found = len(files)

        raws: list[RawPom] = []
        for f in files:
            raw = self.load(f)
            if raw is not None:
                raws.append(raw)
        self._workspace: dict[tuple[str | None, str | None], RawPom] = {}
        for raw in raws:
            self._workspace.setdefault(_declared_ga(raw), raw)

        models: list[Model] = []
        for raw in raws:
            m = Model(self, raw)
            m.rel = self.display(raw.path)
            models.append(m)
        counts: dict[str | None, int] = {}
        for m in models:
            counts[m.artifact] = counts.get(m.artifact, 0) + 1
        for m in models:
            if m.artifact and counts[m.artifact] == 1:
                m.name = m.artifact
            else:
                m.name = m.rel.rpartition("/")[0] or "."
        self.models = models

    def warn(self, msg: str) -> None:
        if msg not in self._warned:
            self._warned.add(msg)
            if self._warn:
                self._warn(msg)

    def display(self, path: str) -> str:
        """`path` relative to the project root with / separators, else absolute."""
        try:
            rel = os.path.relpath(path, self.root)
        except ValueError:
            return path
        if rel == ".." or rel.startswith(".." + os.sep):
            return path
        return rel.replace(os.sep, "/")

    def load(self, path: str) -> RawPom | None:
        """Parse and cache a POM; None if it is missing or broken (broken ones warn once)."""
        key = _pathkey(path)
        if key in self._raw:
            return self._raw[key]
        raw: RawPom | None = None
        if os.path.isfile(path):
            try:
                raw = read_pom(path)
            except PomError:
                self.warn(f"Warn: Invalid XML skipped: {self.display(path)}")
        self._raw[key] = raw
        return raw

    def locate(self, group: str | None, artifact: str | None, version: str | None) -> RawPom | None:
        """A POM by coordinates: workspace first, then the local repository."""
        raw = self._workspace.get((group, artifact))
        if raw is not None:
            return raw
        if not self.repo or not group or not artifact or not version:
            return None
        if "${" in group or "${" in artifact or "${" in version:
            return None
        return self.load(
            os.path.join(
                self.repo, *group.split("."), artifact, version, f"{artifact}-{version}.pom"
            )
        )

    def find_parent(self, raw: RawPom) -> RawPom | None:
        p = raw.parent
        if p is None:
            return None
        if p.relpath != "":
            rel = p.relpath if p.relpath is not None else "../pom.xml"
            cand = os.path.normpath(os.path.join(os.path.dirname(raw.path), rel))
            if os.path.isdir(cand):
                cand = os.path.join(cand, "pom.xml")
            found = self.load(cand)
            if (
                found is not None
                and found is not raw
                and _declared_ga(found) == (p.group, p.artifact)
            ):
                return found
        found = self.locate(p.group, p.artifact, p.version)
        return None if found is raw else found

    def bom(self, group: str | None, artifact: str | None, version: str | None) -> Managed | None:
        """Flattened managed map of an imported BOM, evaluated in the BOM's own context."""
        raw = self.locate(group, artifact, version)
        if raw is None:
            return None
        key = _pathkey(raw.path)
        if key in self._boms:
            return self._boms[key]
        if key in self._bom_busy:
            self.warn(f"Warn: Circular BOM import at {self.display(raw.path)}")
            return None
        self._bom_busy.add(key)
        try:
            flat = Model(self, raw).flatten()
        finally:
            self._bom_busy.discard(key)
        self._boms[key] = flat
        return flat
