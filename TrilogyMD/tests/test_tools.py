import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from trilogymd import tools
from trilogymd.tools import EXE


class Parsing(unittest.TestCase):
    def test_sums_file(self):
        text = "aa" * 32 + "  yt-dlp\n" + "bb" * 32 + "  yt-dlp.exe\n" + "cc" * 32 + "  yt-dlp_x86.exe\n"
        self.assertEqual(tools.parse_sums(text, "yt-dlp.exe"), "bb" * 32)
        self.assertEqual(tools.parse_sums(text, "yt-dlp"), "aa" * 32)
        self.assertIsNone(tools.parse_sums(text, "other.zip"))

    def test_powershell_listing(self):
        text = "\nAlgorithm : SHA256\nHash      : " + "AB" * 32 + "\nPath      : C:\\a\\deno.zip\n"
        self.assertEqual(tools.parse_sums(text, "deno-x86_64-pc-windows-msvc.zip"), "ab" * 32)

    def test_versions(self):
        self.assertEqual(tools.parse_version("ffmpeg", "ffmpeg version 7.1 Copyright"), "7.1")
        self.assertEqual(tools.parse_version("ffmpeg", "ffmpeg version N-118512-g1b2c3d4e5-20251201 Copyright"),
                         "build 20251201")
        self.assertEqual(tools.parse_version("deno", "deno 2.5.6 (stable, release)\nv8 14"), "2.5.6")
        self.assertEqual(tools.parse_version("yt-dlp", "2026.12.12\n"), "2026.12.12")
        self.assertIsNone(tools.parse_version("ffmpeg", ""))


def fake_get(payload: bytes):
    def get(url, dest, progress=None, cancelled=lambda: False):
        Path(dest).write_bytes(payload)
        if progress:
            progress(len(payload), len(payload))
        return hashlib.sha256(payload).hexdigest()
    return get


class Install(unittest.TestCase):
    def test_single_file(self):
        payload = b"MZ fake exe"
        sums = hashlib.sha256(payload).hexdigest() + "  yt-dlp.exe\n"
        with tempfile.TemporaryDirectory() as d:
            out = tools.install(tools.TOOLS["yt-dlp"], folder=Path(d), fetch=lambda u: sums, get=fake_get(payload))
            self.assertEqual(out, [Path(d) / ("yt-dlp" + EXE)])
            self.assertEqual(out[0].read_bytes(), payload)
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["yt-dlp" + EXE])

    def test_zip_takes_only_the_programs(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
                z.writestr(f"ffmpeg-master-latest-win64-gpl/bin/{name}", name.encode())
            z.writestr("ffmpeg-master-latest-win64-gpl/LICENSE.txt", b"gpl")
        payload = buf.getvalue()
        sums = hashlib.sha256(payload).hexdigest() + "  ffmpeg-master-latest-win64-gpl.zip\n"
        with tempfile.TemporaryDirectory() as d:
            out = tools.install(tools.TOOLS["ffmpeg"], folder=Path(d), fetch=lambda u: sums, get=fake_get(payload))
            self.assertEqual(sorted(p.name for p in out), ["ffmpeg.exe", "ffprobe.exe"])
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["ffmpeg.exe", "ffprobe.exe"])

    def test_bad_checksum_keeps_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(tools.DownloadError):
                tools.install(tools.TOOLS["yt-dlp"], folder=Path(d), fetch=lambda u: "00" * 32 + "  yt-dlp.exe",
                              get=fake_get(b"tampered"))
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_locate_prefers_own_copy(self):
        with tempfile.TemporaryDirectory() as d:
            own = Path(d) / ("ffmpeg" + EXE)
            own.write_bytes(b"")
            self.assertEqual(tools.locate("ffmpeg", Path(d)), own)
            self.assertIsNone(tools.locate("surely-not-a-real-tool-xyz", Path(d)))
