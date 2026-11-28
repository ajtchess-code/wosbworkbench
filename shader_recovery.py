"""Read-only XNA EffectReader forensics & full Direct3D 9 FX9 / SM 1.x–3.0 decoder.

Uses ``engine/xnb_shaders.py`` to parse real D3D9 FX9 effect blobs (parameters,
samplers, techniques, passes, render states, CTAB constant tables, and SM 2.0/3.0
disassembly) while preserving strict provenance when input bytes are unrecognized
or non-FX9.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

_ENGINE = str(Path(__file__).resolve().parent / 'engine')
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)
from xnb_images import effect_blob
try:
    import xnb_shaders
except ImportError:
    xnb_shaders = None

MAX_EFFECT_BYTES = 100 * 1024 * 1024
MAX_FILES = 2500
MAX_PRINTABLE = 120


def _is_d3d9_fx_blob(data: bytes) -> bool:
    if len(data) < 16:
        return False
    # Direct3D 9 FX9 header: 0xBCF00BCF wrapper or direct 0xFEFF0901 effect marker
    return (data[:4] == b'\xcf\x0b\xf0\xbc') or (data[:4] == b'\x01\x09\xff\xfe') or (b'\x01\x09\xff\xfe' in data[:64])


def inspect_effect_bytes(data: bytes, *, include_disasm: bool = False):
    """Inventory signatures, printable strings, and (for real D3D9 FX9 blobs) full parsed FX metadata."""
    if len(data) > MAX_EFFECT_BYTES:
        raise ValueError('Compiled effect exceeds safety cap')
    signatures = []
    for marker in (b'DXBC', b'CTAB', b'MGFX', b'XNA', b'FXC', b'VS_2_0', b'PS_2_0'):
        offset = data.find(marker)
        if offset >= 0:
            signatures.append({'marker': marker.decode('ascii'), 'offset': offset})
    raw = re.findall(rb'[ -~]{4,96}', data)
    printable = []
    for item in raw:
        text = item.decode('ascii', 'replace').strip()
        if text and text not in printable:
            printable.append(text)
        if len(printable) >= MAX_PRINTABLE:
            break
    out = {
        'compiled_effect_size': len(data),
        'compiled_effect_sha256': hashlib.sha256(data).hexdigest(),
        'leading_magic_hex': data[:16].hex(),
        'binary_markers': signatures,
        'candidate_strings': printable,
        'parameters_parsed': False,
        'techniques_parsed': False,
        'render_states_parsed': False,
        'runnable_shader_recovered': False,
    }
    if xnb_shaders is not None and _is_d3d9_fx_blob(data):
        try:
            parsed = xnb_shaders.parse_fx9(data)
            params = parsed.get('parameters') or []
            techs = parsed.get('techniques') or []
            progs = parsed.get('programs') or []
            out['parameters_parsed'] = bool(params)
            out['techniques_parsed'] = bool(techs)
            out['render_states_parsed'] = any(
                any(p.get('states') for p in (t.get('passes') or []))
                for t in techs
            )
            out['parameter_count'] = len(params)
            out['technique_count'] = len(techs)
            out['program_count'] = len(progs)
            out['technique_names'] = [t.get('name', '') for t in techs]
            out['sampler_names'] = [
                p.get('name', '') for p in params
                if 'sampler' in str(p.get('type', '')).lower() or 'texture' in str(p.get('type', '')).lower()
            ]
            if include_disasm:
                out['parsed_fx'] = parsed
        except Exception as exc:
            out['fx_parse_error'] = f'{type(exc).__name__}: {exc}'
    return out


def decode_shader_full(path: Path | str):
    """Fully decode a single XNB EffectReader file, returning structured FX9 params, techniques, and SM disassembly."""
    path = Path(path)
    compiled, info = effect_blob(path.read_bytes())
    meta = inspect_effect_bytes(compiled, include_disasm=True)
    meta.update(info)
    meta['path'] = str(path)
    meta['name'] = path.stem
    if xnb_shaders is not None and meta.get('parsed_fx'):
        meta['asm_text'] = xnb_shaders.format_annotated_asm(meta['parsed_fx'])
    else:
        meta['asm_text'] = ''
    return meta, compiled


def list_game_shaders(game_root: Path | str):
    """Discover all XNB shader files under ``game_root`` (read-only)."""
    base = Path(game_root).expanduser().resolve()
    if not base.is_dir():
        return []
    found = []
    for p in sorted(base.rglob('*.xnb')):
        rel = p.relative_to(base).as_posix()
        if 'shader' in rel.lower() and p.is_file():
            found.append({'name': p.stem, 'relative': rel, 'path': str(p), 'size': p.stat().st_size})
            if len(found) >= MAX_FILES:
                break
    return found


def export_shader_bundle(path: Path | str, out_dir: Path | str):
    """Export ``.fxb``, ``.shader.json``, and CTAB-annotated ``.asm`` for one XNB shader."""
    path = Path(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta, compiled = decode_shader_full(path)
    fxb = out / f'{path.stem}.fxb'
    fxb.write_bytes(compiled)
    summary = {k: v for k, v in meta.items() if k != 'asm_text'}
    js = out / f'{path.stem}.shader.json'
    js.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    asm_path = None
    if meta.get('asm_text'):
        asm_path = out / f'{path.stem}.asm'
        asm_path.write_text(meta['asm_text'], encoding='utf-8')
    return {'fxb': str(fxb), 'json': str(js), 'asm': str(asm_path) if asm_path else '', 'meta': summary}


def inspect_shader_file(path, base, output=None, export_compiled=False):
    path = Path(path)
    base = Path(base)
    relative = path.relative_to(base).as_posix()
    result = {'source_relative': relative, 'source_size': path.stat().st_size}
    if path.stat().st_size > MAX_EFFECT_BYTES:
        return {**result, 'status': 'skipped', 'error': 'Oversize input'}
    try:
        compiled, info = effect_blob(path.read_bytes())
        result.update(info)
        result.update(inspect_effect_bytes(compiled, include_disasm=export_compiled))
        result['status'] = 'decoded' if result.get('parameters_parsed') else 'compiled_blob_extracted'
        if export_compiled and output is not None:
            destination = Path(output) / 'CompiledEffects' / Path(relative).with_suffix('.fxb')
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(compiled)
            result['local_compiled_export'] = destination.relative_to(output).as_posix()
            if result.get('parsed_fx') and xnb_shaders is not None:
                asm_dest = destination.with_suffix('.asm')
                asm_dest.write_text(xnb_shaders.format_annotated_asm(result['parsed_fx']), encoding='utf-8')
                result['local_asm_export'] = asm_dest.relative_to(output).as_posix()
                json_dest = destination.with_suffix('.shader.json')
                json_dest.write_text(json.dumps(result['parsed_fx'], indent=2, ensure_ascii=False, default=str), encoding='utf-8')
                result['local_json_export'] = json_dest.relative_to(output).as_posix()
            result.pop('parsed_fx', None)
    except (ValueError, OSError, RuntimeError) as exc:
        result['status'] = 'unsupported_or_failed'
        result['error'] = type(exc).__name__ + ': ' + str(exc)[:220]
    return result


def audit_effects(game_root, output, *, export_compiled=False):
    base = Path(game_root).expanduser().resolve(strict=True)
    if not base.is_dir():
        raise ValueError('The game root must be a directory')
    output = Path(output).expanduser().resolve()
    candidates = []
    for path in base.rglob('*.xnb'):
        if 'shader' in path.as_posix().lower() and path.is_file():
            candidates.append(path)
            if len(candidates) > MAX_FILES:
                raise ValueError('Too many shader candidates; select a narrower game root')
    rows = [inspect_shader_file(p, base, output, export_compiled) for p in sorted(candidates)]
    tally = dict(Counter(r['status'] for r in rows))
    report = {
        'format': 'wosb-compiled-effects-audit-v2',
        'source_root_present': True,
        'files_considered': len(rows),
        'status_counts': tally,
        'effects': rows,
        'disclaimer': (
            'Direct3D 9 FX9 shaders are statically parsed for parameters, techniques, render states, '
            'and SM 1.x–3.0 bytecode disassembly. WebGL/Three.js recreation remains an approximation '
            'unless verified side-by-side against the live client.'
        ),
    }
    output.mkdir(parents=True, exist_ok=True)
    destination = output / 'Shader-Audit.json'
    destination.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return destination, report


def main():
    parser = argparse.ArgumentParser(description='Read-only compiled effect extraction/inspection & FX9 disassembly')
    parser.add_argument('--game-root', required=True, help='WoSB client folder (or default/game)')
    parser.add_argument('--output', required=True, help='Separate writable destination for audit JSON')
    parser.add_argument('--export-compiled', action='store_true', help='Save compiled .fxb, .shader.json, and .asm locally')
    args = parser.parse_args()
    dest, report = audit_effects(args.game_root, args.output, export_compiled=args.export_compiled)
    print('Shader audit:', dest, '| effect files:', report['files_considered'], '| status:', report['status_counts'])


if __name__ == '__main__':
    main()
