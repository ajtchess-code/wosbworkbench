# WoSB Workbench 4.19.0

- **New Asset Studio** (Textures & Materials, Shaders FX9/ASM, 3D Models & GLB, and Recreate Locally):
  - Live texture browser & preview over all installed `.xnb` textures (including `SpriteFont` atlases and all 411 `*.material.xnb` normal/gloss maps) with channel switcher (RGBA, RGB, Alpha, Normal RGB, Roughness) and automatic PBR `*_normal.png` + `*_roughness.png` export.
  - Full Direct3D 9 FX9 shader viewer powered by `engine/xnb_shaders.py`: browse all game shaders, inspect parameters/samplers, techniques/passes/render states, and search CTAB-annotated SM 2.0/3.0 assembly.
  - 3D Model & Textured GLB 2.0 exporter: inspect meshes, true vertex normals, hardpoints, skeletal `SkinningData` animation clips, and linked diffuse + normal maps; export self-contained textured GLBs and OBJ+PNG bundles.
  - One-click **Recreate Game Assets Locally** packager exporting textures, split PBR maps, decoded shaders, textured GLBs, `_lzcommon.wosb` JSON data tables, localization, audio, and extracted formulas.
- **New Code & Formulas Inspector**:
  - Zero-dependency `.NET` class/method browser & annotated IL disassembler for `Common.dll` and `TheraEngine.dll` (with decrypted strings and side-by-side ILSpy C# view when available).
  - One-click verified client formula extractor (hull damage/sinking, effective armor, sail penetration, large/minor fires, hitboxes & hit mesh, boarding, sailing/wind, open-world mines & Personal Island Estate factories, whales, world-to-map transform, and enums) plus a built-in Quick Formula Calculator.
- **Reorganized Navigation & Synced Viewers**:
  - Scrollable 6-group sidebar (`HOME`, `ASSETS & RECREATION`, `CODE & FORMULAS`, `WIKI & CATALOG`, `DATAMINING & NETWORK`, `SETTINGS`), quick-launch bar on Overview, and categorized 4-section Datamining Hub.
  - Synced upgraded `CommonWorldShader.xnb`-matched 3D ship/item shaders, World Map Points of Interest layer, and all wiki simulator/worker fixes into `viewer/`.
