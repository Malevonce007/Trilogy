import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from trilogy import cleanup
from trilogy.cleanup import Target

OLD = time.time() - 3 * 86400


def put(path: Path, size=100, old=True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if old:
        os.utime(path, (OLD, OLD))
    return path


def link_or_skip(test, src, dst, is_dir=False):
    try:
        os.symlink(src, dst, target_is_directory=is_dir)
    except (OSError, NotImplementedError):
        test.skipTest("symlinks not allowed here")


class FakeBin:
    def __init__(self, size=1000, count=3):
        self.size, self.count, self.emptied = size, count, False

    def recycle_bin_info(self):
        return self.size, self.count

    def empty_recycle_bin(self):
        self.emptied = True
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.junk = self.base / "junk"
        self.keep = self.base / "keep"
        self.junk.mkdir()
        self.keep.mkdir()
        self.doc = put(self.keep / "important.docx")

    def tearDown(self):
        self._tmp.cleanup()

    def target(self, **kw):
        args = dict(key="t", name="Test", group="System", roots=[self.junk])
        args.update(kw)
        return Target(**args)


class Scan(Base):
    def test_age_filter(self):
        put(self.junk / "old.tmp", 200)
        put(self.junk / "new.tmp", 300, old=False)
        r = cleanup.scan_folder(self.target(min_age_hours=24))
        self.assertEqual([f.path.name for f in r.files], ["old.tmp"])
        self.assertEqual(r.size, 200)

    def test_recursive(self):
        put(self.junk / "a.tmp", old=False)
        put(self.junk / "x" / "b.tmp")
        self.assertEqual(cleanup.scan_folder(self.target()).count, 2)

    def test_patterns_non_recursive(self):
        put(self.junk / "thumbcache_32.db")
        put(self.junk / "iconcache_32.db")
        put(self.junk / "sub" / "thumbcache_96.db")
        r = cleanup.scan_folder(self.target(patterns=("thumbcache_*.db",), recursive=False))
        self.assertEqual([f.path.name for f in r.files], ["thumbcache_32.db"])

    def test_symlinked_dir_not_followed(self):
        link_or_skip(self, self.keep, self.junk / "link", is_dir=True)
        put(self.junk / "a.tmp")
        self.assertEqual([f.path.name for f in cleanup.scan_folder(self.target()).files], ["a.tmp"])

    def test_symlinked_file_ignored(self):
        link_or_skip(self, self.doc, self.junk / "link.docx")
        self.assertEqual(cleanup.scan_folder(self.target()).files, [])

    def test_overlapping_roots_counted_once(self):
        put(self.junk / "sub" / "a.tmp", 50)
        r = cleanup.scan_folder(self.target(roots=[self.junk, self.junk / "sub"]))
        self.assertEqual((r.count, r.size), (1, 50))

    def test_recycle_bin(self):
        [r] = cleanup.scan([Target("recycle_bin", "Recycle Bin", "System", kind="recycle_bin")],
                           recycle_api=FakeBin(5000, 7))
        self.assertEqual((r.size, r.count), (5000, 7))


class SafeRoot(Base):
    def env(self):
        return {
            "USERPROFILE": str(self.base / "Users" / "max"),
            "SystemRoot": str(self.base / "Windows"),
            "LOCALAPPDATA": str(self.base / "Users" / "max" / "AppData" / "Local"),
            "APPDATA": str(self.base / "Users" / "max" / "AppData" / "Roaming"),
        }

    def test_rules(self):
        env = self.env()
        for bad in ("/", "/tmp", env["USERPROFILE"], env["SystemRoot"], env["LOCALAPPDATA"],
                    env["APPDATA"], self.base / "Users", self.base / "Users" / "max" / "AppData"):
            self.assertFalse(cleanup.is_safe_root(bad, env), bad)
        self.assertTrue(cleanup.is_safe_root(Path(env["LOCALAPPDATA"]) / "Temp", env))
        self.assertTrue(cleanup.is_safe_root(Path(env["SystemRoot"]) / "Temp", env))

    def test_unsafe_root_not_scanned(self):
        r = cleanup.scan_folder(self.target(roots=[self.keep]), env={"USERPROFILE": str(self.keep)})
        self.assertEqual(r.files, [])
        self.assertTrue(r.errors)

    def test_is_within(self):
        self.assertTrue(cleanup.is_within(self.junk / "a" / "b", self.junk))
        self.assertFalse(cleanup.is_within(self.junk, self.junk))
        self.assertFalse(cleanup.is_within(self.doc, self.junk))


class Clean(Base):
    def test_deletes_files_and_empty_dirs_keeps_root(self):
        put(self.junk / "a.tmp", 10)
        put(self.junk / "x" / "y" / "b.tmp", 20)
        rep = cleanup.clean(cleanup.scan([self.target()]))
        self.assertEqual((rep.deleted, rep.freed, rep.dirs_removed), (2, 30, 2))
        self.assertTrue(self.junk.is_dir())
        self.assertEqual(list(self.junk.iterdir()), [])
        self.assertTrue(self.doc.exists())

    def test_locked_file_skipped(self):
        put(self.junk / "locked.tmp")
        put(self.junk / "free.tmp")
        results = cleanup.scan([self.target()])
        real = os.remove

        def fake(p):
            if str(p).endswith("locked.tmp"):
                raise PermissionError("in use")
            real(p)

        with mock.patch("trilogy.cleanup.os.remove", side_effect=fake), \
                mock.patch("trilogy.cleanup.os.chmod"):
            rep = cleanup.clean(results)
        self.assertEqual(rep.deleted, 1)
        self.assertEqual(rep.skipped[0][1], "in use or access denied")
        self.assertTrue((self.junk / "locked.tmp").exists())

    def test_file_swapped_for_link_after_scan(self):
        f = put(self.junk / "a.tmp")
        results = cleanup.scan([self.target()])
        f.unlink()
        link_or_skip(self, self.doc, f)
        self.assertEqual(cleanup.clean(results).deleted, 0)
        self.assertTrue(self.doc.exists())

    def test_tampered_result_outside_root_refused(self):
        results = cleanup.scan([self.target()])
        results[0].files.append(cleanup.Found(self.doc, 100, self.junk))
        rep = cleanup.clean(results)
        self.assertEqual(rep.deleted, 0)
        self.assertTrue(self.doc.exists())
        self.assertEqual(rep.skipped[0][1], "outside allowed folder")

    def test_vanished_file_ignored(self):
        f = put(self.junk / "a.tmp")
        results = cleanup.scan([self.target()])
        f.unlink()
        rep = cleanup.clean(results)
        self.assertEqual((rep.deleted, rep.skipped), (0, []))

    def test_recycle_bin(self):
        b = FakeBin(2048, 2)
        t = Target("recycle_bin", "Recycle Bin", "System", kind="recycle_bin")
        rep = cleanup.clean(cleanup.scan([t], recycle_api=b), recycle_api=b)
        self.assertTrue(b.emptied and rep.recycle_bin)
        self.assertEqual(rep.freed, 2048)

    def test_empty_recycle_bin_left_alone(self):
        b = FakeBin(0, 0)
        t = Target("recycle_bin", "Recycle Bin", "System", kind="recycle_bin")
        cleanup.clean(cleanup.scan([t], recycle_api=b), recycle_api=b)
        self.assertFalse(b.emptied)

    def test_progress(self):
        for i in range(5):
            put(self.junk / f"{i}.tmp")
        seen = []
        cleanup.clean(cleanup.scan([self.target()]), progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(seen[-1], (5, 5))


class Targets(Base):
    def make_env(self):
        users = self.base / "Users" / "max"
        local, roaming = users / "AppData" / "Local", users / "AppData" / "Roaming"
        win = self.base / "Windows"
        for d in (local / "Temp", win / "Temp", local / "CrashDumps",
                  local / "Google" / "Chrome" / "User Data" / "Default" / "Cache",
                  local / "Google" / "Chrome" / "User Data" / "Default" / "Network",
                  local / "Google" / "Chrome" / "User Data" / "Profile 1" / "Code Cache",
                  local / "Google" / "Chrome" / "User Data" / "System Profile" / "Cache",
                  local / "Google" / "Chrome" / "User Data" / "GrShaderCache",
                  local / "Mozilla" / "Firefox" / "Profiles" / "ab.default" / "cache2",
                  local / "NVIDIA" / "DXCache",
                  roaming / "discord" / "Cache"):
            d.mkdir(parents=True)
        return {"USERPROFILE": str(users), "LOCALAPPDATA": str(local), "APPDATA": str(roaming),
                "TEMP": str(local / "Temp"), "SystemRoot": str(win),
                "ProgramData": str(self.base / "ProgramData")}, local

    def test_only_existing_targets(self):
        env, local = self.make_env()
        t = {x.key: x for x in cleanup.build_targets(env)}
        self.assertEqual(set(t), {"temp", "win_temp", "recycle_bin", "crash_dumps", "shader_cache",
                                  "chrome", "firefox", "discord"})
        ud = local / "Google" / "Chrome" / "User Data"
        self.assertEqual(t["chrome"].roots, [ud / "GrShaderCache", ud / "Default" / "Cache",
                                             ud / "Profile 1" / "Code Cache"])
        self.assertTrue(t["win_temp"].admin)
        self.assertFalse(t["chrome"].default)
        self.assertEqual(t["temp"].min_age_hours, 24)

    def test_all_roots_are_safe(self):
        env, _ = self.make_env()
        for t in cleanup.build_targets(env):
            for r in t.roots:
                self.assertTrue(cleanup.is_safe_root(r, env), r)
