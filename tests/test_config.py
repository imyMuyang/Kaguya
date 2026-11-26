import unittest

from kaguya.core import config as config_mod
from kaguya.core.config import Config


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        cfg = config_mod._coerce({})
        self.assertEqual(cfg.web.port, 47989)
        self.assertEqual(cfg.hotkey.keys, "ctrl+alt+b")
        self.assertEqual(cfg.dpi.target_percent, 100)
        self.assertEqual(cfg.privacy.method, "overlay")
        self.assertEqual(cfg.detect.ports, [47989, 47998, 48010])

    def test_coerce_valid(self):
        cfg = config_mod._coerce(
            {
                "web": {"port": 50000},
                "dpi": {"target_percent": 150, "restore": False},
                "privacy": {"method": "monitoroff"},
                "detect": {"ports": [1, 2]},
            }
        )
        self.assertEqual(cfg.web.port, 50000)
        self.assertEqual(cfg.dpi.target_percent, 150)
        self.assertFalse(cfg.dpi.restore)
        self.assertEqual(cfg.privacy.method, "monitoroff")
        self.assertEqual(cfg.detect.ports, [1, 2])

    def test_coerce_ignores_invalid(self):
        cfg = config_mod._coerce(
            {"dpi": {"target_percent": 123}, "privacy": {"method": "bogus"}}
        )
        self.assertEqual(cfg.dpi.target_percent, 100)
        self.assertEqual(cfg.privacy.method, "overlay")

    def test_dump_roundtrip_values(self):
        cfg = Config()
        cfg.dpi.target_percent = 200
        text = config_mod._dump(cfg)
        self.assertIn("target_percent = 200", text)
        self.assertIn("[web]", text)

    def test_watchdog_defaults_and_coerce(self):
        cfg = config_mod._coerce({})
        self.assertTrue(cfg.detect.watchdog)
        self.assertEqual(cfg.detect.grace_seconds, 5)
        cfg = config_mod._coerce(
            {"detect": {"watchdog": False, "grace_seconds": 9}}
        )
        self.assertFalse(cfg.detect.watchdog)
        self.assertEqual(cfg.detect.grace_seconds, 9)


if __name__ == "__main__":
    unittest.main()