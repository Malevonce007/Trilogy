import ctypes
import sys
import unittest


@unittest.skipUnless(sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8, "64-bit Windows only")
class StructSizes(unittest.TestCase):
    def test_sizes_match_the_windows_headers(self):
        from trilogy import tray
        self.assertEqual(ctypes.sizeof(tray.NOTIFYICONDATAW), 976)
        self.assertEqual(ctypes.sizeof(tray.WNDCLASSEXW), 80)
