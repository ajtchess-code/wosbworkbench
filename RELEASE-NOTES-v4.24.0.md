# WoSB Workbench v4.24.0 — Release Notes

## Highlights
- **One-Click Patch-Day Auto-Sync (`patch_day_sync.py` & `Sync-Wiki-On-Patch.cmd`):** Automatically snapshots the local game client, diffs it against the previous baseline, flags wiki stat drift against `wosbwiki`, runs all v4.23.0 Extended Exporters, and outputs a timestamped Markdown + JSON patch-sync report.
- **Frozen Build Packaging Fix (`packaging/Build-Windows.ps1`):** Explicitly bundles `extended_exporters` and `patch_day_sync` as hidden imports so the standalone Windows `.exe` includes every v4.23.0 and v4.24.0 tool out of the box.
- **Unit Tests:** Added `tests/test_v4240_patch_day_sync.py`.
