import json
import subprocess
import sys
import unittest
from pathlib import Path

import hud_diff


class PanelTests(unittest.TestCase):
    def test_shift(self):
        p = subprocess.run([sys.executable, 'hud_diff.py', 'examples/base.png', 'examples/shift.png',
                            '--layout', 'examples/shift.json', '--fail-on-flags'],
                           cwd=Path(__file__).parent, text=True, capture_output=True)
        self.assertEqual(p.returncode, 1, p.stderr)
        result = json.loads(p.stdout)
        self.assertIn('Outside safe area: resume', result['flags'])
        self.assertGreater(result['difference']['perceptual_pixels'], 0)

    def test_contact(self):
        flags = []
        hud_diff.inspect_layout({'text': {'a':[0,0,10,10], 'b':[10,0,10,10]}}, (20,10), flags)
        self.assertFalse(flags)
        hud_diff.inspect_layout({'text': {'a':[0,0,11,10], 'b':[10,0,10,10]}}, (20,10), flags)
        self.assertTrue(flags)

    def test_outside_image(self):
        with self.assertRaises(ValueError):
            hud_diff.rect([15,2,6,3], 20, 20)
