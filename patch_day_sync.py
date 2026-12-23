"""One-Click Patch-Day Auto-Sync Pipeline for WoSB Workbench (v4.24.0).

Strictly read-only on the local game client.
Workflow on every game patch day:
  1. Takes a deterministic client snapshot (`patch_diff.snapshot_client`).
  2. Diffs against the latest stored baseline snapshot in `snapshot_dir` (or saves
     the first baseline automatically).
  3. Runs `patch_diff.diff_client_vs_wiki(game_root, wiki_root)` to flag any wiki
     stat drift, missing ships, or changed event counts.
  4. Runs `extended_exporters.export_all(game_root, report_dir / 'extended')`.
  5. Writes a timestamped `PATCH-SYNC-REPORT.md` and `patch-sync-summary.json`.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import extended_exporters
import patch_diff
from workbench_db import home as workbench_home


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')


def run_patch_day_sync(
    game_root: Path | str,
    wiki_root: Path | str | None = None,
    out_dir: Path | str | None = None,
) -> dict:
    """Execute the full patch-day snapshot, diff, wiki drift audit, and extended export."""
    game_root = Path(game_root)
    base_out = Path(out_dir) if out_dir else (workbench_home() / 'Research' / 'PatchSync')
    snap_dir = base_out / 'snapshots'
    snap_dir.mkdir(parents=True, exist_ok=True)

    stamp = _utc_stamp()
    prev_snaps = sorted(snap_dir.glob('snapshot-*.json'))
    prev_snap_path = prev_snaps[-1] if prev_snaps else None
    prev_snap = json.loads(prev_snap_path.read_text(encoding='utf-8')) if prev_snap_path else None

    new_snap_path = snap_dir / f'snapshot-{stamp}.json'
    new_snap = patch_diff.snapshot_client(game_root, out_path=new_snap_path)

    snap_diff = patch_diff.diff_snapshots(prev_snap, new_snap) if prev_snap else {
        'baseline_created': True,
        'summary': {'ships_added': 0, 'ships_removed': 0, 'ships_changed': 0, 'cannons_changed': 0},
    }

    wiki_diff = None
    if wiki_root and Path(wiki_root).exists():
        wiki_diff = patch_diff.diff_client_vs_wiki(game_root, Path(wiki_root))

    ext_dir = base_out / f'extended-{stamp}'
    ext_manifest = extended_exporters.export_extended_tables(game_root, ext_dir)

    report_md_lines = [
        f'# WoSB Patch-Day Sync Report ({stamp} UTC)',
        '',
        f'- **Game Client:** `{game_root}`',
        f'- **New Snapshot:** `{new_snap_path.name}` ({len(new_snap.get("ships", {}))} ships, {len(new_snap.get("cannons", {}))} cannons)',
        f'- **Previous Baseline:** `{prev_snap_path.name}`' if prev_snap_path else '- **Previous Baseline:** None (established initial baseline)',
        f'- **Extended Exports:** `{ext_dir.name}` ({len(ext_manifest.get("counts", {}))} files exported)',
        '',
    ]
    if prev_snap:
        report_md_lines.append('## Client Snapshot Diff')
        report_md_lines.append(patch_diff.format_diff_markdown(snap_diff))
    else:
        report_md_lines.append('## Client Snapshot Baseline')
        report_md_lines.append('Initial baseline saved. Re-run after the next game patch to see exact buffs, nerfs, and new ships.')

    if wiki_diff is not None:
        report_md_lines.extend([
            '',
            '## Wiki Drift Check',
            f'- Wiki root: `{wiki_root}`',
            f'- Missing ships in wiki: **{len(wiki_diff.get("missing_in_wiki", []))}**',
            f'- Stat drifts detected: **{len(wiki_diff.get("stat_drifts", []))}**',
        ])
        for drift in wiki_diff.get('stat_drifts', [])[:25]:
            report_md_lines.append(f'  - `{drift}`')

    report_md_path = base_out / f'PATCH-SYNC-REPORT-{stamp}.md'
    report_md_path.write_text('\n'.join(report_md_lines) + '\n', encoding='utf-8')

    summary = {
        'timestamp_utc': stamp,
        'game_root': str(game_root),
        'wiki_root': str(wiki_root) if wiki_root else None,
        'snapshot_path': str(new_snap_path),
        'previous_snapshot': str(prev_snap_path) if prev_snap_path else None,
        'snapshot_diff': snap_diff,
        'wiki_diff_counts': {
            'missing_in_wiki': len(wiki_diff.get('missing_in_wiki', [])),
            'stat_drifts': len(wiki_diff.get('stat_drifts', [])),
        } if wiki_diff is not None else None,
        'extended_export_dir': str(ext_dir),
        'report_markdown': str(report_md_path),
    }
    summary_path = base_out / 'patch-sync-latest.json'
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Run WoSB Patch-Day Auto-Sync Pipeline.')
    ap.add_argument('--game', default=r'C:\Games\World of Sea Battle\default\game', help='Path to local WoSB game folder')
    ap.add_argument('--wiki', default='', help='Optional path to local wosbwiki checkout')
    ap.add_argument('--out', default='', help='Optional output directory')
    args = ap.parse_args(argv)
    res = run_patch_day_sync(args.game, args.wiki or None, args.out or None)
    print(json.dumps({
        'snapshot': res['snapshot_path'],
        'report': res['report_markdown'],
        'wiki_diff_counts': res['wiki_diff_counts'],
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
