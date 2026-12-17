import ctypes
import struct
import unittest

from trilogych import winstorage


class Layout(unittest.TestCase):
    def test_ata_pass_through_size(self):
        size = ctypes.sizeof(winstorage.ATA_PASS_THROUGH_EX)
        self.assertEqual(size, 48 if ctypes.sizeof(ctypes.c_void_p) == 8 else 40)

    def test_nvme_query(self):
        q = winstorage.nvme_query(50, 2, 2, 512)
        self.assertEqual(len(q), 8 + 40 + 512)
        self.assertEqual(struct.unpack_from("<II", q, 0), (50, 0))
        proto = struct.unpack_from("<10I", q, 8)
        self.assertEqual(proto[:6], (3, 2, 2, 0, 40, 512))

    def test_nvme_answer(self):
        buf = bytearray(8 + 40 + 512)
        struct.pack_into("<II", buf, 0, 48, 48)
        struct.pack_into("<10I", buf, 8, 3, 2, 2, 0, 40, 512, 0, 0, 0, 0)
        buf[48:52] = b"ABCD"
        self.assertEqual(winstorage.nvme_answer(bytes(buf))[:4], b"ABCD")
        struct.pack_into("<I", buf, 0, 0)
        self.assertIsNone(winstorage.nvme_answer(bytes(buf)))

    def test_smart_task_file(self):
        self.assertEqual(winstorage.smart_task(0xD0), bytes([0xD0, 1, 1, 0x4F, 0xC2, 0xA0, 0xB0, 0]))
        self.assertEqual(winstorage.task_file(count=1, command=0xEC), bytes([0, 1, 0, 0, 0, 0xA0, 0xEC, 0]))

    def test_parse_json_list(self):
        self.assertEqual(winstorage.parse_json_list('{"Number":0}'), [{"Number": 0}])
        self.assertEqual(winstorage.parse_json_list('noise\n[{"Number":0},{"Number":1}]'),
                         [{"Number": 0}, {"Number": 1}])
        self.assertEqual(winstorage.parse_json_list(""), [])


if __name__ == "__main__":
    unittest.main()
