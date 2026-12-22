# WoSB Workbench v4.23.0 Release Notes

## Highlights
- **Extended Client Exporters (`extended_exporters.py`):** One-click JSON + Markdown export from `_lzcommon.wosb` and `Data/Sounds` for:
  - All 16 **Arena Maps** (`MapsArena_j.xnb`) & 11 **Arena Upgrades** (`ArenaUpgrades_j.xnb`)
  - All 12 **PvE Passing Missions** (`MapsForPassing_j.xnb`)
  - All 32 **Gamepedia Topics** resolved via `en-US.lang`
  - All 57 **Points of Interest** (`InterestPoints_j.xnb`) & 188 **Procedural Presets**
  - All 81 active **Resources** with Trade Tiers 1-5 & Cargo Hazards
  - Full **Audio & SFX Catalog** (321 sound files with WAV duration metadata)
- **Studio Tab 5 UI Integration:** Added `Export Extended Tables (Arena/POIs/Audio)...` button to the Patch Diff & Audio/Shader Browser tab.
- **Synced Wiki Viewer & Shipyard Improvements:**
  - Floating viewport-clamped Shipyard hover tooltips (`viewer/shipyard/shipyard-tip.js`) preventing edge clipping.
  - Updated Shipyard groups (`IMPERIAL`, `EVENT SHIPS` including `Leopard`, `Al-Fatih`, and `La Empresa`).
  - `viewer/ship_viewer.js` URL query parameter support (`?ship=&skin=&sail=&pat0=&pat1=&flag=&fig=`) for live 3D cosmetic previews.
  - `viewer/planners.js` Altar 5-Coin Mode (4 unique higher-rarity rewards).
