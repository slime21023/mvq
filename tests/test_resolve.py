import os
import unittest

from helpers import ProjectCase, bom_import, dep, deps, gav, mgmt, parent, pom, props

from mvq.resolve import Project, discover, interpolate


class InterpolateTest(unittest.TestCase):
    def test_nested_up_to_five_levels(self):
        lookup = {"p1": "${p2}", "p2": "${p3}", "p3": "${p4}", "p4": "${p5}", "p5": "x"}
        self.assertEqual(interpolate("v=${p1}", lookup), "v=x")

    def test_stops_beyond_five_levels(self):
        lookup = {f"p{i}": f"${{p{i + 1}}}" for i in range(1, 7)}
        lookup["p7"] = "x"
        self.assertEqual(interpolate("${p1}", lookup), "${p6}")

    def test_cycle_stops(self):
        self.assertEqual(interpolate("${a}", {"a": "${b}", "b": "${a}"}), "${a}")
        self.assertEqual(interpolate("${a}", {"a": "${a}"}), "${a}")

    def test_undefined_is_kept(self):
        self.assertEqual(
            interpolate("${known}-${unknown.prop}", {"known": "k"}), "k-${unknown.prop}"
        )

    def test_plain_text_untouched(self):
        self.assertEqual(interpolate("1.0", {}), "1.0")
        self.assertIsNone(interpolate(None, {}))


class DiscoverTest(ProjectCase):
    def test_skips_build_and_tool_dirs_and_sorts_in_tree_order(self):
        doc = pom(gav("g", "a", "1"))
        self.write(
            {
                rel: doc
                for rel in (
                    "pom.xml",
                    "b/pom.xml",
                    "a/pom.xml",
                    "a/x/pom.xml",
                    "a-b/pom.xml",
                    "target/pom.xml",
                    ".git/pom.xml",
                    ".idea/pom.xml",
                    "node_modules/pom.xml",
                    ".mvn/pom.xml",
                    "a/target/pom.xml",
                )
            }
        )
        root, files = discover(self.root)
        rels = [os.path.relpath(f, root).replace(os.sep, "/") for f in files]
        self.assertEqual(rels, ["pom.xml", "a/pom.xml", "a/x/pom.xml", "a-b/pom.xml", "b/pom.xml"])

    def test_single_file(self):
        self.write({"sub/pom.xml": pom(gav("g", "a", "1"))})
        root, files = discover(os.path.join(self.root, "sub", "pom.xml"))
        self.assertEqual(len(files), 1)
        self.assertEqual(root, os.path.join(self.root, "sub"))


class ResolveCase(ProjectCase):
    def project(self, use_m2=True):
        self.warnings: list[str] = []
        return Project(self.root, use_m2=use_m2, warn=self.warnings.append)

    def module(self, project, name):
        return next(m for m in project.models if m.name == name)

    def dep_strings(self, model):
        return [f"{d.coord}:{d.tag}" for d in model.dependencies()]


