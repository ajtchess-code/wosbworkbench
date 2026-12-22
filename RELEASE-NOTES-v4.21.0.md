# WoSB Workbench v4.21.0 — Release Notes

## Highlights
- **Official 16-Language Client Glossary Extractor (`deep_datamine.py`):** Extracts official entity translations (ships, cannons, resources, skills, upgrades, ports, achievements, powder kegs, factions) directly from `CommonData/Localization/*.lang` into `Localization-Glossaries.json` + `Localization-Coverage.md`.
- **Client Media Inventory & Audio Exporter (`deep_datamine.py`):** Indexes all `Data/Sounds` (`.wav`/`.ogg`), `Data/Shaders` (`.xnb`), and `Data/Video` (`.ogv`) assets into `Client-Media-Inventory.json` + `Client-Media-Inventory.md`, with read-only audio export (`export_client_audio`).
- **Updated Shipyard Tree & Cutouts (`shipyard.py`, `viewer/shipyard/cutouts/`):** Added Dec 22 ships (`La Empresa`, `Santa Rosa`, `Golden Hind`), fixed `Unity` (`Surprise`) and `S. J. Nepomuceno` aliases, and added 14 transparent ship cutouts derived from `Items/Ships/shipIcon{StaticInfoID}.xnb`.
- **SEO, AdSense & 16-Language Worker Generator Sync (`site_seo.py`, `site_legal.py`, `viewer/cookie-settings.js`, `viewer/wiki_worker.js`):** Official client glossary integration in the Cloudflare Worker, `noindex, follow` on warming translations, `og:locale` + alternates, `SearchAction` + `BreadcrumbList` + `Article`/`TechArticle`/`WebApplication` JSON-LD, and automatic `adsbygoogle.js` injection.
