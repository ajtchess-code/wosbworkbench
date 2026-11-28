"""Live texture, material, model & full local asset recreation engine for WoSB Workbench.

Strictly read-only on the game installation. Lets you:
- Index & preview EVERY game texture (.xnb Texture2D, *.material.xnb normal/gloss maps,
  SpriteFont atlases, and standard images) directly from the installed game without
  running a multi-minute Full Recovery first.
- Split WoSB *.material.xnb assets (premultiplied tangent-space normal RGB + gloss Alpha)
  into standard PBR *_normal.png (RGB) and *_roughness.png (inverted Alpha) maps for
  Blender, Godot, Unity, or Three.js.
- Index & inspect EVERY 3D .xnb model (ships, weapons, islands, buildings, animated
  characters with SkinningData clips), auto-link diffuse + normal textures, and export
  ready-to-use textured GLB 2.0 or OBJ+MTL bundles.
- Run one-click "Recreate Game Assets Locally" to build a clean local mirror of
  textures, PBR normal/roughness maps, decoded FX9 shaders, GLB/OBJ models,
  _lzcommon.wosb JSON tables, localization, and client formulas.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from PIL import Image

_ENGINE = str(Path(__file__).resolve().parent / 'engine')
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

import xnb_images
import xnb_geometry
from xnb_payload import unpack_xnb
import material_registry
import shader_recovery

SURFACE_FORMAT_NAMES = {
    0: 'Color (RGBA8)',
    1: 'Bgr565',
    2: 'Bgra5551',
    3: 'Bgra4444',
    4: 'Dxt1 (BC1)',
    5: 'Dxt3 (BC2)',
    6: 'Dxt5 (BC3)',
    7: 'NormalizedByte2',
    8: 'NormalizedByte4',
    12: 'Alpha8',
}

STANDARD_IMG_EXTS = {'.png', '.jpg', '.jpeg', '.bmp', '.tga', '.webp'}


def resolve_game_data_root(root: Path | str) -> Path:
    """Accept either the launcher root or ``default/game`` and return the best asset root."""
    p = Path(root).expanduser().resolve()
    if (p / 'default' / 'game').is_dir():
        return p / 'default' / 'game'
    return p


def classify_texture(rel_posix: str) -> str:
    low = rel_posix.lower()
    if low.endswith('.material.xnb') or '_normal' in low or '_bump' in low:
        return 'Material Normal/Gloss Maps'
    if 'font' in low:
        return 'Fonts (SpriteFont)'
    if 'sail' in low or 'flag' in low or 'ship' in low or 'figurehead' in low or 'modeltextures' in low:
        return 'Ship & Model Textures'
    if 'icon' in low or 'gui' in low or 'ui/' in low or 'interface' in low or 'hud' in low or 'menu' in low:
        return 'UI & Icons'
    if 'sky' in low or 'ocean' in low or 'water' in low or 'cloud' in low or 'foam' in low:
        return 'Sky & Water'
    if 'particle' in low or 'effect' in low or 'fire' in low or 'smoke' in low or 'explosion' in low:
        return 'Effects & Particles'
    if 'island' in low or 'terrain' in low or 'ground' in low or 'tree' in low or 'rock' in low or 'env' in low or 'world' in low or 'map' in low:
        return 'World & Islands'
    return 'Other Textures'


def classify_model(rel_posix: str) -> str:
    low = rel_posix.lower()
    if '/ships/' in low or 'ship_' in Path(low).name:
        if 'hitbox' in low:
            return 'Ship Hitbox Meshes'
        return 'Ships'
    if 'cannon' in low or 'mortar' in low or 'weapon' in low or 'gun' in low:
        return 'Weapons & Cannons'
    if 'sailor' in low or 'bird' in low or 'whale' in low or 'fish' in low or 'character' in low or 'animal' in low:
        return 'Characters & Wildlife'
    if 'fort' in low or 'tower' in low or 'port' in low or 'building' in low or 'house' in low or 'decor' in low or 'lighthouse' in low:
        return 'Forts, Ports & Buildings'
    if 'isle' in low or 'island' in low or 'rock' in low or 'cliff' in low or 'tree' in low or 'palm' in low or 'special_points' in low:
        return 'Islands & Environment'
    return 'Other Models'


def _is_likely_texture_xnb(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if '/shaders/' in low or low.startswith('shaders/'):
        return False
    if '/models/' in low and not low.endswith('.material.xnb'):
        return False
    if '/audio/' in low or '/sounds/' in low or '/music/' in low:
        return False
    return True


def _is_likely_model_xnb(rel_posix: str) -> bool:
    low = rel_posix.lower()
    if low.endswith('.material.xnb'):
        return False
    return '/models/' in low or low.startswith('models/')


def index_game_textures(game_root: Path | str, *, max_files: int = 25000):
    """Fast filesystem index of all textures (XNB & standard images) under ``game_root``."""
    base = resolve_game_data_root(game_root)
    if not base.is_dir():
        return []
    entries = []
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ('__pycache__', '.git', 'libs')]
        for fn in files:
            p = Path(cur) / fn
            ext = p.suffix.lower()
            rel = p.relative_to(base).as_posix()
            if ext == '.xnb':
                if not _is_likely_texture_xnb(rel):
                    continue
                is_mat = fn.lower().endswith('.material.xnb')
                entries.append({
                    'name': p.stem,
                    'filename': fn,
                    'relative': rel,
                    'path': str(p),
                    'ext': ext,
                    'size': p.stat().st_size,
                    'category': classify_texture(rel),
                    'is_material_map': is_mat,
                })
            elif ext in STANDARD_IMG_EXTS:
                entries.append({
                    'name': p.stem,
                    'filename': fn,
                    'relative': rel,
                    'path': str(p),
                    'ext': ext,
                    'size': p.stat().st_size,
                    'category': classify_texture(rel),
                    'is_material_map': False,
                })
            if len(entries) >= max_files:
                return sorted(entries, key=lambda x: (x['category'], x['relative'].lower()))
    return sorted(entries, key=lambda x: (x['category'], x['relative'].lower()))


def index_game_models(game_root: Path | str, *, max_files: int = 10000):
    """Fast filesystem index of all XNB 3D models under ``game_root``."""
    base = resolve_game_data_root(game_root)
    if not base.is_dir():
        return []
    entries = []
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ('__pycache__', '.git', 'libs')]
        for fn in files:
            if not fn.lower().endswith('.xnb'):
                continue
            p = Path(cur) / fn
            rel = p.relative_to(base).as_posix()
            if not _is_likely_model_xnb(rel):
                continue
            entries.append({
                'name': p.stem,
                'filename': fn,
                'relative': rel,
                'path': str(p),
                'size': p.stat().st_size,
                'category': classify_model(rel),
            })
            if len(entries) >= max_files:
                return sorted(entries, key=lambda x: (x['category'], x['relative'].lower()))
    return sorted(entries, key=lambda x: (x['category'], x['relative'].lower()))


def split_material_channels(im: Image.Image):
    """Split a decoded WoSB ``*.material.xnb`` RGBA image into standard PBR maps.

    In WoSB's ``CommonWorldShader.xnb`` (``Object_11_ps`` / ``ObjectTexture5Sampler``):
    - RGB carries the tangent-space normal map (X, Y, Z)
    - Alpha carries smoothness / glossiness (so PBR roughness = ``255 - alpha``)
    Returns ``(normal_rgb_image, roughness_l_image, gloss_l_image)``.
    """
    rgba = im.convert('RGBA')
    r, g, b, a = rgba.split()
    normal_rgb = Image.merge('RGB', (r, g, b))
    roughness = a.point(lambda v: 255 - v)
    return normal_rgb, roughness, a


def decode_texture_file(path: Path | str):
    """Decode any game texture (.xnb Texture2D, SpriteFont atlas, or standard image) to PIL RGBA + metadata."""
    p = Path(path)
    ext = p.suffix.lower()
    is_mat = p.name.lower().endswith('.material.xnb')
    if ext != '.xnb':
        im = Image.open(p).convert('RGBA')
        return im, {
            'path': str(p),
            'name': p.stem,
            'Width': im.width,
            'Height': im.height,
            'MipLevels': 1,
            'SurfaceFormat': ext.lstrip('.').upper(),
            'format_name': ext.lstrip('.').upper(),
            'is_material_map': False,
            'asset_type': 'Image',
        }
    raw = p.read_bytes()
    try:
        im, info = xnb_images.texture(raw)
        info['asset_type'] = 'MaterialNormalGloss' if is_mat else 'Texture2D'
    except Exception:
        im, info = xnb_images.spritefont_atlas(raw)
    fmt = info.get('SurfaceFormat')
    info['format_name'] = SURFACE_FORMAT_NAMES.get(fmt, str(fmt))
    info['path'] = str(p)
    info['name'] = p.stem
    info['is_material_map'] = is_mat
    return im, info


def export_texture_png(path: Path | str, out_dir: Path | str, *, relative: str | None = None, split_materials: bool = True):
    """Decode a single texture to PNG (plus ``_normal.png`` and ``_roughness.png`` if it is a ``*.material.xnb``)."""
    p = Path(path)
    out = Path(out_dir)
    im, info = decode_texture_file(p)
    rel_target = Path(relative).with_suffix('.png') if relative else Path(p.stem + '.png')
    dest = out / rel_target
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, format='PNG')
    written = {'png': str(dest), 'info': info}
    if split_materials and info.get('is_material_map'):
        norm_im, rough_im, gloss_im = split_material_channels(im)
        base_stem = p.name[:-len('.material.xnb')] if p.name.lower().endswith('.material.xnb') else p.stem
        norm_path = dest.parent / f'{base_stem}_normal.png'
        rough_path = dest.parent / f'{base_stem}_roughness.png'
        gloss_path = dest.parent / f'{base_stem}_gloss.png'
        norm_im.save(norm_path, format='PNG')
        rough_im.save(rough_path, format='PNG')
        gloss_im.save(gloss_path, format='PNG')
        written['normal_png'] = str(norm_path)
        written['roughness_png'] = str(rough_path)
        written['gloss_png'] = str(gloss_path)
    return written


def build_texture_lookup(game_root: Path | str):
    """Map normalized texture stems -> (diffuse_path, material_normal_path) across ``game_root``."""
    base = resolve_game_data_root(game_root)
    diffuse = {}
    materials = {}
    if not base.is_dir():
        return diffuse, materials
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ('__pycache__', '.git', 'libs')]
        for fn in files:
            low = fn.lower()
            if not low.endswith('.xnb'):
                continue
            full = Path(cur) / fn
            if low.endswith('.material.xnb'):
                stem = low[:-len('.material.xnb')]
                materials.setdefault(stem, full)
            elif _is_likely_texture_xnb(full.relative_to(base).as_posix()):
                stem = low[:-4]
                diffuse.setdefault(stem, full)
    return diffuse, materials


def _encode_png_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


def unpack_sprite_atlases(game_root: Path | str, out_dir: Path | str):
    """Unpack all packed GUI sprite atlases (``*.atlas.json`` + ``*.xnb``) into individual named PNG sprites."""
    base = resolve_game_data_root(game_root)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    atlases_done = 0
    sprites_written = 0
    details = []
    for aj in sorted(base.rglob('*.atlas.json')):
        atlas_xnb = aj.with_name(aj.name[:-len('.atlas.json')] + '.xnb')
        if not atlas_xnb.is_file():
            continue
        meta = json.loads(aj.read_text(encoding='utf-8-sig'))
        im, _info = decode_texture_file(atlas_xnb)
        atlas_name = meta.get('atlas') or atlas_xnb.stem
        atlas_dir = out / atlas_name
        atlas_dir.mkdir(parents=True, exist_ok=True)
        cnt = 0
        for sp in meta.get('sprites', []):
            name = str(sp.get('name') or '').strip()
            rect = sp.get('rect')
            if not name or not rect or len(rect) != 4:
                continue
            x, y, w, h = [int(v) for v in rect]
            if w <= 0 or h <= 0:
                continue
            safe_name = ''.join(c if c.isalnum() or c in ('-', '_', '.') else '_' for c in name)
            crop = im.crop((x, y, min(im.width, x + w), min(im.height, y + h)))
            crop.save(atlas_dir / f'{safe_name}.png', format='PNG')
            cnt += 1
            sprites_written += 1
        atlases_done += 1
        details.append({'atlas': atlas_name, 'sprites': cnt, 'size': [im.width, im.height]})
    return {'atlases': atlases_done, 'sprites_written': sprites_written, 'details': details, 'output': str(out)}


def inspect_model_xnb(xnb_path: Path | str, game_root: Path | str | None = None):
    """Inspect a single 3D ``.xnb`` model without modifying anything: geometry, bones, clips, textures, hitboxes."""
    p = Path(xnb_path)
    payload = unpack_xnb(p.read_bytes())
    meta = xnb_geometry.parse_geometry(payload)
    try:
        tag = xnb_geometry.parse_model_tag(payload, meta, include_skinning=True)
    except Exception:
        tag = {}
    tex_names = []
    seen = set()
    for part in meta.get('parts', []):
        t = str(part.get('segment_label') or part.get('material') or part.get('texture') or '').strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            tex_names.append(t)
    matched = []
    if game_root:
        diff_map, mat_map = build_texture_lookup(game_root)
        try:
            reg = material_registry.extract_material_registry(game_root)
        except Exception:
            reg = {}
        for tn in tex_names:
            stem = Path(tn.replace('\\', '/')).stem.lower()
            res = material_registry.resolve_material_label(tn, reg) if reg else {'kind': 'standard_material', 'diffuse_stems': [stem], 'normal_stems': [stem]}
            d_stems = res.get('diffuse_stems') or [stem]
            n_stems = res.get('normal_stems') or [stem]
            dpath = next((diff_map[s] for s in d_stems if s in diff_map), None)
            mpath = next((mat_map[s] for s in n_stems if s in mat_map), None)
            matched.append({
                'texture': tn,
                'stem': stem,
                'resolution_kind': res.get('kind', 'standard_material'),
                'shader_class': res.get('shader_class', ''),
                'diffuse_path': str(dpath) if dpath else '',
                'material_normal_path': str(mpath) if mpath else '',
                'terrain_layers': res.get('terrain', {}).get('textures', []) if res.get('kind') == 'terrain_blend' else [],
            })
    skin = tag.get('skinning') or {}
    clips = skin.get('clips') or {}
    total_verts = sum(int(pt.get('vertex_count', 0)) for pt in meta.get('parts', []))
    total_tris = sum(int(pt.get('triangle_count', 0)) for pt in meta.get('parts', []))
    mesh_names = sorted({pt.get('mesh', '') for pt in meta.get('parts', [])})
    return {
        'path': str(p),
        'name': p.stem,
        'meshes': len(mesh_names),
        'mesh_names': mesh_names,
        'bones': len(meta.get('bones', [])),
        'vertices': total_verts,
        'triangles': total_tris,
        'has_normals': bool(meta.get('normal_element')),
        'has_skinning': bool(skin),
        'animation_clips': {k: {'duration': round(float(v.get('duration', 0)), 3), 'keyframes': len(v.get('keyframes', []))} for k, v in clips.items()},
        'textures': tex_names,
        'matched_textures': matched,
        'hardpoints': tag.get('hardpoints') or [],
        '_payload': payload,
    }


def export_model_textured(xnb_path: Path | str, game_root: Path | str, out_dir: Path | str, *, export_obj: bool = True, export_glb: bool = True, embed_textures: bool = True):
    """Export any game ``.xnb`` model to GLB 2.0 (with embedded diffuse + normal maps & animations) and/or OBJ+PNGs."""
    p = Path(xnb_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    info = inspect_model_xnb(p, game_root)
    payload = info['_payload']

    tex_png_bytes = {}
    norm_png_bytes = {}
    exported_tex = []
    for mt in info['matched_textures']:
        stem = mt['stem']
        if mt['diffuse_path']:
            try:
                im, _ = decode_texture_file(mt['diffuse_path'])
                png_b = _encode_png_bytes(im)
                tex_png_bytes[stem] = png_b
                tex_png_bytes[mt['texture'].lower()] = png_b
                tp = out / f'{stem}.png'
                tp.write_bytes(png_b)
                exported_tex.append(str(tp))
            except Exception:
                pass
        if mt['material_normal_path']:
            try:
                im, _ = decode_texture_file(mt['material_normal_path'])
                norm_im, rough_im, _ = split_material_channels(im)
                nb = _encode_png_bytes(norm_im)
                norm_png_bytes[stem] = nb
                norm_png_bytes[mt['texture'].lower()] = nb
                np = out / f'{stem}_normal.png'
                rp = out / f'{stem}_roughness.png'
                np.write_bytes(nb)
                rough_im.save(rp, format='PNG')
                exported_tex.extend([str(np), str(rp)])
            except Exception:
                pass

    result = {
        'name': p.stem,
        'vertices': info['vertices'],
        'triangles': info['triangles'],
        'animation_clips': list(info['animation_clips'].keys()),
        'exported_textures': exported_tex,
        'glb': '',
        'obj': '',
    }
    if export_glb:
        glb_path = out / f'{p.stem}.glb'
        xnb_geometry.export_glb(
            payload, glb_path,
            textures=tex_png_bytes if embed_textures else None,
            normal_textures=norm_png_bytes if embed_textures else None,
        )
        result['glb'] = str(glb_path)
    if export_obj:
        obj_path = out / f'{p.stem}.obj'
        xnb_geometry.export_obj(payload, obj_path)
        result['obj'] = str(obj_path)
    return result


def extract_lzcommon_data(game_root: Path | str, out_dir: Path | str):
    """Extract all JSON data tables from ``_lzcommon.wosb`` and copy ``en-US.lang`` localization."""
    import pyzipper
    from client_metadata import Metadata

    base = resolve_game_data_root(game_root)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    thera = next(base.rglob('TheraEngine.dll'), None)
    archive = next(base.rglob('_lzcommon.wosb'), None)
    if not thera or not archive:
        raise FileNotFoundError('Could not locate TheraEngine.dll and _lzcommon.wosb in game folder')
    pw = Metadata(thera).archive_password()
    extracted = 0
    data_dir = out / 'Data_JSON'
    data_dir.mkdir(parents=True, exist_ok=True)
    with pyzipper.AESZipFile(archive) as zf:
        zf.setpassword(pw)
        for name in zf.namelist():
            if name.endswith('/'):
                continue
            raw = zf.read(name)
            rel = Path(name)
            if name.lower().endswith('_j.xnb'):
                dest = data_dir / rel.with_suffix('.json')
            else:
                dest = data_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            extracted += 1
    loc_dir = out / 'Localization'
    loc_dir.mkdir(parents=True, exist_ok=True)
    loc_count = 0
    for lf in base.rglob('*.lang'):
        shutil.copy2(lf, loc_dir / lf.name)
        loc_count += 1
    return {'archive_files': extracted, 'localization_files': loc_count, 'data_dir': str(data_dir), 'localization_dir': str(loc_dir)}


def recreate_local_assets(
    game_root: Path | str,
    out_dir: Path | str,
    *,
    include_textures: bool = True,
    split_materials: bool = True,
    unpack_atlases: bool = True,
    include_shaders: bool = True,
    include_models: bool = True,
    include_data: bool = True,
    include_formulas: bool = True,
    include_audio: bool = False,
    progress=None,
    cancel: threading.Event | None = None,
):
    """Build a complete, organized local recreation workspace from your installed WoSB client.

    Everything is written to ``out_dir``; the game installation is strictly read-only.
    """
    base = resolve_game_data_root(game_root)
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    def _emit(frac, msg):
        if progress:
            try:
                progress(frac, msg)
            except Exception:
                pass

    def _cancelled():
        return bool(cancel and cancel.is_set())

    manifest = {
        'format': 'wosb-local-recreation-v1',
        'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'game_root': str(base),
        'output_dir': str(out),
        'counts': {},
        'errors': [],
    }

    # 1. Data tables & localization
    if include_data and not _cancelled():
        _emit(0.05, 'Extracting _lzcommon.wosb data tables and localization…')
        try:
            manifest['data'] = extract_lzcommon_data(base, out)
            manifest['counts']['data_tables'] = manifest['data']['archive_files']
            manifest['counts']['localization'] = manifest['data']['localization_files']
        except Exception as exc:
            manifest['errors'].append(f'data: {type(exc).__name__}: {exc}')

    # 2. Client formulas & enums
    if include_formulas and not _cancelled():
        _emit(0.12, 'Extracting verified combat, damage, hitbox, and economy formulas from Common.dll…')
        try:
            import client_inspector
            f_report = client_inspector.extract_all_formulas(base)
            f_dir = out / 'Formulas'
            f_dir.mkdir(parents=True, exist_ok=True)
            (f_dir / 'Client-Formulas.json').write_text(json.dumps(f_report, indent=2, ensure_ascii=False), encoding='utf-8')
            (f_dir / 'Client-Formulas.md').write_text(client_inspector.formulas_to_markdown(f_report), encoding='utf-8')
            manifest['counts']['formula_groups'] = len(f_report.get('sections', []))
        except Exception as exc:
            manifest['errors'].append(f'formulas: {type(exc).__name__}: {exc}')

    # 3. Shaders (all 32 D3D9 FX9 -> .fxb + .shader.json + .asm)
    if include_shaders and not _cancelled():
        shaders = shader_recovery.list_game_shaders(base)
        s_dir = out / 'Shaders'
        ok = 0
        for i, sh in enumerate(shaders):
            if _cancelled():
                break
            _emit(0.18 + 0.12 * (i / max(1, len(shaders))), f'Decoding shader {i+1}/{len(shaders)}: {sh["name"]}')
            try:
                shader_recovery.export_shader_bundle(sh['path'], s_dir)
                ok += 1
            except Exception as exc:
                manifest['errors'].append(f'shader {sh["name"]}: {exc}')
        manifest['counts']['shaders_decoded'] = ok

    # 4. Textures + PBR normal/roughness splits
    if include_textures and not _cancelled():
        tex_list = index_game_textures(base)
        t_dir = out / 'Textures'
        ok = mat_split = failed = 0
        total = max(1, len(tex_list))
        for i, item in enumerate(tex_list):
            if _cancelled():
                break
            if i % 10 == 0:
                _emit(0.30 + 0.35 * (i / total), f'Decoding texture {i+1}/{len(tex_list)}: {item["name"]}')
            try:
                res = export_texture_png(item['path'], t_dir, relative=item['relative'], split_materials=split_materials)
                ok += 1
                if res.get('normal_png'):
                    mat_split += 1
            except Exception:
                failed += 1
        manifest['counts']['textures_exported'] = ok
        manifest['counts']['material_maps_split'] = mat_split
        manifest['counts']['textures_skipped'] = failed

    # 4b. Unpack packed UI sprite atlases + export material/terrain/sail-normal registry + plain-text XNBs
    reg = {}
    if not _cancelled():
        try:
            reg = material_registry.extract_material_registry(base)
            (out / 'Materials-Registry.json').write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding='utf-8')
            manifest['counts']['materials_registered'] = reg.get('material_count', 0)
            manifest['counts']['terrains_registered'] = reg.get('terrain_count', 0)
            manifest['counts']['sail_normal_links'] = reg.get('sail_normal_links_count', 0)
        except Exception as exc:
            manifest['errors'].append(f'material_registry: {exc}')
        # Export plain-text XNBs & loadingev.bin
        misc_dir = out / 'Misc_Text'
        for rel_t in ('CommonData/authors.xnb', 'Data/ModelTextures/Lod0/Sailes/SailNormalsLinking.xnb', 'loadingev.bin'):
            tp = base / rel_t
            if tp.is_file():
                misc_dir.mkdir(parents=True, exist_ok=True)
                suf = '.json' if tp.suffix == '.bin' else '.txt'
                (misc_dir / (tp.stem + suf)).write_bytes(tp.read_bytes())
    if unpack_atlases and not _cancelled():
        _emit(0.62, 'Unpacking packed GUI sprite atlases into named PNGs…')
        try:
            ares = unpack_sprite_atlases(base, out / 'Textures' / 'Atlases')
            manifest['counts']['atlas_sprites_unpacked'] = ares['sprites_written']
            manifest['atlases'] = ares['details']
        except Exception as exc:
            manifest['errors'].append(f'atlases: {exc}')

    # 5. 3D Models (GLB + OBJ)
    if include_models and not _cancelled():
        from collections import OrderedDict
        models = index_game_models(base)
        m_dir = out / 'Models'
        t_dir = out / 'Textures'
        diff_map, mat_map = build_texture_lookup(base)
        _diff_cache: OrderedDict[str, bytes] = OrderedDict()
        _norm_cache: OrderedDict[str, bytes] = OrderedDict()

        def _get_diffuse_png(src_path: Path) -> bytes | None:
            key = str(src_path)
            if key in _diff_cache:
                _diff_cache.move_to_end(key)
                return _diff_cache[key]
            # Reuse PNG already exported in step 4 if present
            try:
                rel_p = src_path.relative_to(base)
                cand = (t_dir / rel_p).with_suffix('.png')
                if cand.is_file():
                    data = cand.read_bytes()
                    _diff_cache[key] = data
                    if len(_diff_cache) > 128:
                        _diff_cache.popitem(last=False)
                    return data
            except Exception:
                pass
            try:
                im, _ = decode_texture_file(src_path)
                data = _encode_png_bytes(im)
                _diff_cache[key] = data
                if len(_diff_cache) > 128:
                    _diff_cache.popitem(last=False)
                return data
            except Exception:
                return None

        def _get_normal_png(src_path: Path) -> bytes | None:
            key = str(src_path)
            if key in _norm_cache:
                _norm_cache.move_to_end(key)
                return _norm_cache[key]
            try:
                rel_p = src_path.relative_to(base)
                cand = (t_dir / rel_p).with_name(rel_p.stem + '_normal.png')
                if cand.is_file():
                    data = cand.read_bytes()
                    _norm_cache[key] = data
                    if len(_norm_cache) > 128:
                        _norm_cache.popitem(last=False)
                    return data
            except Exception:
                pass
            try:
                im, _ = decode_texture_file(src_path)
                n_im, _, _ = split_material_channels(im)
                data = _encode_png_bytes(n_im)
                _norm_cache[key] = data
                if len(_norm_cache) > 128:
                    _norm_cache.popitem(last=False)
                return data
            except Exception:
                return None

        ok = failed = animated = 0
        total = max(1, len(models))
        for i, item in enumerate(models):
            if _cancelled():
                break
            if i % 5 == 0:
                _emit(0.65 + 0.30 * (i / total), f'Exporting model {i+1}/{len(models)}: {item["name"]}')
            try:
                rel_dir = (m_dir / Path(item['relative']).parent)
                rel_dir.mkdir(parents=True, exist_ok=True)
                payload = unpack_xnb(Path(item['path']).read_bytes())
                meta = xnb_geometry.parse_geometry(payload)
                try:
                    tag = xnb_geometry.parse_model_tag(payload, meta, include_skinning=True)
                except Exception:
                    tag = {}
                if tag.get('skinning', {}).get('clips'):
                    animated += 1
                # Auto-embed paired diffuse + normal textures (including TERRAIN1..28 & SailNormalsLinking)
                tex_b, norm_b = {}, {}
                for pt in meta.get('parts', []):
                    mat_label = str(pt.get('segment_label') or pt.get('material') or pt.get('texture') or '').strip()
                    if not mat_label:
                        continue
                    stem = Path(mat_label.replace('\\', '/')).stem.lower()
                    res = material_registry.resolve_material_label(mat_label, reg) if reg else {'diffuse_stems': [stem], 'normal_stems': [stem]}
                    d_src = next((diff_map[s] for s in res.get('diffuse_stems', [stem]) if s in diff_map), None)
                    n_src = next((mat_map[s] for s in res.get('normal_stems', [stem]) if s in mat_map), None)
                    if stem not in tex_b and d_src is not None:
                        b = _get_diffuse_png(d_src)
                        if b:
                            tex_b[stem] = b
                    if stem not in norm_b and n_src is not None:
                        b = _get_normal_png(n_src)
                        if b:
                            norm_b[stem] = b
                glb_path = rel_dir / f'{item["name"]}.glb'
                xnb_geometry.export_glb(payload, glb_path, textures=tex_b or None, normal_textures=norm_b or None)
                ok += 1
            except Exception:
                failed += 1
        manifest['counts']['models_glb_exported'] = ok
        manifest['counts']['models_animated'] = animated
        manifest['counts']['models_skipped'] = failed

    # 6. Optional XACT audio (.xwb -> .wav)
    if include_audio and not _cancelled():
        _emit(0.95, 'Extracting audio wave banks (.xwb -> .wav)…')
        try:
            import datamine
            a_dir = out / 'Audio'
            wavs = 0
            for xwb in base.rglob('*.xwb'):
                if _cancelled():
                    break
                r = datamine.extract_wave_bank(xwb, a_dir / xwb.stem)
                wavs += int(r.get('wavs_written', 0))
            manifest['counts']['audio_wavs'] = wavs
        except Exception as exc:
            manifest['errors'].append(f'audio: {type(exc).__name__}: {exc}')

    manifest['cancelled'] = _cancelled()
    m_path = out / 'Recreation-Manifest.json'
    m_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    _emit(1.0, 'Local recreation complete!')
    return manifest, str(m_path)
