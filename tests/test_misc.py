import ctypes
import unittest

from kaguya.core import detect
from kaguya.winapi import hotkey


class HotkeyParseTest(unittest.TestCase):
    def test_ctrl_alt_b(self):
        self.assertEqual(hotkey.parse_keys("ctrl+alt+b"), (0x0003, ord("B")))

    def test_function_key(self):
        mods, vk = hotkey.parse_keys("ctrl+f5")
        self.assertEqual(vk, 0x74)
        self.assertEqual(mods, 0x0002)

    def test_invalid(self):
        self.assertIsNone(hotkey.parse_keys("ctrl+"))
        self.assertIsNone(hotkey.parse_keys(""))


class DetectTest(unittest.TestCase):
    def test_local_port(self):
        raw = (48010 & 0xFF) << 8 | ((48010 >> 8) & 0xFF)
        self.assertEqual(detect._local_port(raw), 48010)

    def test_rows_from_buffer_multiple_entries(self):
        """The variable-length TCP table must yield every row, not just index 0."""
        buf = ctypes.create_string_buffer(
            ctypes.sizeof(detect._MIB_TCPTABLE_OWNER_PID)
            + 3 * ctypes.sizeof(detect._MIB_TCPROW_OWNER_PID)
        )
        table = ctypes.cast(buf, ctypes.POINTER(detect._MIB_TCPTABLE_OWNER_PID)).contents
        table.dwNumEntries = 3
        ports = (47989, 48010, 9999)
        rows = ctypes.cast(
            ctypes.addressof(table.table), ctypes.POINTER(detect._MIB_TCPROW_OWNER_PID)
        )
        for i, port in enumerate(ports):
            rows[i].dwLocalPort = ((port & 0xFF) << 8) | ((port >> 8) & 0xFF)
        parsed = detect._rows_from_buffer(buf)
        self.assertEqual(
            [detect._local_port(row.dwLocalPort) for row in parsed], list(ports)
        )


if __name__ == "__main__":
    unittest.main()