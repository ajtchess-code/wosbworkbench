"""Extended one-click client data exporters & Audio/SFX catalog for WoSB Workbench v4.23.0.

Exports strictly read-only client tables from _lzcommon.wosb and Data/Sounds:
- ArenaMaps (16 tactical arena layouts)
- ArenaUpgrades (11 in-match arena upgrades)
- MapsForPassing (12 PvE passing maps & wave breakdowns)
- Gamepedia (32 official in-game Gamepedia topics resolved via en-US.lang)
- InterestPoints (57 Archipelago POIs)
- ProceduralPresets (188 biome/island presets summary)
- Resources (all active Resources_j entries with Trade Tiers 1-5 & cargo hazards)
- AudioCatalog (all WAV/audio files in Data/Sounds categorized with duration metadata)
"""
from __future__ import annotations

import json
import re
import wave
from pathlib import Path
from typing import Any

import pyzipper

try:
    from engine.client_metadata import Metadata
except ImportError:
    from client_metadata import Metadata


def _safe_json(raw: bytes) -> Any:
    s = raw.decode('utf-8-sig', errors='ignore').strip()
    s = re.sub(r',\s*([}\]])', r'\1', s)
    return json.loads(s)


def _load_en_lang(game_root: Path) -> dict[str, str]:
    lang: dict[str, str] = {}
    p = game_root / 'CommonData' / 'Localization' / 'en-US.lang'
    if not p.is_file():
        cands = list(game_root.rglob('en-US.lang'))
        if not cands:
            return lang
        p = cands[0]
    for ln in p.read_text(encoding='utf-8-sig', errors='ignore').splitlines():
        s = ln.strip()
        if not s or s.startswith('#') or s.startswith('//'):
            continue
        parts = s.split(None, 1)
        if len(parts) == 2:
            lang[parts[0]] = parts[1].strip()
    return lang


def _wav_duration_sec(path: Path) -> float | None:
    if path.suffix.lower() != '.wav':
        return None
    try:
        with wave.open(str(path), 'rb') as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            return round(frames / float(rate), 3) if rate else None
    except Exception:
        return None


def catalog_audio(game_root: str | Path) -> dict[str, Any]:
    root = Path(game_root)
    sounds_dir = root / 'Data' / 'Sounds'
    entries = []
    by_cat: dict[str, int] = {}
    if sounds_dir.is_dir():
        for p in sorted(sounds_dir.rglob('*')):
            if not p.is_file():
                continue
            rel = p.relative_to(sounds_dir).as_posix()
            cat = rel.split('/')[0] if '/' in rel else 'root'
            by_cat[cat] = by_cat.get(cat, 0) + 1
            entries.append({
                'name': p.name,
                'relative': rel,
                'category': cat,
                'size_bytes': p.stat().st_size,
                'duration_sec': _wav_duration_sec(p),
            })
    return {
        'total_files': len(entries),
        'by_category': by_cat,
        'files': entries,
    }


