"""v4.19.0 tests: Asset Studio, PBR material splitting, FX9 shaders, and Client Code/Formula Inspector."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image

import asset_recreator
import client_inspector
import datamine
import shader_recovery
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'engine'))
import material_registry

ROOT = Path(__file__).resolve().parents[1]


class TestAssetRecreator(unittest.TestCase):
    def test_classify_textures_and_models(self):
        self.assertEqual(asset_recreator.classify_texture('Data/ModelTextures/Hull_01.material.xnb'), 'Material Normal/Gloss Maps')
        self.assertEqual(asset_recreator.classify_texture('Data/ModelTextures/Ship_62_Vasa.xnb'), 'Ship & Model Textures')
        self.assertEqual(asset_recreator.classify_texture('Data/Fonts/MainFont.xnb'), 'Fonts (SpriteFont)')
        self.assertEqual(asset_recreator.classify_model('CommonData/Models/Ships/Ship_62_Vasa.xnb'), 'Ships')
        self.assertEqual(asset_recreator.classify_model('CommonData/Models/Ships/Ship_62_Vasa_ExternalHitbox.xnb'), 'Ship Hitbox Meshes')
        self.assertEqual(asset_recreator.classify_model('Data/Models/Characters/Sailor_1.xnb'), 'Characters & Wildlife')

    def test_split_material_channels_inverts_alpha_to_roughness(self):
        im = Image.new('RGBA', (4, 4), (128, 128, 255, 200))
        norm, rough, gloss = asset_recreator.split_material_channels(im)
        self.assertEqual(norm.mode, 'RGB')
        self.assertEqual(norm.getpixel((0, 0)), (128, 128, 255))
        self.assertEqual(rough.mode, 'L')
        self.assertEqual(rough.getpixel((0, 0)), 55)  # 255 - 200
        self.assertEqual(gloss.getpixel((0, 0)), 200)

    def test_export_standard_png_texture(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'sample.png'
            Image.new('RGBA', (8, 8), (10, 20, 30, 255)).save(src)
            out = Path(tmp) / 'out'
            res = asset_recreator.export_texture_png(src, out, relative='UI/sample.png')
            self.assertTrue(Path(res['png']).is_file())
            self.assertEqual(res['info']['Width'], 8)


class TestClientInspector(unittest.TestCase):
    def test_extract_formulas_empty_dir_graceful(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = client_inspector.extract_all_formulas(tmp)
            self.assertEqual(rep['format'], 'wosb-client-formulas-v1')
            self.assertGreaterEqual(len(rep['sections']), 7)
            md = client_inspector.formulas_to_markdown(rep)
            self.assertIn('Effective Armor Getter', md)
            self.assertIn('Large-Fire Escalation Threshold', md)
            self.assertIn('Whale Model Scale', md)

    def test_dotnet_pe_detection_rejects_non_pe(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'notpe.dll'
            p.write_bytes(b'hello world')
            self.assertFalse(client_inspector._is_dotnet_pe(p))

    def test_material_registry_resolution_and_datamine_sniff(self):
        reg = {
            'terrains': {'terrain15': {'tag': 'TERRAIN15', 'textures': ['IsleRock5', 'Grass1', 'IsleDirt']}},
            'sail_normals': {'sail2_main': 'sail_main'},
            'materials': {'sail2_main': {'shader_class': 'SailSloth'}},
        }
        t = material_registry.resolve_material_label('TERRAIN15', reg)
        self.assertEqual(t['kind'], 'terrain_blend')
        self.assertEqual(t['diffuse_stems'], ['islerock5', 'grass1', 'isledirt'])
        s = material_registry.resolve_material_label('Sail2_main', reg)
        self.assertEqual(s['normal_stems'], ['sail_main'])
        self.assertTrue(s['sail_normal_override'])
        sky = material_registry.resolve_material_label('sky_dl', reg)
        self.assertEqual(sky['kind'], 'procedural_sky')
        self.assertEqual(datamine._sniff('postinstall', b'#!/bin/sh\necho hi')[0], 'Shell script (by content)')
        self.assertIn('Build stamp', datamine._sniff('Microsoft.Xna.Framework.Visual.dll', b'16726377325664143215')[0])


class TestUIStudioSmoke(unittest.TestCase):
    def test_smoke_driver_builds_all_pages_including_studio_and_code(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'tests' / 'ui_smoke_driver.py'), str(ROOT)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + '\n' + proc.stderr)
        self.assertIn('Asset Studio', proc.stdout)
        self.assertIn('Code & Formulas', proc.stdout)
        self.assertIn('SMOKE OK', proc.stdout)


if __name__ == '__main__':
    unittest.main()
