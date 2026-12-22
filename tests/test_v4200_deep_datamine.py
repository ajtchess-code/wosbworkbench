"""Unit tests for v4.20.0 Deep Wiki Dataminer (deep_datamine.py & CodeFormulasView Tab 4)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import deep_datamine


class DeepDatamineUnitTests(unittest.TestCase):
    def test_entity_resolver_1based_and_lang(self):
        tables = {
            'Resources_j': [{'ID': 'res_1'}, {'ID': 'res_2'}],
            'CannonBalls_j': [{'ID': 'cball_1'}],
            'PowderKegs_j': [{'ID': 'pkeg_1'}],
            'WorldPorts_j': [{'Name': 'Port0'}],
        }
        en = {
            'res_1_name': 'Wood',
            'res_2_name': 'Rum',
            'cball_1_name': 'Round Shot',
            'pkeg_1_name': 'Small Gunpowder Barrels',
            'nport_0': 'Freebooters Bay',
        }
        r = deep_datamine.EntityResolver(tables, en)
        self.assertEqual(r.resource(1), 'Wood')
        self.assertEqual(r.resource(2), 'Rum')
        self.assertEqual(r.ammo(1), 'Round Shot')
        self.assertEqual(r.powder_keg(1), 'Small Gunpowder Barrels')
        self.assertEqual(r.port(0), 'Freebooters Bay')

    def test_loot_body_deduplicates_claimed_chances(self):
        tables = {
            'Resources_j': [{'ID': f'res_{i}'} for i in range(1, 20)],
            'CannonBalls_j': [{'ID': f'cball_{i}'} for i in range(1, 22)],
        }
        en = {'cball_5_name': 'Heavy Shots', 'res_15_name': 'Escudo', 'cball_21_name': 'Snowball Shot'}
        r = deep_datamine.EntityResolver(tables, en)
        body = '''
            if (num < (num2 += 56f)) { result.Ammo.Exs(5, Rand.RangeInt(90, 176)); }
            else if (num < (num2 += 3.5f)) { result.Resources.Exs(15, 10); }
            result.Ammo.Exs(21, Rand.RangeInt(150, 301));
        '''
        drops = deep_datamine._resolve_loot_body(body, r)
        # Heavy Shots & Escudo appear once with exact %; Snowball Shot appears once as base/roll
        by_name = {}
        for d in drops:
            by_name.setdefault(d['name'], []).append(d)
        self.assertEqual(len(by_name['Heavy Shots']), 1)
        self.assertEqual(by_name['Heavy Shots'][0]['chance'], '56%')
        self.assertEqual(by_name['Heavy Shots'][0]['detail'], 'Rand.RangeInt(90, 176)')
        self.assertEqual(len(by_name['Escudo']), 1)
        self.assertEqual(by_name['Escudo'][0]['chance'], '3.5%')
        self.assertEqual(len(by_name['Snowball Shot']), 1)

    def test_dictionary_tuple_extraction_and_constants(self):
        with tempfile.TemporaryDirectory() as tmp:
            dec = Path(tmp) / 'Common' / 'Game'
            dec.mkdir(parents=True)
            (dec / 'WeatherEngine.cs').write_text('''
namespace Common.Game;
public class WeatherEngine {
    public const float StormAreaExternalRadius = 5092.734f;
    public static readonly Dictionary<OceanStateEnum, (float wavesHeight, float wavesSpeed)> SeaStates = new Dictionary<OceanStateEnum, (float, float)>
    {
        [OceanStateEnum.Calm] = (0.3f, 2.184f),
        [OceanStateEnum.Storm] = (1.1f, 2.352f)
    };
}
''', encoding='utf-8')
            game_dir = Path(tmp) / 'game'
            game_dir.mkdir()
            mech = deep_datamine.mine_shared_mechanics(Path(tmp), game_dir)
            self.assertEqual(mech['constants_count'], 1)
            self.assertEqual(mech['dictionaries_count'], 1)
            entries = mech['lookup_dictionaries'][0]['entries']
            self.assertEqual(entries['OceanStateEnum.Calm'], '(0.3f, 2.184f)')
            self.assertEqual(entries['OceanStateEnum.Storm'], '(1.1f, 2.352f)')

    def test_mine_lzcommon_tables_bonuses_and_ranks(self):
        tables = {
            'RangInfo_j': [{'Xp': 140}, {'Xp': 240}],
            'ShipDesingElements_j': [
                {'Name': 'd1', 'Category': 'Sail', 'InShop': True, 'BonusEffectType': 'Speed', 'BonusEffectValue': 2},
                {'Name': 'd2', 'Category': 'Sail', 'InShop': False, 'BonusEffectType': 'None', 'BonusEffectValue': 0},
            ],
            'PowderKegs_j': [
                {'ID': 'pkeg_1', 'Mass': 200, 'Damage': 125, 'TriggerRadius': 4, 'DamageRadius': 8, 'KegsCount': 4, 'ReloadSec': 25, 'CrewUsage': 0, 'ShopGold': 30, 'ShopVuduSkull': 0, 'ShopWarMarks': 0, 'IsRare': False},
                {'ID': 'removed', 'Mass': 0},
            ],
        }
        en = {'d1_name': 'Royal Sail', 'pkeg_1_name': 'Small Gunpowder Barrels'}
        r = deep_datamine.EntityResolver(tables, en)
        res = deep_datamine.mine_lzcommon_tables(r)
        self.assertEqual(res['ranks'][-1]['cumulative_xp'], 380)
        self.assertEqual(len(res['ship_designs_with_bonuses']), 1)
        self.assertEqual(res['ship_designs_with_bonuses'][0]['name'], 'Royal Sail')
        self.assertEqual(len(res['powder_kegs']), 1)

    def test_code_formulas_view_mounts_deep_tab_under_fake_tk(self):
        import tests.fake_tk as fake_tk
        saved = {k: sys.modules.get(k) for k in ('tkinter', 'tkinter.ttk', 'tkinter.filedialog', 'tkinter.messagebox')}
        try:
            fake_tk.install()
            import importlib
            import tkinter as tk
            import studio_views
            importlib.reload(studio_views)

            class DummyApp:
                def __init__(self):
                    self.root = tk.Tk()
                def _heading(self, *a, **k): pass
                def _known_installs(self): return []
                def _notice(self, *a, **k): pass
                def _status(self, *a, **k): pass
                def _run_async(self, *a, **k): pass
                def _dm_decompile(self): pass

            colors = {'PANEL': '#111', 'TEXT': '#eee', 'TEXT_SELECT': '#333'}
            view = studio_views.CodeFormulasView(DummyApp(), tk.Frame(), colors)
            self.assertTrue(hasattr(view, 'tab_deep'))
            self.assertTrue(hasattr(view, 'deep_tree'))
            self.assertTrue(hasattr(view, 'deep_filter_var'))
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_v4210_multilingual_glossaries_and_media_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / 'game'
            loc = game / 'CommonData' / 'Localization'
            loc.mkdir(parents=True)
            (loc / 'en-US.lang').write_text('ship_31_name Victory\nport_1_name Tortuga\n', encoding='utf-8')
            (loc / 'ru-RU.lang').write_text('ship_31_name Виктори\nport_1_name Тортуга\n', encoding='utf-8')
            (game / 'Data' / 'Sounds').mkdir(parents=True)
            (game / 'Data' / 'Sounds' / 'cannon.wav').write_bytes(b'RIFF0000')
            (game / 'Data' / 'Shaders').mkdir(parents=True)
            (game / 'Data' / 'Shaders' / 'water.xnb').write_bytes(b'XNBw')
            (game / 'Data' / 'Video').mkdir(parents=True)
            (game / 'Data' / 'Video' / 'intro.ogv').write_bytes(b'OggS')

            out = Path(td) / 'out'
            gl = deep_datamine.extract_multilingual_glossaries(game, out)
            self.assertEqual(gl['languages_count'], 1)
            self.assertEqual(gl['glossaries']['ru']['Victory'], 'Виктори')
            self.assertTrue((out / 'Localization-Glossaries.json').is_file())

            inv = deep_datamine.inventory_client_media(game, out)
            self.assertEqual(inv['sounds_count'], 1)
            self.assertEqual(inv['shaders_count'], 1)
            self.assertEqual(inv['videos_count'], 1)
            exp = deep_datamine.export_client_audio(game, Path(td) / 'audio')
            self.assertEqual(exp['exported'], 1)


if __name__ == '__main__':
    unittest.main()
