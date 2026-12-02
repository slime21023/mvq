"""Read a pom.xml into plain Python objects, ignoring XML namespaces.

No interpolation happens here: every value is kept exactly as written so the
resolver can evaluate it later in the right context.
"""

import xml.etree.ElementTree as ET

# A managed-dependency lookup key: (groupId, artifactId, classifier).
Key = tuple[str, str, str]


class PomError(Exception):
    """The file is missing, is not well-formed XML, or is not a POM."""


def _strip_namespaces(root: ET.Element) -> None:
    for el in root.iter():
        tag = el.tag
        if type(tag) is str and tag[:1] == "{":
            el.tag = tag.rpartition("}")[2]


def _text(el: ET.Element, name: str) -> str | None:
    """Stripped text of child `name`, or None when it is absent or empty."""
    child = el.find(name)
    if child is None:
        return None
    return (child.text or "").strip() or None


class Dep:
    """A <dependency> as written."""

    __slots__ = ("artifact", "classifier", "group", "optional", "scope", "type", "version")

    group: str | None
    artifact: str | None
    version: str | None
    type: str | None
    classifier: str | None
    scope: str | None
    optional: str | None

    def __init__(self, el: ET.Element) -> None:
        self.group = _text(el, "groupId")
        self.artifact = _text(el, "artifactId")
        self.version = _text(el, "version")
        self.type = _text(el, "type")
        self.classifier = _text(el, "classifier")
        self.scope = _text(el, "scope")
        self.optional = _text(el, "optional")


class Parent:
    """A <parent> declaration.

    relpath is None when <relativePath> is absent (Maven's default ../pom.xml
    applies), "" when it is present but empty (skip the file system), or the
    declared value.
    """

    __slots__ = ("artifact", "group", "relpath", "version")

    group: str | None
    artifact: str | None
    version: str | None
    relpath: str | None

    def __init__(self, el: ET.Element) -> None:
        self.group = _text(el, "groupId")
        self.artifact = _text(el, "artifactId")
        self.version = _text(el, "version")
        rp = el.find("relativePath")
        self.relpath = None if rp is None else (rp.text or "").strip()


class RawPom:
    """One pom.xml file, uninterpolated.

    Managed dependencies are split three ways for fast lookup:
    `imports` holds BOM imports (type pom, scope import); `mgmt_index` maps a
    literal (groupId, artifactId, classifier) key to its entries; and
    `mgmt_dynamic` holds entries whose key contains ${...} and so can only be
    matched after interpolation.
    """

    __slots__ = (
        "artifact",
        "deps",
        "group",
        "imports",
        "mgmt",
        "mgmt_dynamic",
        "mgmt_index",
        "parent",
        "path",
        "props",
        "version",
    )

    path: str
    group: str | None
    artifact: str | None
    version: str | None
    parent: Parent | None
    props: dict[str, str]
    deps: list[Dep]
    mgmt: list[Dep]
    imports: list[Dep]
    mgmt_index: dict[Key, list[Dep]]
    mgmt_dynamic: list[Dep]


def _deps(el: ET.Element | None) -> list[Dep]:
    if el is None:
        return []
    return [Dep(d) for d in el.findall("dependency")]


def read_pom(path: str) -> RawPom:
    """Parse `path` into a RawPom. Raises PomError on any read or parse failure."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError, UnicodeError, ValueError) as e:
        raise PomError(str(e)) from None
    _strip_namespaces(root)
    if root.tag != "project":
        raise PomError("root element is not <project>")

    pom = RawPom()
    pom.path = path
    pom.group = _text(root, "groupId")
    pom.artifact = _text(root, "artifactId")
    pom.version = _text(root, "version")
    parent = root.find("parent")
    pom.parent = None if parent is None else Parent(parent)

    props: dict[str, str] = {}
    props_el = root.find("properties")
    if props_el is not None:
        for child in props_el:
            if type(child.tag) is str:
                props[child.tag] = (child.text or "").strip()
    pom.props = props

    pom.deps = _deps(root.find("dependencies"))

    mgmt: list[Dep] = []
    imports: list[Dep] = []
    index: dict[Key, list[Dep]] = {}
    dynamic: list[Dep] = []
    for d in _deps(root.find("dependencyManagement/dependencies")):
        if d.type == "pom" and d.scope == "import":
            imports.append(d)
            continue
        mgmt.append(d)
        key = (d.group or "", d.artifact or "", d.classifier or "")
        if "${" in key[0] or "${" in key[1] or "${" in key[2]:
            dynamic.append(d)
        else:
            index.setdefault(key, []).append(d)
    pom.mgmt = mgmt
    pom.imports = imports
    pom.mgmt_index = index
    pom.mgmt_dynamic = dynamic
    return pom
