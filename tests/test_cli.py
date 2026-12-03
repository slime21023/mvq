import json
import os
import subprocess
import sys
import unittest

from helpers import ProjectCase, dep, deps, gav, mgmt, parent, pom, props


class CliOutputTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.write(
            {
                "pom.xml": pom(
                    gav("com.app", "root", "1.0.0")
                    + "<packaging>pom</packaging>"
                    + props(**{"java.version": "21", "quarkus.version": "3.15.1"})
                    + mgmt(dep("org.slf4j", "slf4j-api", "2.0.9"))
                ),
                "core/pom.xml": pom(
                    parent("com.app", "root", "1.0.0")
                    + "<artifactId>core</artifactId>"
                    + deps(dep("org.slf4j", "slf4j-api"))
                ),
                "user-svc/pom.xml": pom(
                    parent("com.app", "root", "1.0.0")
                    + "<artifactId>user-svc</artifactId>"
                    + deps(
                        dep("com.auth0", "java-jwt", "4.4.0"),
                        dep("org.slf4j", "slf4j-api", optional="true"),
                    )
                ),
            }
        )

    def test_info(self):
        code, out, err = self.mvq("info")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            out,
            "com.app:root:1.0.0 (pom.xml)\n"
            "com.app:core:1.0.0 (core/pom.xml)\n"
            "com.app:user-svc:1.0.0 (user-svc/pom.xml)\n",
        )
        code, out, _ = self.mvq("info", "--json")
        self.assertEqual(
            out,
            '[{"mod":"com.app:root:1.0.0","file":"pom.xml"},'
            '{"mod":"com.app:core:1.0.0","file":"core/pom.xml"},'
            '{"mod":"com.app:user-svc:1.0.0","file":"user-svc/pom.xml"}]\n',
        )

    def test_deps(self):
        code, out, _ = self.mvq("deps")
        self.assertEqual(
            out,
            "[core]\n  org.slf4j:slf4j-api:2.0.9 (compile)\n"
            "[user-svc]\n  com.auth0:java-jwt:4.4.0 (compile)\n"
            "  org.slf4j:slf4j-api:2.0.9 (compile,optional)\n",
        )
        code, out, _ = self.mvq("deps", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            [
                {"mod": "core", "deps": ["org.slf4j:slf4j-api:2.0.9:compile"]},
                {
                    "mod": "user-svc",
                    "deps": [
                        "com.auth0:java-jwt:4.4.0:compile",
                        "org.slf4j:slf4j-api:2.0.9:compile,optional",
                    ],
                },
            ],
        )
        self.assertNotIn(" ", out)

    def test_search_matches_group_artifact_or_both_case_insensitively(self):
        for keyword in ("JWT", "com.auth0", "auth0:java"):
            code, out, _ = self.mvq("search", keyword)
            self.assertEqual(
                (code, out), (0, "[user-svc]\n  com.auth0:java-jwt:4.4.0 (compile)\n"), keyword
            )
        code, out, _ = self.mvq("search", "jwt", "--json")
        self.assertEqual(out, '[{"mod":"user-svc","deps":["com.auth0:java-jwt:4.4.0:compile"]}]\n')

    def test_search_without_hits_is_success(self):
        self.assertEqual(self.mvq("search", "nothing"), (0, "", ""))
        self.assertEqual(self.mvq("search", "nothing", "--json"), (0, "[]\n", ""))

    def test_props(self):
        code, out, _ = self.mvq("props", "version", "-p", os.path.join(self.root, "core"))
        self.assertEqual(code, 0)
        self.assertEqual(out, "[core] java.version=21, quarkus.version=3.15.1\n")
        code, out, _ = self.mvq("props", "java", "--json")
        self.assertEqual(
            json.loads(out),
            [{"mod": m, "props": {"java.version": "21"}} for m in ("root", "core", "user-svc")],
        )


class CliNamingTest(ProjectCase):
    def test_duplicate_artifact_ids_use_paths(self):
        self.write(
            {
                "services/api/pom.xml": pom(gav("g", "api", "1") + deps(dep("x", "x", "1"))),
                "clients/api/pom.xml": pom(gav("g2", "api", "1") + deps(dep("x", "x", "1"))),
                "web/pom.xml": pom(gav("g", "web", "1") + deps(dep("x", "x", "1"))),
            }
        )
        code, out, _ = self.mvq("search", "x")
        self.assertEqual(code, 0)
        self.assertEqual(
            [line for line in out.splitlines() if line.startswith("[")],
            ["[clients/api]", "[services/api]", "[web]"],
        )


class CliErrorTest(ProjectCase):
    def assertOneLine(self, err):
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertNotIn("Traceback", err)

    def test_help_is_short(self):
        code, out, _ = self.mvq("-h")
        self.assertEqual(code, 0)
        self.assertLessEqual(len(out.splitlines()), 15)

    def test_missing_path(self):
        code, _, err = self.mvq("info", "-p", os.path.join(self.root, "nope"))
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("Error: Path not found"))
        self.assertOneLine(err)

    def test_no_pom(self):
        code, _, err = self.mvq("info")
        self.assertEqual(code, 1)
        self.assertEqual(err, f"Error: No pom.xml found in {self.root}\n")

    def test_bad_arguments(self):
        for args in (
            (),
            ("bogus",),
            ("info", "extra"),
            ("search",),
            ("deps", "--frob"),
            ("info", "-p"),
        ):
            code, _, err = self.mvq(*args)
            self.assertEqual(code, 1, args)
            self.assertOneLine(err)

    def test_some_broken_poms_are_skipped(self):
        self.write(
            {"ok/pom.xml": pom(gav("g", "ok", "1")), "broken/pom.xml": "<project><oops></project>"}
        )
        code, out, err = self.mvq("info")
        self.assertEqual(code, 0)
        self.assertEqual(out, "g:ok:1 (ok/pom.xml)\n")
        self.assertEqual(err, "Warn: Invalid XML skipped: broken/pom.xml\n")

    def test_all_broken_poms(self):
        self.write({"a/pom.xml": "not xml", "b/pom.xml": "<project>"})
        code, out, err = self.mvq("info")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.endswith("Error: All pom.xml files failed to parse\n"))
        self.assertNotIn("Traceback", err)


class ClosedStdoutTest(ProjectCase):
    """A reader that stops early (`mvq deps | head -1`) must not produce errors.

    Windows reports a closed pipe as EINVAL rather than EPIPE, and buffered
    output only fails at interpreter exit, so this runs a real process.
    """

    def run_closed(self, *args):
        proc = subprocess.Popen(
            [sys.executable, "-m", "mvq", *args],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdout is not None and proc.stderr is not None
        proc.stdout.close()  # before mvq writes anything: it is still starting up
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.stderr.close()
        return proc.wait(), err

    def test_results(self):
        self.write({"pom.xml": pom(gav("com.app", "root", "1.0.0"))})
        self.assertEqual(self.run_closed("info", "--no-m2", "-p", self.root), (0, ""))

    def test_help(self):
        self.assertEqual(self.run_closed("-h"), (0, ""))


if __name__ == "__main__":
    unittest.main()
