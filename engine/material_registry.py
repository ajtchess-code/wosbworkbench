"""Extract WoSB's complete material, triple-terrain (TERRAIN1..28), and sail normal-map registries.

Reads strictly statically from:
- ``Libs/WorldOfSeaBattles.dll`` (``TerrainLoadMethod`` & ``LoadMethod`` static initializer)
- ``Data/ModelTextures/Lod0/Sailes/SailNormalsLinking.xnb`` (161 sail -> normal-map links)

No game DLL is ever loaded or executed.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from client_metadata import Metadata

PROCEDURAL_SKY_MATERIALS = {
    'sky_dl': {
        'shader': 'Data/Shaders/SkyRenderer.xnb',
        'kind': 'procedural_sky_dome',
        'note': 'Rendered procedurally by SkyRenderer.xnb (no static diffuse texture on disk)',
    },
    'night _old': {
        'shader': 'Data/Shaders/SkyRenderer.xnb',
        'kind': 'procedural_sky_dome',
        'note': 'Clipped night sky dome rendered by SkyRenderer.xnb (no static diffuse texture on disk)',
    },
}


def _resolve_root(game_root: Path | str) -> Path:
    p = Path(game_root).expanduser().resolve()
    if (p / 'default' / 'game').is_dir():
        return p / 'default' / 'game'
    return p


def parse_sail_normals_linking(game_root: Path | str) -> dict[str, str]:
    """Parse ``SailNormalsLinking.xnb`` into ``{diffuse_stem_lower: material_stem_lower}``."""
    base = _resolve_root(game_root)
    candidates = [
        base / 'Data' / 'ModelTextures' / 'Lod0' / 'Sailes' / 'SailNormalsLinking.xnb',
    ]
    target = next((c for c in candidates if c.is_file()), None)
    if target is None:
        target = next(base.rglob('SailNormalsLinking.xnb'), None)
    if target is None or not target.is_file():
        return {}
    out: dict[str, str] = {}
    text = target.read_text(encoding='utf-8-sig', errors='replace')
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or '-' not in line:
            continue
        left, right = line.split('-', 1)
        left_stem = Path(left.strip().replace('\\', '/')).stem.lower()
        right_clean = right.strip().replace('\\', '/')
        # Right side looks like "Sail_main.material" or "Sail_main.material.png"
        right_low = right_clean.lower()
        for suf in ('.material.png', '.material.xnb', '.material', '.png', '.xnb'):
            if right_low.endswith(suf):
                right_low = right_low[:-len(suf)]
                break
        if left_stem and right_low:
            out[left_stem] = right_low
    return out


def _const_int(ins):
    op = ins.opcode.name
    if op in ('ldc.i4', 'ldc.i4.s'):
        return int(ins.operand)
    if op.startswith('ldc.i4.'):
        return -1 if op.endswith('m1') else int(op.split('.')[-1])
    return None


def _const_float(ins):
    op = ins.opcode.name
    if op in ('ldc.r4', 'ldc.r8'):
        return float(ins.operand)
    return None


def extract_world_material_tables(game_root: Path | str) -> tuple[dict[str, dict], dict[str, dict]]:
    """Statically parse ``TerrainLoadMethod`` (TERRAIN1..28) and ``LoadMethod`` (714 materials) from WorldOfSeaBattles.dll."""
    base = _resolve_root(game_root)
    dll = base / 'Libs' / 'WorldOfSeaBattles.dll'
    if not dll.is_file():
        dll = next(base.rglob('WorldOfSeaBattles.dll'), None)
    if not dll or not dll.is_file():
        return {}, {}

    meta = Metadata(dll, prepare_strings=True)
    # Locate the static constructor that creates TerrainLoadMethod objects
    target_rid = None
    for idx, row in enumerate(meta.pe.net.mdtables.MethodDef.rows, 1):
        if not row.Rva or str(row.Name) != '.cctor':
            continue
        try:
            ins = meta.body_limited(idx, max_il_bytes=524288)
        except Exception:
            continue
        if len(ins) < 500:
            continue
        for i in ins:
            if i.opcode.name == 'newobj' and hasattr(i.operand, 'table'):
                try:
                    owner, _mn, _ = meta.method(i.operand)
                    if owner.endswith('TerrainLoadMethod'):
                        target_rid = idx
                        break
                except Exception:
                    pass
        if target_rid is not None:
            break

    if target_rid is None:
        return {}, {}

    ins = meta.body_limited(target_rid, max_il_bytes=524288)
    terrains: dict[str, dict] = {}
    materials: dict[str, dict] = {}

    # Walk instructions linearly with a lightweight expression window
    recent = []
    for i in ins:
        op = i.opcode.name
        arg = i.operand
        val = None
        kind = op
        if op == 'call' and hasattr(arg, 'value') and arg.value in meta.strings:
            kind = 'str'
            val = meta.strings[arg.value]
        elif _const_int(i) is not None:
            kind = 'int'
            val = _const_int(i)
        elif _const_float(i) is not None:
            kind = 'float'
            val = _const_float(i)
        elif op == 'newobj' and hasattr(arg, 'table'):
            try:
                owner, _mn, _ = meta.method(arg)
            except Exception:
                owner = ''
            kind = 'newobj'
            val = owner
            if owner.endswith('TerrainLoadMethod'):
                # Preceding args: terrain_id (int), is_triple (int), cliff (str), top (str), beach (str), extra (str)
                window = recent[-12:]
                strs = [v for k, v in window if k == 'str']
                ints = [v for k, v in window if k == 'int']
                if len(strs) >= 3 and len(ints) >= 2:
                    tid = ints[-2]
                    is_triple = bool(ints[-1])
                    cliff, top, beach = strs[-4] if len(strs) >= 4 else strs[-3], strs[-3] if len(strs) >= 4 else strs[-2], strs[-2] if len(strs) >= 4 else strs[-1]
                    extra = strs[-1] if len(strs) >= 4 else ''
                    tag = f'TERRAIN{tid}'
                    terrains[tag.lower()] = {
                        'tag': tag,
                        'terrain_id': tid,
                        'is_triple': is_triple,
                        'cliff': cliff,
                        'top': top,
                        'beach': beach,
                        'extra': extra,
                        'textures': [t for t in dict.fromkeys([cliff, top, beach, extra]) if t],
                    }
            elif owner.endswith('.LoadMethod') or owner == '.LoadMethod':
                # Preceding args include material name (str), shader class (newobj TheraEngine.Graphics.Models.*), optional stfld Reflectivity/RasterizerOptions
                window = recent[-18:]
                # Find the last str before TheraEngine.Graphics.Models.*
                mat_name = ''
                shader_cls = ''
                refl = None
                rast = None
                for idx_w, (wk, wv) in enumerate(window):
                    if wk == 'newobj' and 'TheraEngine.Graphics.Models.' in str(wv):
                        shader_cls = str(wv).rsplit('.', 1)[-1]
                        # Closest str before this newobj is the material path/name
                        for bk, bv in reversed(window[:idx_w]):
                            if bk == 'str':
                                mat_name = bv
                                break
                    elif wk == 'stfld' and isinstance(wv, tuple):
                        fname, fval = wv
                        if fname == 'Reflectivity':
                            refl = fval
                        elif fname == 'RasterizerOptions':
                            rast = fval
                if mat_name:
                    stem = Path(mat_name.replace('\\', '/')).stem.lower()
                    materials[stem] = {
                        'name': mat_name,
                        'stem': stem,
                        'shader_class': shader_cls or 'Surface',
                        **({'reflectivity': round(refl, 4)} if refl is not None else {}),
                        **({'rasterizer_options': rast} if rast is not None else {}),
                    }
        elif op == 'stfld' and hasattr(arg, 'table'):
            try:
                r = meta.row(arg)
                fname = str(getattr(r, 'Name', ''))
            except Exception:
                fname = ''
            prev_val = recent[-1][1] if recent else None
            kind = 'stfld'
            val = (fname, prev_val)
        recent.append((kind, val))
        if len(recent) > 30:
            recent.pop(0)

    return terrains, materials


def extract_material_registry(game_root: Path | str) -> dict:
    """Return the complete game material registry: 714 materials + 28 terrains + 161 sail normal links + procedural skies."""
    terrains, materials = extract_world_material_tables(game_root)
    sail_normals = parse_sail_normals_linking(game_root)
    return {
        'format': 'wosb-material-registry-v1',
        'terrain_count': len(terrains),
        'material_count': len(materials),
        'sail_normal_links_count': len(sail_normals),
        'terrains': terrains,
        'materials': materials,
        'sail_normals': sail_normals,
        'procedural_sky': PROCEDURAL_SKY_MATERIALS,
    }


def resolve_material_label(label: str, registry: dict) -> dict:
    """Resolve a model ``segment_label`` to diffuse texture stems, normal-map stems, and shader info."""
    raw = str(label or '').strip()
    low = raw.lower()
    stem = Path(raw.replace('\\', '/')).stem.lower()

    # 1. Procedural sky domes
    if low in PROCEDURAL_SKY_MATERIALS:
        return {
            'kind': 'procedural_sky',
            'diffuse_stems': [],
            'normal_stems': [],
            'shader': PROCEDURAL_SKY_MATERIALS[low]['shader'],
            'note': PROCEDURAL_SKY_MATERIALS[low]['note'],
        }

    # 2. Triple-terrain materials (TERRAIN1..28)
    terrains = registry.get('terrains') or {}
    if low in terrains:
        t = terrains[low]
        tex_stems = [x.lower() for x in t.get('textures', [])]
        return {
            'kind': 'terrain_blend',
            'terrain': t,
            'diffuse_stems': tex_stems,
            'normal_stems': tex_stems,  # Every terrain texture has a matching *.material.xnb
            'shader': 'Data/Shaders/MetarialPass/CommonWorldShader.xnb (Env_00_ps)',
        }

    # 3. Normal materials + SailNormalsLinking.xnb override
    sail_normals = registry.get('sail_normals') or {}
    mat_info = (registry.get('materials') or {}).get(stem)
    normal_stem = sail_normals.get(stem, stem)
    return {
        'kind': 'standard_material',
        'diffuse_stems': [stem] if stem else [],
        'normal_stems': [normal_stem] if normal_stem else [],
        'shader_class': mat_info.get('shader_class') if mat_info else '',
        'reflectivity': mat_info.get('reflectivity') if mat_info else None,
        'sail_normal_override': stem in sail_normals and sail_normals[stem] != stem,
    }
