import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))

import extended_exporters
import shipyard

GAME_DIR = Path(r'C:\Games\World of Sea Battle\default\game')


class TestV4230ExtendedExporters(unittest.TestCase):
    def test_shipyard_groups_and_floating_tooltip(self):
        out = shipyard.render([
            {'name': 'Victory', 'rank': 1, 'cls': 'Battle', 'hp': 3740, 'speed': 7.1, 'mob': 66, 'armor': 8.0, 'crew': 204, 'hold': 25000},
            {'name': 'Leopard', 'rank': 5, 'cls': 'Fast', 'hp': 1600, 'speed': 10.2, 'mob': 95, 'armor': 3.0, 'crew': 100, 'hold': 12000},
            {'name': 'Al-Fatih', 'rank': 3, 'cls': 'Heavy', 'hp': 2800, 'speed': 7.8, 'mob': 70, 'armor': 6.5, 'crew': 160, 'hold': 20000},
            {'name': 'La Empresa', 'rank': 4, 'cls': 'Battle', 'hp': 2200, 'speed': 8.8, 'mob': 82, 'armor': 4.5, 'crew': 130, 'hold': 15000},
            {'name': 'Black Prince', 'rank': 6, 'cls': 'Battle', 'hp': 1300, 'speed': 8.9, 'mob': 88, 'armor': 3.2, 'crew': 90, 'hold': 10000},
        ], href=lambda s: f"ship/{s['name'].lower()}.html")
        self.assertIn('shipyard-tip.js', out)
        self.assertIn('<strong>IMPERIAL</strong>', out)
        ev = out.split('shipyardGame-event')[1].split('</section>')[0]
        self.assertIn('Leopard', ev)
        self.assertIn('Al-Fatih', ev)
        self.assertIn('La Empresa', ev)

    def test_audio_catalog_and_extended_export(self):
        if not GAME_DIR.is_dir():
            self.skipTest('Local WoSB game directory not installed')
        audio = extended_exporters.catalog_audio(GAME_DIR)
        self.assertGreaterEqual(audio['total_files'], 300)
        with tempfile.TemporaryDirectory() as td:
            rep = extended_exporters.export_extended_tables(GAME_DIR, td)
            self.assertEqual(rep['counts']['ArenaMaps.json'], 16)
            self.assertEqual(rep['counts']['ArenaUpgrades.json'], 11)
            self.assertEqual(rep['counts']['MapsForPassing.json'], 12)
            self.assertEqual(rep['counts']['InterestPoints.json'], 57)
            self.assertGreaterEqual(rep['counts']['Resources_resolved.json'], 80)
            self.assertTrue(Path(rep['summary_md']).is_file())


if __name__ == '__main__':
    unittest.main()
