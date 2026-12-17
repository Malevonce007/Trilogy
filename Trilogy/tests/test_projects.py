import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from trilogy import cleanup, projects

DAY = 86400


def put(path: Path, size=100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def age(path: Path, days: float) -> None:
    t = time.time() - days * DAY
    os.utime(path, (t, t))


def link_or_skip(test, src, dst, is_dir=False):
    try:
        os.symlink(src, dst, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        test.skipTest("symlinks not allowed here")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # long names, like the paths a scan reports (the Windows temp folder can be an 8.3 name)
        self.base = Path(os.path.realpath(self._tmp.name))
        self.home = self.base / "Users" / "max"
        self.code = self.home / "code"
        self.code.mkdir(parents=True)
        self.env = {"USERPROFILE": str(self.home),
                    "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
                    "APPDATA": str(self.home / "AppData" / "Roaming"),
                    "SystemRoot": str(self.base / "Windows")}

    def tearDown(self):
        self._tmp.cleanup()

    def node_project(self, name="web", idle_days=0, size=500):
        proj = self.code / name
        put(proj / "package.json", 10)
        put(proj / "src" / "index.js", 10)
        put(proj / "node_modules" / "left-pad" / "index.js", size)
        put(proj / "node_modules" / "left-pad" / "package.json", 20)
        for child in proj.iterdir():
            age(child, idle_days)
        return proj

    def scan(self, roots=None):
        return projects.scan(roots or [self.code], env=self.env)

    def junk(self, res):
        return sorted((j.kind.key, j.path.relative_to(self.code).as_posix()) for p in res.projects for j in p.junk)


class Find(Base):
    def test_node_modules_needs_package_json(self):
        self.node_project()
        put(self.code / "loose" / "node_modules" / "a.js")      # no package.json next to it
        self.assertEqual(self.junk(self.scan()), [("node_modules", "web/node_modules")])

    def test_size_and_project(self):
        proj = self.node_project(size=1000)
        [p] = self.scan().projects
        self.assertEqual(p.path.name, proj.name)
        self.assertEqual((p.junk[0].size, p.junk[0].files), (1020, 2))

    def test_nested_node_modules_not_listed_twice(self):
        proj = self.node_project()
        put(proj / "node_modules" / "left-pad" / "node_modules" / "x" / "i.js")
        self.assertEqual(self.junk(self.scan()), [("node_modules", "web/node_modules")])

    def test_markers_pick_the_kind(self):
        put(self.code / "game" / "Cargo.toml")
        put(self.code / "game" / "target" / "debug" / "game.exe")
        put(self.code / "api" / "pom.xml")
        put(self.code / "api" / "target" / "api.jar")
        put(self.code / "photos" / "target" / "me.jpg")          # just a folder called target
        put(self.code / "app" / "App.csproj")
        put(self.code / "app" / "bin" / "Debug" / "App.dll")
        put(self.code / "app" / "obj" / "x.cache")
        put(self.code / "android" / "build.gradle.kts")
        put(self.code / "android" / "build" / "out.apk")
        put(self.code / "notes" / "build" / "keep.txt")          # no build file next to it
        self.assertEqual(self.junk(self.scan()), [
            ("dotnet_bin", "app/bin"), ("dotnet_obj", "app/obj"), ("gradle_build", "android/build"),
            ("maven", "api/target"), ("rust", "game/target")])
        self.assertTrue((self.code / "photos" / "target" / "me.jpg").exists())

    def test_marker_must_be_a_file(self):
        (self.code / "x" / "package.json").mkdir(parents=True)
        put(self.code / "x" / "node_modules" / "a.js")
        self.assertEqual(self.scan().projects, [])

    def test_python(self):
        proj = self.code / "tool"
        put(proj / "pyproject.toml")
        put(proj / "tool" / "__pycache__" / "main.cpython-312.pyc")
        put(proj / ".pytest_cache" / "v" / "cache" / "lastfailed")
        put(proj / ".venv" / "pyvenv.cfg")
        put(proj / ".venv" / "Lib" / "site-packages" / "x.py")
        put(proj / "venv" / "notes.txt")                         # no pyvenv.cfg: not a venv
        put(self.code / "mixed" / "__pycache__" / "a.pyc")
        put(self.code / "mixed" / "__pycache__" / "important.txt")
        res = self.scan()
        self.assertEqual(self.junk(res), [("pycache", "tool/tool/__pycache__"),
                                          ("pytest", "tool/.pytest_cache"), ("venv", "tool/.venv")])
        [p] = res.projects
        self.assertEqual(p.path, proj)  # junk deeper down belongs to the project

    def test_venv_not_ticked(self):
        put(self.code / "tool" / "pyproject.toml")
        put(self.code / "tool" / ".venv" / "pyvenv.cfg")
        put(self.code / "tool" / ".pytest_cache" / "x")
        for child in (self.code / "tool").iterdir():
            age(child, 100)
        res = self.scan()
        picked = projects.default_pick(res, 30)
        self.assertEqual({Path(p).name for p in picked}, {".pytest_cache"})

    def test_idle_days_pick(self):
        self.node_project("old", idle_days=90)
        self.node_project("new", idle_days=1)
        res = self.scan()
        self.assertEqual({Path(p).parent.name for p in projects.default_pick(res, 30)}, {"old"})
        self.assertEqual({Path(p).parent.name for p in projects.default_pick(res, 0)}, {"old", "new"})
        old = next(p for p in res.projects if p.path.name == "old")
        self.assertGreaterEqual(old.idle_days(), 89)

    def test_last_change_ignores_the_junk(self):
        proj = self.node_project(idle_days=200)
        age(proj / "node_modules", 0)        # npm install just ran
        [p] = self.scan().projects
        self.assertGreaterEqual(p.idle_days(), 199)

    def test_skips_git_and_appdata(self):
        put(self.home / "AppData" / "Local" / "x" / "package.json")
        put(self.home / "AppData" / "Local" / "x" / "node_modules" / "a.js")
        put(self.code / "web" / ".git" / "package.json")
        put(self.code / "web" / ".git" / "node_modules" / "a.js")
        res = projects.scan([self.home], env=self.env)
        self.assertEqual(res.projects, [])

    def test_symlinked_folder_not_followed(self):
        other = self.base / "elsewhere"
        put(other / "package.json")
        put(other / "node_modules" / "a.js")
        link_or_skip(self, other, self.code / "link", is_dir=True)
        self.assertEqual(self.scan().projects, [])

    def test_depth_limit(self):
        deep = self.code.joinpath(*"abcdefghij")
        put(deep / "package.json")
        put(deep / "node_modules" / "a.js")
        self.assertEqual(projects.scan([self.code], env=self.env, max_depth=3).projects, [])
        self.assertEqual(len(projects.scan([self.code], env=self.env, max_depth=12).projects), 1)


class Roots(Base):
    def test_check_root(self):
        self.assertIsNone(projects.check_root(self.code, self.env))
        self.assertIsNone(projects.check_root(self.home, self.env))
        (self.base / "Windows" / "System32").mkdir(parents=True)
        (self.home / "AppData" / "Local").mkdir(parents=True)
        for bad in (self.base / "Users", self.base / "Windows", self.base / "Windows" / "System32",
                    self.home / "AppData" / "Local", Path(self.base.anchor)):
            self.assertIsNotNone(projects.check_root(bad, self.env), bad)
        self.assertIsNotNone(projects.check_root(self.base / "missing", self.env))

    def test_bad_root_reported(self):
        res = projects.scan([self.base / "Users"], env=self.env)
        self.assertEqual(res.projects, [])
        self.assertTrue(res.errors)

    def test_default_roots(self):
        (self.home / "Documents").mkdir()
        roots = projects.default_roots(self.env)
        self.assertIn(self.code, roots)
        self.assertIn(self.home / "Documents", roots)
        self.assertNotIn(self.home / "Desktop", roots)


class Clean(Base):
    def test_deletes_only_the_junk(self):
        proj = self.node_project(size=300)
        res = self.scan()
        rep = projects.clean([j for p in res.projects for j in p.junk], env=self.env)
        self.assertEqual((rep.folders, rep.deleted, rep.freed), (1, 2, 320))
        self.assertFalse((proj / "node_modules").exists())
        self.assertTrue((proj / "package.json").exists())
        self.assertTrue((proj / "src" / "index.js").exists())

    def test_link_inside_removed_not_followed(self):
        proj = self.node_project()
        keep = put(self.base / "shared" / "lib" / "keep.js")
        link_or_skip(self, keep.parent, proj / "node_modules" / "shared-lib", is_dir=True)
        link_or_skip(self, keep, proj / "node_modules" / "file-link.js")
        [p] = self.scan().projects
        rep = projects.clean(p.junk, env=self.env)
        self.assertEqual(rep.folders, 1)
        self.assertTrue(keep.exists())
        self.assertFalse((proj / "node_modules").exists())

    def test_marker_gone_after_scan(self):
        proj = self.node_project()
        [p] = self.scan().projects
        (proj / "package.json").unlink()
        rep = projects.clean(p.junk, env=self.env)
        self.assertEqual(rep.folders, 0)
        self.assertEqual(rep.skipped[0][1], "no longer looks rebuildable")
        self.assertTrue((proj / "node_modules").exists())

    def test_folder_swapped_for_link_after_scan(self):
        proj = self.node_project()
        [p] = self.scan().projects
        keep = put(self.base / "precious" / "a.js")
        projects.delete_folder(proj / "node_modules", projects.ProjectReport())
        link_or_skip(self, keep.parent, proj / "node_modules", is_dir=True)
        rep = projects.clean(p.junk, env=self.env)
        self.assertEqual(rep.skipped[0][1], "no longer a plain folder")
        self.assertTrue(keep.exists())

    def test_tampered_path_outside_root(self):
        self.node_project()
        [p] = self.scan().projects
        other = self.base / "other"
        put(other / "package.json")
        put(other / "node_modules" / "a.js")
        p.junk[0].path = other / "node_modules"
        rep = projects.clean(p.junk, env=self.env)
        self.assertEqual(rep.skipped[0][1], "outside the chosen folder")
        self.assertTrue((other / "node_modules" / "a.js").exists())

    def test_locked_file_skipped(self):
        proj = self.node_project()
        put(proj / "node_modules" / "locked.node")
        [p] = self.scan().projects
        real = os.remove

        def fake(path):
            if str(path).endswith("locked.node"):
                raise PermissionError("in use")
            real(path)

        with mock.patch("trilogy.cleanup.os.remove", side_effect=fake), \
                mock.patch("trilogy.cleanup.os.chmod"):
            rep = projects.clean(p.junk, env=self.env)
        self.assertEqual(rep.folders, 0)
        self.assertEqual(rep.deleted, 2)
        self.assertEqual(rep.skipped[0][1], "in use or access denied")
        self.assertTrue((proj / "node_modules" / "locked.node").exists())

    def test_vanished_folder_ignored(self):
        proj = self.node_project()
        [p] = self.scan().projects
        projects.delete_folder(proj / "node_modules", projects.ProjectReport())
        rep = projects.clean(p.junk, env=self.env)
        self.assertEqual((rep.folders, rep.skipped), (0, []))

    def test_progress(self):
        self.node_project()
        [p] = self.scan().projects
        seen = []
        projects.clean(p.junk, progress=lambda d, t: seen.append((d, t)), env=self.env)
        self.assertEqual(seen[-1], (2, 2))


class DeveloperCaches(Base):
    def test_listed_when_present_never_default_or_auto(self):
        local = self.home / "AppData" / "Local"
        put(local / "npm-cache" / "_cacache" / "x")
        put(self.home / ".gradle" / "caches" / "y")
        targets = cleanup.developer_targets(self.env)
        self.assertEqual([t.key for t in targets], ["npm_cache", "gradle_caches"])
        self.assertTrue(all(t.group == "Developer" and not t.default and t.auto_age_hours is None
                            for t in targets))
        self.assertEqual(cleanup.auto_targets(targets, admin=True), [])
        self.assertTrue(all(cleanup.is_safe_root(r, self.env) for t in targets for r in t.roots))


class Age(unittest.TestCase):
    def test_describe(self):
        d = projects.describe_age
        self.assertEqual([d(0), d(1), d(5), d(20), d(90), d(800)],
                         ["today", "yesterday", "5 days ago", "2 weeks ago", "3 months ago", "2 years ago"])
