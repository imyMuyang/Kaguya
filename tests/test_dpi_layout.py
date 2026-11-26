import ctypes
import unittest

from kaguya.winapi import dpi


class DpiLayoutTest(unittest.TestCase):
    def test_get_struct_size(self):
        self.assertEqual(ctypes.sizeof(dpi.DISPLAYCONFIG_SOURCE_DPI_SCALE_GET), 0x20)

    def test_set_struct_size(self):
        self.assertEqual(ctypes.sizeof(dpi.DISPLAYCONFIG_SOURCE_DPI_SCALE_SET), 0x18)

    def test_header_size(self):
        self.assertEqual(ctypes.sizeof(dpi.DISPLAYCONFIG_DEVICE_INFO_HEADER), 0x14)

    def test_assert_layouts_ok(self):
        dpi._assert_layouts()  # must not raise

    def test_recommended_index(self):
        self.assertEqual(dpi._recommended_index(0), 0)
        self.assertEqual(dpi._recommended_index(-3), 3)
        with self.assertRaises(dpi.DpiError):
            dpi._recommended_index(999)


if __name__ == "__main__":
    unittest.main()