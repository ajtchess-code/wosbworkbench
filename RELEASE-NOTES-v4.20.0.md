# WoSB Workbench v4.20.0 — Deep Static Client Dataminer & Wiki Dossiers

- **New `deep_datamine.py` static datamining engine** (100% read-only on local client files):
  - **Sea Loot & Drop Tables (`WosbLoot.cs` + `InterestPoints_j` + `ArenaUpgrades_j`):** Extracts all 16 sea drop generators with spawn weights, interaction types, calendar conditions, and English-resolved item/ammo/keg probabilities, plus all 57 POI research rewards and 11 Arena upgrade rolls.
  - **Shared Client-Server Mechanics Miner (`Common.dll`):** Mines 370+ named gameplay constants, static lookup dictionaries (`SeaStates`, `WindPower`, `SkydomeStates`, `TowerDesription`), and numeric switch tables (port development XP, shallow-water multipliers, design pricing tiers, drop timers) with exact `file:line` citations.
  - **Under-Used `_lzcommon.wosb` Tables Cross-Reference:** Resolves English names across Captain Ranks (`RangInfo`), Achievements, Port Level Bonuses, Guild Bonuses & Titles, Powder Kegs, Arena Maps, PvE Missions & Waves, Environment Decor, Wind Roses, and all 35 Ship Designs that grant gameplay stat bonuses.
  - **Enums & Static Client-Server State Contract:** Categorizes all 232+ `Common.dll` enums and 553 `IMPSerializable` client-server DTO/packet classes by gameplay subsystem.
- **New `Deep Wiki Dataminer` tab** inside `Code & Formulas` (and quick-launch card in `Datamining Hub`) with 1-click Wiki Research Pack export (`Research/DeepDatamine/*.md` & `*.json`) and live dossier search/filtering.
- **Updated `datamine.py` & `asset_recreator.py`** synced cleanly with `origin/main` (`2d33a4f`).
