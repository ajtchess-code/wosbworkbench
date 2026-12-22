"""Unit tests for v4.22.0 Patch Diff & Media Browser."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import patch_diff


class PatchDiffTests(unittest.TestCase):
    def test_diff_snapshots_detects_added_removed_and_balance_changes(self):
        old_snap = {
            'generated_utc': '2026-11-24T00:00:00+00:00',
            'counts': {'ships': 2, 'cannons': 1},
            'ships': {
                '1': {'id': 1, 'name': 'Sloop', 'rank': 7, 'hp': 500, 'armor': 3.0, 'speed': 8.0, 'mobility': 100, 'crew': 32, 'cargo': 4500},
                '2': {'id': 2, 'name': 'OldShip', 'rank': 6, 'hp': 900, 'armor': 2.0, 'speed': 9.0, 'mobility': 90, 'crew': 60, 'cargo': 8000},
            },
            'cannons': {
                '10': {'id': 10, 'name': '16-pdr Cannon', 'penetration': 16, 'range': 130, 'reload': 14.5, 'scatter': 10.5, 'price': 200},
            },
            'events': [],
        }
        new_snap = {
            'generated_utc': '2026-12-22T00:00:00+00:00',
            'counts': {'ships': 2, 'cannons': 1},
            'ships': {
                '1': {'id': 1, 'name': 'Sloop', 'rank': 7, 'hp': 550, 'armor': 3.0, 'speed': 8.2, 'mobility': 100, 'crew': 32, 'cargo': 4500},
                '90': {'id': 90, 'name': 'La Empresa', 'rank': 4, 'hp': 2680, 'armor': 5.4, 'speed': 7.3, 'mobility': 65, 'crew': 154, 'cargo': 22500},
            },
            'cannons': {
                '10': {'id': 10, 'name': '16-pdr Cannon', 'penetration': 17, 'range': 130, 'reload': 14.0, 'scatter': 10.5, 'price': 200},
            },
            'events': [{'id': 'newyear_2026', 'start': '2026-12-21', 'days': 14}],
        }

        diff = patch_diff.diff_snapshots(old_snap, new_snap)
        self.assertEqual([s['name'] for s in diff['ships']['added']], ['La Empresa'])
        self.assertEqual([s['name'] for s in diff['ships']['removed']], ['OldShip'])
        self.assertEqual(len(diff['ships']['changed']), 1)
        self.assertEqual(diff['ships']['changed'][0]['changes']['hp'], {'old': 500, 'new': 550})
        self.assertEqual(len(diff['cannons']['changed']), 1)

        md = patch_diff.format_diff_markdown(diff)
        self.assertIn('La Empresa', md)
        self.assertIn('OldShip', md)
        self.assertIn('500 -> **550**', md)

    def test_diff_client_vs_wiki_flags_missing_and_drifts(self):
        with tempfile.TemporaryDirectory() as td:
            wiki = Path(td) / 'wiki'
            (wiki / 'data').mkdir(parents=True)
            (wiki / 'data' / 'ships.json').write_text(json.dumps([
                {'n': 'Victory', 'hp': 3700, 'armor': 8.0, 'speed': 7.1, 'mob': 66, 'crew': 204, 'cargo': 25000, 'rank': 1},
            ]), encoding='utf-8')

            fake_snap = {
                'counts': {'ships': 2},
                'ships': {
                    '31': {'id': 31, 'name': 'Victory', 'hp': 3740, 'armor': 8.0, 'speed': 7.1, 'mobility': 66, 'crew': 204, 'cargo': 25000, 'rank': 1},
                    '90': {'id': 90, 'name': 'La Empresa', 'hp': 2680, 'armor': 5.4, 'speed': 7.3, 'mobility': 65, 'crew': 154, 'cargo': 22500, 'rank': 4},
                },
            }
            orig = patch_diff.snapshot_client
            try:
                patch_diff.snapshot_client = lambda _r: fake_snap
                diff = patch_diff.diff_client_vs_wiki(td, wiki)
            finally:
                patch_diff.snapshot_client = orig

            self.assertEqual([s['name'] for s in diff['missing_in_wiki']], ['La Empresa'])
            self.assertEqual(len(diff['stat_drifts']), 1)
            self.assertEqual(diff['stat_drifts'][0]['changes']['hp'], {'wiki': 3700, 'client': 3740})
            md = patch_diff.format_diff_markdown(diff)
            self.assertIn('Ships Missing From Wiki', md)
            self.assertIn('Ship Stat Drifts', md)


if __name__ == '__main__':
    unittest.main()
