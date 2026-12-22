# WoSB Workbench v4.22.0 — Release Notes

## Highlights
- **Client Patch Diff & Changelog Engine (`patch_diff.py`):**
  - Snapshots local game installs (`ShipsToPlay_j`, `Cannons_j`, `CannonBalls_j`, `Resources_j`, `ShipDesingElements_j`, `CalendarEvent_j`, `WorldPorts_j`, `PowderKegs_j`, `Achievements_j`) and computes structured buffs, nerfs, additions, and removals across updates.
  - Direct **Client vs. Wiki** audit (`diff_client_vs_wiki`) flags missing ships and stat drifts between an installed game build and a local `wosbwiki` repository.
  - Exports ready-to-publish Markdown (`Patch-Diff-Report.md`) and JSON (`Patch-Diff-Report.json`) reports.
- **Patch Diff & Audio/Shader Browser UI Tab (`studio_views.py`):**
  - Added **Patch Diff & Media Browser** 5th tab in `Code & Formulas` with one-click Snapshot & Diff, Compare Client vs. Wiki Folder, Index Audio & Shaders (321 audio files, 41 shaders, 4 videos), and Export Audio Files.
  - Added Official Localization Glossaries and Client Media rows to the Deep Wiki Dataminer dossier browser.
