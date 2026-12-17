import struct
import unittest
from pathlib import Path

ICO = Path(__file__).resolve().parent.parent / "assets" / "trilogymd.ico"


class IconFile(unittest.TestCase):
    def test_ico_uses_bmp_entries(self):
        data = ICO.read_bytes()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for i in range(count):
            w, h, _, _, _, _, size, off = struct.unpack("<BBBBHHII", data[6 + 16 * i:22 + 16 * i])
            self.assertNotEqual(data[off:off + 4], b"\x89PNG", "PNG entry in .ico")
            self.assertEqual(struct.unpack("<I", data[off:off + 4])[0], 40)  # BITMAPINFOHEADER
            sizes.add(w or 256)
        self.assertTrue({16, 32, 48, 256} <= sizes)
