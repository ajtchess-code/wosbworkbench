import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import patch_day_sync


class TestPatchDaySync(unittest.TestCase):
    def test_baseline_and_second_run_diff(self):
        fake_snap_1 = {
            'ships': {'1': {'id': 1, 'name': 'Sloop', 'hp': 500, 'speed': 10.0}},
            'cannons': {'1': {'id': 1, 'name': '6-pdr', 'penetration': 10}},
            'events': [],
        }
        fake_snap_2 = {
            'ships': {'1': {'id': 1, 'name': 'Sloop', 'hp': 550, 'speed': 10.5}},
            'cannons': {'1': {'id': 1, 'name': '6-pdr', 'penetration': 10}},
            'events': [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / 'sync'
            with mock.patch('patch_diff.snapshot_client', side_effect=[fake_snap_1, fake_snap_2]) as m_snap, \
                 mock.patch('extended_exporters.export_extended_tables', return_value={'counts': {'ArenaMaps.json': 16, 'AudioCatalog.json': 321}}):
                def write_snap(game_root, out_path=None):
                    val = fake_snap_1 if m_snap.call_count == 1 else fake_snap_2
                    if out_path:
                        Path(out_path).write_text(json.dumps(val), encoding='utf-8')
                    return val
                m_snap.side_effect = write_snap

                r1 = patch_day_sync.run_patch_day_sync(tmp, None, out_dir)
                self.assertTrue(Path(r1['report_markdown']).exists())
                self.assertTrue(r1['snapshot_diff'].get('baseline_created'))

                # Force distinct timestamp for second run
                with mock.patch('patch_day_sync._utc_stamp', return_value='20991231-235959'):
                    r2 = patch_day_sync.run_patch_day_sync(tmp, None, out_dir)
                self.assertIsNotNone(r2['previous_snapshot'])
                self.assertTrue(Path(r2['report_markdown']).exists())
                self.assertTrue((out_dir / 'patch-sync-latest.json').exists())


if __name__ == '__main__':
    unittest.main()
