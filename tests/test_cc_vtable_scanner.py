import struct
import unittest

from tools.research.cc_vtable_scanner import ORIL_BASE, scan_cc_vtables, scan_ec_dir


def _make_synthetic_avcam(num_vt_hits: int = 1, num_ec_hits: int = 1) -> bytes:
    buf = bytearray(0x2000)
    vt_a = [ORIL_BASE + 0x101 + i * 4 for i in range(8)]
    vt_b = [ORIL_BASE + 0x201 + i * 4 for i in range(24)]
    vt_b[5] = vt_b[4]
    vt_b[7] = vt_b[4]
    vt_b[21] = vt_b[4]
    vt_b[9] = vt_b[8]
    vt_b[19] = vt_b[3]
    vt_b[18] = vt_b[10]
    for h in range(num_vt_hits):
        base = 0x400 + h * 0x100
        struct.pack_into("<8I", buf, base, *vt_a)
        struct.pack_into("<24I", buf, base + 0x20, *vt_b)
    ec_pa = 0x035C6800
    ec_va = 0x60000000 + ec_pa
    ec_dir = [ec_va + i * 4 for i in range(16)]
    ec_dir[4] = 0
    ec_dir[5] = 0
    for h in range(num_ec_hits):
        base = 0x900 + h * 0x200
        struct.pack_into("<16I", buf, base, *ec_dir)
    return bytes(buf)


class CcVtableScannerTests(unittest.TestCase):
    def test_unique_hit_resolves_exact_addresses(self):
        data = _make_synthetic_avcam(1, 1)
        vt = scan_cc_vtables(data)
        self.assertEqual(vt["vtable_a_va"], ORIL_BASE + 0x400)
        self.assertEqual(vt["vtable_b_va"], ORIL_BASE + 0x420)
        ec = scan_ec_dir(data, 0x035C6800)
        self.assertEqual(ec["ec_dir_va"], ORIL_BASE + 0x900)

    def test_zero_hits_refuses_fail_closed(self):
        data = _make_synthetic_avcam(0, 0)
        with self.assertRaises(RuntimeError):
            scan_cc_vtables(data)
        with self.assertRaises(RuntimeError):
            scan_ec_dir(data, 0x035C6800)

    def test_ambiguous_hits_refuse_fail_closed(self):
        data = _make_synthetic_avcam(2, 2)
        with self.assertRaises(RuntimeError):
            scan_cc_vtables(data)
        with self.assertRaises(RuntimeError):
            scan_ec_dir(data, 0x035C6800)


if __name__ == "__main__":
    unittest.main()