def export_extended_tables(game_root: str | Path, out_dir: str | Path) -> dict[str, Any]:
    root = Path(game_root)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    pw = Metadata(root / 'Libs' / 'TheraEngine.dll').archive_password()
    if isinstance(pw, str):
        pw = pw.encode('utf-8')

    lang = _load_en_lang(root)
    lz = next(root.rglob('_lzcommon.wosb'))
    counts: dict[str, int] = {}
    written: list[str] = []

    with pyzipper.AESZipFile(lz, 'r') as zf:
        zf.setpassword(pw)
        names = set(zf.namelist())

        def dump(xnb_name: str, json_name: str) -> Any:
            if xnb_name not in names:
                return None
            obj = _safe_json(zf.read(xnb_name))
            p = out / json_name
            p.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding='utf-8')
            written.append(str(p))
            counts[json_name] = len(obj) if isinstance(obj, (list, dict)) else 1
            return obj

        arena_maps = dump('MapsArena_j.xnb', 'ArenaMaps.json') or []
        arena_ups = dump('ArenaUpgrades_j.xnb', 'ArenaUpgrades.json') or []
        passing = dump('MapsForPassing_j.xnb', 'MapsForPassing.json') or []
        gamepedia = dump('Gamepedia_j.xnb', 'Gamepedia.json') or []
        pois = dump('InterestPoints_j.xnb', 'InterestPoints.json') or []
        presets = dump('ProceduralPresets_j.xnb', 'ProceduralPresets.json') or []
        raw_res = dump('Resources_j.xnb', 'Resources_raw.json') or []

    # Resolved resources with Trade Tiers & localized names
    resolved_res = []
    for v in raw_res:
        key = str(v.get('ID', ''))
        nm = lang.get(f'{key}_name', '')
        if not nm or nm.lower() == 'removed' or v.get('Status') == 'Hide':
            continue
        eff = str(v.get('Effects', ''))
        toks = eff.split()
        tier = next((f'Tier {t[5:]}' for t in toks if t.startswith('Level') and t[5:].isdigit()), 'Tier 1' if 'TradingItem' in toks else '')
        reg = next((t for t in toks if t in ('North', 'South', 'Arab')), '')
        resolved_res.append({
            'key': key,
            'name': nm,
            'tier': tier,
            'region': reg,
            'mass': v.get('Mass', 0),
            'base_cost': v.get('MediumCost', 0),
            'effects': eff,
        })
    rp = out / 'Resources_resolved.json'
    rp.write_text(json.dumps(resolved_res, indent=2, ensure_ascii=False), encoding='utf-8')
    written.append(str(rp))
    counts['Resources_resolved.json'] = len(resolved_res)

    # Resolved Gamepedia
    gp_res = [{'id': g.get('ID', ''), 'title': lang.get(g.get('ID', ''), g.get('ID', '')), 'condition': g.get('ConditionID', '')} for g in gamepedia]
    gp_p = out / 'Gamepedia_resolved.json'
    gp_p.write_text(json.dumps(gp_res, indent=2, ensure_ascii=False), encoding='utf-8')
    written.append(str(gp_p))

    # Audio catalog
    audio = catalog_audio(root)
    ap = out / 'AudioCatalog.json'
    ap.write_text(json.dumps(audio, indent=2, ensure_ascii=False), encoding='utf-8')
    written.append(str(ap))
    counts['AudioCatalog.json'] = audio['total_files']

    # Markdown summary report
    md_lines = [
        '# WoSB Extended Client Export Summary',
        '',
        f'- **Arena Maps:** {len(arena_maps)} (`ArenaMaps.json`)',
        f'- **Arena Upgrades:** {len(arena_ups)} (`ArenaUpgrades.json`)',
        f'- **PvE Passing Missions:** {len(passing)} (`MapsForPassing.json`)',
        f'- **Gamepedia Topics:** {len(gp_res)} (`Gamepedia_resolved.json`)',
        f'- **Points of Interest:** {len(pois)} (`InterestPoints.json`)',
        f'- **Procedural World Presets:** {len(presets)} (`ProceduralPresets.json`)',
        f'- **Active Resources (Tiers 1-5):** {len(resolved_res)} (`Resources_resolved.json`)',
        f'- **Client Audio / SFX Files:** {audio["total_files"]} (`AudioCatalog.json`)',
        '',
        '## Audio Categories',
    ]
    for cat, cnt in sorted(audio['by_category'].items()):
        md_lines.append(f'- `{cat}`: {cnt} files')
    md_path = out / 'Extended-Export-Summary.md'
    md_path.write_text('\n'.join(md_lines) + '\n', encoding='utf-8')
    written.append(str(md_path))

    return {
        'output_dir': str(out),
        'counts': counts,
        'files_written': written,
        'summary_md': str(md_path),
    }
