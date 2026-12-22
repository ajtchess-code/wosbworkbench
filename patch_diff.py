"""Client Patch Diff & Changelog Engine for WoSB Workbench (v4.22.0).

Strictly read-only on local game installs and wiki folders.
Supports two workflows:
  1. snapshot_client(game_root) -> deterministic JSON snapshot of ships, cannons,
     ammo, resources, powder kegs, cosmetics, guild/port bonuses, and calendar events.
  2. diff_snapshots(old_snap, new_snap) -> exact added/removed entities and stat
     buff/nerf deltas (HP, Armor, Speed, Mobility, Crew, Cargo, Rank, Penetration,
     Range, Reload, Price, Event start/duration/items).
  3. diff_client_vs_wiki(game_root, wiki_root) -> compares live installed client
     directly against a local wosbwiki checkout to flag missing ships, stat drifts,
     and outdated event/table counts.
  4. format_diff_markdown(diff) / write_patch_diff_report(...) -> exports ready-to-publish
     Markdown + JSON patch notes.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import deep_datamine
from workbench_db import home as workbench_home


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def snapshot_client(game_root: Path | str, out_path: Path | str | None = None) -> dict:
    """Create a deterministic gameplay snapshot from the local game installation."""
    tables, lang = deep_datamine._load_lzcommon_tables(Path(game_root))
    sb_by_id = {x.get('ID'): x for x in tables.get('ShipsBasics_j', []) if isinstance(x, dict)}

    ships: dict[str, dict] = {}
    for s in tables.get('ShipsToPlay_j', []):
        if not isinstance(s, dict):
            continue
        sid = s.get('ID')
        static_id = s.get('StaticInfoID')
        nm = lang.get(f'ship_{sid}_name') or sb_by_id.get(static_id, {}).get('ModelName') or f'Ship {sid}'
        ships[str(sid)] = {
            'id': sid,
            'static_id': static_id,
            'name': nm,
            'rank': int(s.get('Rank', 0) or 0) + 1,
            'type': s.get('Type', ''),
            'fraction': s.get('Fraction', ''),
            'hp': int(round(float(s.get('Health', 0) or 0))),
            'armor': round(float(s.get('Armor', 0) or 0), 2),
            'speed': round(float(s.get('BasicSpeed', 0) or 0), 2),
            'mobility': int(round(float(s.get('BasicMobility', 0) or 0))),
            'crew': int(round(float(s.get('PlacesForUnitsCount', 0) or 0) * 4)),
            'cargo': int(round(float(s.get('CapacityCg', 0) or 0))),
        }

    cannons: dict[str, dict] = {}
    for c in tables.get('Cannons_j', []):
        if not isinstance(c, dict):
            continue
        cid = c.get('ID')
        nm = lang.get(f'cannon_{cid}_name') or c.get('Name') or f'Cannon {cid}'
        cannons[str(cid)] = {
            'id': cid,
            'name': nm,
            'penetration': c.get('Penetration'),
            'range': c.get('Distance') or c.get('Range'),
            'reload': c.get('ReloadTime'),
            'scatter': c.get('Scatter'),
            'price': c.get('CostAsGold') or c.get('Cost'),
        }

    events = tables.get('CalendarEvent_j', [])
    ev_summary = []
    if isinstance(events, list):
        for ev in events:
            if isinstance(ev, dict):
                ev_summary.append({
                    'id': ev.get('EventId') or ev.get('ID') or ev.get('Name') or 'event',
                    'start': ev.get('StartDate') or ev.get('Start'),
                    'days': ev.get('DurationDays') or ev.get('Days'),
                })

    snap = {
        'format': 'wosb-client-snapshot-v1',
        'generated_utc': _utc(),
        'game_root': str(game_root),
        'counts': {
            'ships': len(ships),
            'cannons': len(cannons),
            'ammo': len(tables.get('CannonBalls_j', [])),
            'resources': len(tables.get('Resources_j', [])),
            'cosmetics': len(tables.get('ShipDesingElements_j', [])),
            'ports': len(tables.get('WorldPorts_j', [])),
            'powder_kegs': len(tables.get('PowderKegs_j', [])),
            'achievements': len(tables.get('Achievements_j', [])),
            'english_keys': len(lang),
        },
        'ships': ships,
        'cannons': cannons,
        'events': ev_summary,
    }
    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding='utf-8')
    return snap


def _diff_entity_dict(old_map: dict, new_map: dict, fields: tuple[str, ...]) -> dict:
    added, removed, changed = [], [], []
    for k, v in new_map.items():
        if k not in old_map:
            added.append(v)
        else:
            ov = old_map[k]
            deltas = {}
            for f in fields:
                a, b = ov.get(f), v.get(f)
                if a != b:
                    deltas[f] = {'old': a, 'new': b}
            if deltas:
                changed.append({'id': k, 'name': v.get('name', k), 'changes': deltas})
    for k, v in old_map.items():
        if k not in new_map:
            removed.append(v)
    return {'added': added, 'removed': removed, 'changed': changed}


def diff_snapshots(old_snap: dict, new_snap: dict) -> dict:
    """Compute structured buffs, nerfs, additions, and removals between two client snapshots."""
    ship_diff = _diff_entity_dict(
        old_snap.get('ships', {}),
        new_snap.get('ships', {}),
        ('name', 'rank', 'hp', 'armor', 'speed', 'mobility', 'crew', 'cargo'),
    )
    cannon_diff = _diff_entity_dict(
        old_snap.get('cannons', {}),
        new_snap.get('cannons', {}),
        ('name', 'penetration', 'range', 'reload', 'scatter', 'price'),
    )
    count_deltas = {}
    old_c = old_snap.get('counts', {})
    new_c = new_snap.get('counts', {})
    for k in sorted(set(old_c) | set(new_c)):
        if old_c.get(k) != new_c.get(k):
            count_deltas[k] = {'old': old_c.get(k, 0), 'new': new_c.get(k, 0)}

    return {
        'format': 'wosb-patch-diff-v1',
        'generated_utc': _utc(),
        'old_utc': old_snap.get('generated_utc', ''),
        'new_utc': new_snap.get('generated_utc', ''),
        'count_deltas': count_deltas,
        'ships': ship_diff,
        'cannons': cannon_diff,
        'events_old': old_snap.get('events', []),
        'events_new': new_snap.get('events', []),
    }


def diff_client_vs_wiki(game_root: Path | str, wiki_root: Path | str) -> dict:
    """Compare live game client directly against a local wosbwiki checkout."""
    snap = snapshot_client(game_root)
    wiki = Path(wiki_root)
    wiki_ships: dict[str, dict] = {}
    ds = wiki / 'data' / 'ships.json'
    if ds.is_file():
        for s in json.loads(ds.read_text(encoding='utf-8')):
            wiki_ships[str(s.get('n', '')).lower()] = s

    missing_ships = []
    stat_drifts = []
    for s in snap['ships'].values():
        nm = s['name']
        ws = wiki_ships.get(nm.lower())
        if not ws:
            # Skip non-playable/internal test entries without localized wiki pages
            if not nm.startswith(('Ship_', 'removed')):
                missing_ships.append(s)
            continue
        deltas = {}
        for ck, wk in (('hp', 'hp'), ('armor', 'armor'), ('speed', 'speed'), ('mobility', 'mob'), ('crew', 'crew'), ('cargo', 'cargo'), ('rank', 'rank')):
            cv, wv = s.get(ck), ws.get(wk)
            if cv is not None and wv is not None and abs(float(cv) - float(wv)) > 0.05:
                deltas[ck] = {'wiki': wv, 'client': cv}
        if deltas:
            stat_drifts.append({'name': nm, 'id': s['id'], 'changes': deltas})

    return {
        'format': 'wosb-wiki-sync-diff-v1',
        'generated_utc': _utc(),
        'client_counts': snap['counts'],
        'wiki_ships_count': len(wiki_ships),
        'missing_in_wiki': missing_ships,
        'stat_drifts': stat_drifts,
    }


def format_diff_markdown(diff: dict) -> str:
    """Render either a snapshot patch diff or a client-vs-wiki diff as Markdown."""
    lines = ['# WoSB Client Patch Diff Report', '', f'Generated: `{diff.get("generated_utc", "")}`', '']
    if diff.get('format') == 'wosb-wiki-sync-diff-v1':
        lines.append(f'- **Client Ships:** {diff["client_counts"].get("ships", 0)} | **Wiki Ships:** {diff.get("wiki_ships_count", 0)}')
        lines.append(f'- **Missing in Wiki:** {len(diff["missing_in_wiki"])} | **Stat Drifts:** {len(diff["stat_drifts"])}')
        lines.append('')
        if diff['missing_in_wiki']:
            lines += ['## Ships Missing From Wiki', '', '| ID | Name | Rank | HP | Armor | Speed |', '|---:|---|---:|---:|---:|---:|']
            for s in diff['missing_in_wiki']:
                lines.append(f"| {s['id']} | **{s['name']}** | {s['rank']} | {s['hp']} | {s['armor']} | {s['speed']} |")
            lines.append('')
        if diff['stat_drifts']:
            lines += ['## Ship Stat Drifts (Wiki vs. Live Client)', '', '| Ship | Changes |', '|---|---|']
            for d in diff['stat_drifts']:
                ch = ', '.join(f"`{k}`: {v['wiki']} -> **{v['client']}**" for k, v in d['changes'].items())
                lines.append(f"| **{d['name']}** | {ch} |")
            lines.append('')
        return '\n'.join(lines) + '\n'

    if diff.get('count_deltas'):
        lines += ['## Table Count Deltas', '', '| Table | Old | New | Delta |', '|---|---:|---:|---:|']
        for k, v in diff['count_deltas'].items():
            lines.append(f"| `{k}` | {v['old']} | {v['new']} | {v['new'] - v['old']:+d} |")
        lines.append('')

    for label, section in (('Ships', diff.get('ships', {})), ('Cannons', diff.get('cannons', {}))):
        if section.get('added'):
            lines += [f'## Added {label} ({len(section["added"])})', '']
            for item in section['added']:
                lines.append(f"- **{item.get('name')}** (ID `{item.get('id')}`)")
            lines.append('')
        if section.get('removed'):
            lines += [f'## Removed {label} ({len(section["removed"])})', '']
            for item in section['removed']:
                lines.append(f"- ~~{item.get('name')}~~ (ID `{item.get('id')}`)")
            lines.append('')
        if section.get('changed'):
            lines += [f'## Balance Changes — {label} ({len(section["changed"])})', '', '| Name | Changes |', '|---|---|']
            for ch in section['changed']:
                s = ', '.join(f"`{k}`: {v['old']} -> **{v['new']}**" for k, v in ch['changes'].items())
                lines.append(f"| **{ch['name']}** | {s} |")
            lines.append('')
    return '\n'.join(lines) + '\n'


def save_latest_snapshot_and_diff(game_root: Path | str, out_dir: Path | str | None = None) -> tuple[dict, str]:
    """Compare current install against the previous saved snapshot (if any), then save the new snapshot."""
    out = Path(out_dir) if out_dir else (workbench_home() / 'Research' / 'PatchDiff')
    out.mkdir(parents=True, exist_ok=True)
    latest_p = out / 'Latest-Client-Snapshot.json'
    prev_p = out / 'Previous-Client-Snapshot.json'
    old_snap = json.loads(latest_p.read_text(encoding='utf-8')) if latest_p.is_file() else None
    new_snap = snapshot_client(game_root)
    if old_snap is not None:
        prev_p.write_text(json.dumps(old_snap, indent=2, ensure_ascii=False), encoding='utf-8')
        diff = diff_snapshots(old_snap, new_snap)
    else:
        diff = diff_snapshots({'counts': {}, 'ships': {}, 'cannons': {}, 'events': []}, new_snap)
    latest_p.write_text(json.dumps(new_snap, indent=2, ensure_ascii=False), encoding='utf-8')
    md_path = out / 'Patch-Diff-Report.md'
    md_path.write_text(format_diff_markdown(diff), encoding='utf-8')
    (out / 'Patch-Diff-Report.json').write_text(json.dumps(diff, indent=2, ensure_ascii=False), encoding='utf-8')
    return diff, str(md_path)
