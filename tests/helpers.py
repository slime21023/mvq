"""Test helpers: build throwaway Maven projects and a fake local repository."""

import contextlib
import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

from mvq.cli import main

NS = 'xmlns="http://maven.apache.org/POM/4.0.0"'


def pom(body, ns=True):
    """A minimal POM document wrapping `body`."""
    attr = f" {NS}" if ns else ""
    return f'<?xml version="1.0"?>\n<project{attr}><modelVersion>4.0.0</modelVersion>{body}</project>\n'


def gav(g, a, v=None):
    out = f"<groupId>{g}</groupId><artifactId>{a}</artifactId>"
    return out + (f"<version>{v}</version>" if v else "")


def dep(g, a, v=None, **extra):
    inner = gav(g, a, v) + "".join(f"<{k}>{val}</{k}>" for k, val in extra.items())
    return f"<dependency>{inner}</dependency>"


def deps(*items):
    return "<dependencies>" + "".join(items) + "</dependencies>"


def mgmt(*items):
    return "<dependencyManagement>" + deps(*items) + "</dependencyManagement>"


def bom_import(g, a, v):
    return dep(g, a, v, type="pom", scope="import")


def props(**kv):
    return "<properties>" + "".join(f"<{k}>{v}</{k}>" for k, v in kv.items()) + "</properties>"


def parent(g, a, v, relpath=None):
    rp = (
        ""
        if relpath is None
        else ("<relativePath/>" if relpath == "" else f"<relativePath>{relpath}</relativePath>")
    )
    return f"<parent>{gav(g, a, v)}{rp}</parent>"


class ProjectCase(unittest.TestCase):
    """Each test gets a temp project dir (`self.root`) and an empty fake repo (`self.repo`)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mvq-test-")
        self.root = os.path.join(self.tmp, "proj")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.root)
        os.makedirs(self.repo)
        patcher = mock.patch.dict(os.environ, {"MAVEN_REPO_LOCAL": self.repo})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, files, base=None):
        base = base or self.root
        for rel, text in files.items():
            path = os.path.join(base, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

    def install(self, g, a, v, text):
        """Put a POM into the fake local repository."""
        rel = "/".join([*g.split("."), a, v, f"{a}-{v}.pom"])
        self.write({rel: text}, base=self.repo)

    def mvq(self, *args):
        """Run the CLI against self.root; returns (exit_code, stdout, stderr)."""
        argv = list(args)
        if "-p" not in argv and "--path" not in argv:
            argv += ["-p", self.root]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()
