import os
import unittest

from helpers import ProjectCase, bom_import, dep, deps, gav, mgmt, parent, pom, props

from mvq.pom import PomError, read_pom


class ReadPomTest(ProjectCase):
    def read(self, text):
        self.write({"pom.xml": text})
        return read_pom(os.path.join(self.root, "pom.xml"))

    def test_namespaced_and_plain_poms_parse_the_same(self):
        body = gav("com.app", "core", "1.0") + props(a="1") + deps(dep("x", "y", "2"))
        for ns in (True, False):
            p = self.read(pom(body, ns=ns))
            self.assertEqual((p.group, p.artifact, p.version), ("com.app", "core", "1.0"))
            self.assertEqual(p.props, {"a": "1"})
            self.assertEqual([(d.group, d.artifact, d.version) for d in p.deps], [("x", "y", "2")])

    def test_relative_path_three_states(self):
        for rp, expected in ((None, None), ("", ""), ("../x", "../x")):
            p = self.read(pom(parent("g", "p", "1", rp) + "<artifactId>c</artifactId>"))
            self.assertEqual(p.parent.relpath, expected)
        p = self.read(
            pom("<parent>" + gav("g", "p", "1") + "<relativePath></relativePath></parent>")
        )
        self.assertEqual(p.parent.relpath, "")

    def test_dependency_management_is_split(self):
        p = self.read(
            pom(
                gav("g", "a", "1")
                + mgmt(
                    dep("x", "lit", "1"),
                    dep("${project.groupId}", "dyn", "2"),
                    bom_import("b", "bom", "3"),
                )
            )
        )
        self.assertEqual(list(p.mgmt_index), [("x", "lit", "")])
        self.assertEqual([d.artifact for d in p.mgmt_dynamic], ["dyn"])
        self.assertEqual([d.artifact for d in p.imports], ["bom"])

    def test_dependencies_in_profiles_and_build_are_ignored(self):
        p = self.read(
            pom(
                gav("g", "a", "1")
                + "<profiles><profile>"
                + deps(dep("x", "prof", "1"))
                + "</profile></profiles>"
                + "<build><plugins><plugin>"
                + deps(dep("x", "plug", "1"))
                + "</plugin></plugins></build>"
            )
        )
        self.assertEqual(p.deps, [])

    def test_invalid_xml_raises(self):
        with self.assertRaises(PomError):
            self.read("<project><broken></project>")

    def test_non_project_root_raises(self):
        with self.assertRaises(PomError):
            self.read("<settings/>")


if __name__ == "__main__":
    unittest.main()