class InheritanceTest(ResolveCase):
    def test_coordinates_and_properties_are_inherited(self):
        self.write(
            {
                "pom.xml": pom(gav("com.app", "root", "1.0") + props(java="17", lib="2.0")),
                "core/pom.xml": pom(
                    parent("com.app", "root", "1.0")
                    + "<artifactId>core</artifactId>"
                    + props(java="21")
                    + deps(
                        dep("${project.groupId}", "util", "${project.version}"),
                        dep("org.lib", "lib", "${lib}"),
                    )
                ),
            }
        )
        core = self.module(self.project(), "core")
        self.assertEqual((core.group, core.artifact, core.version), ("com.app", "core", "1.0"))
        self.assertEqual(dict(core.properties()), {"java": "21", "lib": "2.0"})
        self.assertEqual(
            self.dep_strings(core), ["com.app:util:1.0:compile", "org.lib:lib:2.0:compile"]
        )

    def test_ci_friendly_revision(self):
        self.write(
            {
                "pom.xml": pom(
                    gav("com.app", "root", "${revision}${changelist}")
                    + props(revision="2.1.0", changelist="-SNAPSHOT")
                ),
                "m/pom.xml": pom(
                    parent("com.app", "root", "${revision}${changelist}")
                    + "<artifactId>m</artifactId>"
                ),
            }
        )
        m = self.module(self.project(), "m")
        self.assertEqual(m.version, "2.1.0-SNAPSHOT")

    def test_parent_dependency_management_applies_to_child(self):
        self.write(
            {
                "pom.xml": pom(
                    gav("com.app", "root", "1") + mgmt(dep("org.x", "x", "9.9", scope="test"))
                ),
                "c/pom.xml": pom(
                    parent("com.app", "root", "1")
                    + "<artifactId>c</artifactId>"
                    + deps(dep("org.x", "x"), dep("org.y", "y"))
                ),
            }
        )
        c = self.module(self.project(), "c")
        self.assertEqual(self.dep_strings(c), ["org.x:x:9.9:test", "org.y:y:managed:compile"])

    def test_relative_path_to_directory(self):
        self.write(
            {
                "parent/pom.xml": pom(gav("com.app", "par", "1") + props(k="v")),
                "child/pom.xml": pom(
                    parent("com.app", "par", "1", "../parent") + "<artifactId>child</artifactId>"
                ),
            }
        )
        child = self.module(self.project(), "child")
        self.assertEqual(dict(child.properties()), {"k": "v"})

    def test_relative_path_mismatch_falls_back_to_repository(self):
        self.write(
            {
                "pom.xml": pom(gav("com.other", "unrelated", "1") + props(k="wrong")),
                "app/pom.xml": pom(
                    parent("org.ext", "ext-parent", "3") + gav("com.app", "app", "1")
                ),
            }
        )
        self.install(
            "org.ext", "ext-parent", "3", pom(gav("org.ext", "ext-parent", "3") + props(k="right"))
        )
        app = self.module(self.project(), "app")
        self.assertEqual(dict(app.properties()), {"k": "right"})

    def test_empty_relative_path_uses_repository(self):
        self.write(
            {
                "../pom.xml": pom(gav("org.ext", "boot-parent", "3") + props(k="local")),
                "pom.xml": pom(
                    parent("org.ext", "boot-parent", "3", "")
                    + gav("com.app", "app", "1")
                    + deps(dep("org.lib", "lib"))
                ),
            }
        )
        self.install(
            "org.ext",
            "boot-parent",
            "3",
            pom(
                gav("org.ext", "boot-parent", "3")
                + props(k="repo", **{"lib.version": "4.2"})
                + mgmt(dep("org.lib", "lib", "${lib.version}"))
            ),
        )
        app = self.project().models[0]
        self.assertEqual(dict(app.properties())["k"], "repo")
        self.assertEqual(self.dep_strings(app), ["org.lib:lib:4.2:compile"])

    def test_no_m2_leaves_versions_managed(self):
        self.write(
            {
                "pom.xml": pom(
                    parent("org.ext", "boot-parent", "3", "")
                    + gav("com.app", "app", "1")
                    + deps(dep("org.lib", "lib"))
                )
            }
        )
        self.install(
            "org.ext",
            "boot-parent",
            "3",
            pom(gav("org.ext", "boot-parent", "3") + mgmt(dep("org.lib", "lib", "4.2"))),
        )
        self.assertEqual(
            self.dep_strings(self.project(use_m2=False).models[0]), ["org.lib:lib:managed:compile"]
        )

    def test_circular_parents_warn_and_keep_data(self):
        self.write(
            {
                "a/pom.xml": pom(
                    parent("g", "b", "1", "../b") + gav("g", "a", "1") + props(pa="1")
                ),
                "b/pom.xml": pom(
                    parent("g", "a", "1", "../a") + gav("g", "b", "1") + props(pb="2")
                ),
            }
        )
        project = self.project()
        a = self.module(project, "a")
        self.assertEqual(dict(a.properties()), {"pa": "1", "pb": "2"})
        self.assertTrue(any("Circular parent" in w for w in self.warnings))
        self.assertEqual(len(self.warnings), len(set(self.warnings)))


class BomTest(ResolveCase):
    def test_bom_resolves_in_its_own_context(self):
        # The BOM's version property comes from the BOM's parent, not the importer.
        self.install(
            "org.bom", "bom-parent", "5", pom(gav("org.bom", "bom-parent", "5") + props(lib="5.0"))
        )
        self.install(
            "org.bom",
            "bom",
            "5",
            pom(
                parent("org.bom", "bom-parent", "5")
                + "<artifactId>bom</artifactId>"
                + mgmt(
                    dep("org.lib", "lib", "${lib}"),
                    dep("${project.groupId}", "core", "${project.version}"),
                )
            ),
        )
        self.write(
            {
                "pom.xml": pom(
                    gav("com.app", "app", "1")
                    + props(lib="WRONG")
                    + mgmt(bom_import("org.bom", "bom", "5"))
                    + deps(dep("org.lib", "lib"), dep("org.bom", "core"))
                )
            }
        )
        self.assertEqual(
            self.dep_strings(self.project().models[0]),
            ["org.lib:lib:5.0:compile", "org.bom:core:5:compile"],
        )

    def test_first_declared_bom_wins(self):
        self.install("b", "one", "1", pom(gav("b", "one", "1") + mgmt(dep("x", "x", "1.0"))))
        self.install(
            "b",
            "two",
            "1",
            pom(gav("b", "two", "1") + mgmt(dep("x", "x", "2.0"), dep("y", "y", "2.0"))),
        )
        self.write(
            {
                "pom.xml": pom(
                    gav("g", "a", "1")
                    + mgmt(bom_import("b", "one", "1"), bom_import("b", "two", "1"))
                    + deps(dep("x", "x"), dep("y", "y"))
                )
            }
        )
        self.assertEqual(
            self.dep_strings(self.project().models[0]), ["x:x:1.0:compile", "y:y:2.0:compile"]
        )

    def test_explicit_management_in_parent_beats_child_bom(self):
        self.install("b", "bom", "1", pom(gav("b", "bom", "1") + mgmt(dep("x", "x", "from-bom"))))
        self.write(
            {
                "pom.xml": pom(gav("g", "root", "1") + mgmt(dep("x", "x", "explicit"))),
                "c/pom.xml": pom(
                    parent("g", "root", "1")
                    + "<artifactId>c</artifactId>"
                    + mgmt(bom_import("b", "bom", "1"))
                    + deps(dep("x", "x"))
                ),
            }
        )
        c = self.module(self.project(), "c")
        self.assertEqual(self.dep_strings(c), ["x:x:explicit:compile"])

    def test_nested_bom_imports(self):
        self.install("b", "inner", "1", pom(gav("b", "inner", "1") + mgmt(dep("x", "x", "inner"))))
        self.install(
            "b", "outer", "1", pom(gav("b", "outer", "1") + mgmt(bom_import("b", "inner", "1")))
        )
        self.write(
            {
                "pom.xml": pom(
                    gav("g", "a", "1") + mgmt(bom_import("b", "outer", "1")) + deps(dep("x", "x"))
                )
            }
        )
        self.assertEqual(self.dep_strings(self.project().models[0]), ["x:x:inner:compile"])

    def test_workspace_bom_works_without_m2(self):
        self.write(
            {
                "bom/pom.xml": pom(gav("com.app", "app-bom", "1") + mgmt(dep("x", "x", "7"))),
                "svc/pom.xml": pom(
                    gav("com.app", "svc", "1")
                    + mgmt(bom_import("com.app", "app-bom", "1"))
                    + deps(dep("x", "x"))
                ),
            }
        )
        svc = self.module(self.project(use_m2=False), "svc")
        self.assertEqual(self.dep_strings(svc), ["x:x:7:compile"])

    def test_circular_bom_import_does_not_hang(self):
        self.install(
            "b",
            "one",
            "1",
            pom(gav("b", "one", "1") + mgmt(bom_import("b", "two", "1"), dep("x", "x", "1"))),
        )
        self.install("b", "two", "1", pom(gav("b", "two", "1") + mgmt(bom_import("b", "one", "1"))))
        self.write(
            {
                "pom.xml": pom(
                    gav("g", "a", "1") + mgmt(bom_import("b", "one", "1")) + deps(dep("x", "x"))
                )
            }
        )
        self.assertEqual(self.dep_strings(self.project().models[0]), ["x:x:1:compile"])
        self.assertTrue(any("Circular BOM" in w for w in self.warnings))


class DependencyFieldsTest(ResolveCase):
    def test_classifier_optional_and_scope(self):
        self.write(
            {
                "pom.xml": pom(
                    gav("g", "a", "1")
                    + mgmt(dep("n", "native", "3", classifier="linux"))
                    + deps(
                        dep("n", "native", classifier="linux"),
                        dep("n", "native", classifier="osx"),
                        dep("o", "opt", "1", optional="true"),
                        dep("t", "test", "1", scope="test"),
                    )
                )
            }
        )
        self.assertEqual(
            self.dep_strings(self.project().models[0]),
            [
                "n:native:3:linux:compile",
                "n:native:managed:osx:compile",
                "o:opt:1:compile,optional",
                "t:test:1:test",
            ],
        )


if __name__ == "__main__":
    unittest.main()
