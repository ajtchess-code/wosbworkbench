"""Interactive Asset Studio (Textures, Shaders, Models, Local Recreation) and
Client Code & Formula Inspector views for WoSB Workbench.

All widgets use standard tkinter/ttk APIs compatible with tests/fake_tk.py.
Every operation against the game installation is strictly read-only.
"""
from __future__ import annotations

import json
import math
import os
import threading
import tkinter as tk
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from workbench_db import home, slugify
import asset_recreator
import client_inspector
import deep_datamine
import patch_diff
import extended_exporters
import shader_recovery

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None


def _default_game_root(app) -> str:
    try:
        roots = app._known_installs()
        for r in roots:
            p = asset_recreator.resolve_game_data_root(r)
            if (p / 'Data').is_dir() or (p / 'CommonData').is_dir():
                return str(p)
        if roots:
            return str(roots[0])
    except Exception:
        pass
    for cand in (
        r'C:\Games\World of Sea Battle\default\game',
        r'C:\Program Files (x86)\Steam\steamapps\common\World of Sea Battle',
    ):
        if Path(cand).is_dir():
            return cand
    return ''


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f'{n} B'
    if n < 1024 * 1024:
        return f'{n / 1024:.1f} KB'
    return f'{n / (1024 * 1024):.2f} MB'


class AssetStudioView:
    """Unified visual workspace for Textures, Shaders, 3D Models/GLB, and Local Recreation."""

    def __init__(self, app, parent, colors):
        self.app = app
        self.parent = parent
        self.C = colors
        self.game_root_var = tk.StringVar(value=_default_game_root(app))
        self._textures = []
        self._filtered_textures = []
        self._current_tex_image = None
        self._current_tex_info = None
        self._photo_ref = None
        self._shaders = []
        self._current_shader = None
        self._models = []
        self._filtered_models = []
        self._current_model = None
        self._recreate_cancel = None
        self._build()

    def _text_box(self, parent, **kwargs):
        kwargs.setdefault('wrap', 'none')
        return tk.Text(
            parent,
            bg=self.C['PANEL'],
            fg=self.C['TEXT'],
            insertbackground=self.C['TEXT'],
            selectbackground=self.C['TEXT_SELECT'],
            relief='flat',
            borderwidth=8,
            font=('Consolas', 10),
            **kwargs,
        )

    def _build(self):
        self.app._heading(
            self.parent,
            'Asset Studio — Textures, Shaders, Models & Local Recreation',
            'Preview and export actual game textures (with PBR normal/roughness splits), inspect decoded D3D9 FX9 shaders, export textured 3D GLB models, or mirror the full client locally.',
        )
        top = ttk.Frame(self.parent)
        top.pack(fill='x', pady=(0, 8))
        ttk.Label(top, text='Game client folder:').pack(side='left', padx=(0, 8))
        ttk.Entry(top, textvariable=self.game_root_var).pack(side='left', fill='x', expand=True)
        ttk.Button(top, text='Browse', style='Small.TButton', command=self._browse_root).pack(side='left', padx=(6, 0))
        ttk.Button(top, text='Scan All Assets', style='Accent.TButton', command=self.scan_all).pack(side='left', padx=(8, 0))

        self.nb = ttk.Notebook(self.parent)
        self.nb.pack(fill='both', expand=True)

        self.tab_tex = ttk.Frame(self.nb, padding=8)
        self.tab_sh = ttk.Frame(self.nb, padding=8)
        self.tab_mod = ttk.Frame(self.nb, padding=8)
        self.tab_rec = ttk.Frame(self.nb, padding=8)

        self.nb.add(self.tab_tex, text='  Textures & Materials  ')
        self.nb.add(self.tab_sh, text='  Shaders (FX9 / ASM)  ')
        self.nb.add(self.tab_mod, text='  3D Models & GLB  ')
        self.nb.add(self.tab_rec, text='  Recreate Locally  ')

        self._build_textures_tab(self.tab_tex)
        self._build_shaders_tab(self.tab_sh)
        self._build_models_tab(self.tab_mod)
        self._build_recreate_tab(self.tab_rec)

    def _browse_root(self):
        d = filedialog.askdirectory(title='Select WoSB game folder (e.g. default/game)', parent=self.app.root)
        if d:
            self.game_root_var.set(str(asset_recreator.resolve_game_data_root(d)))

    def _root(self) -> str:
        val = self.game_root_var.get().strip()
        if not val:
            val = _default_game_root(self.app)
            self.game_root_var.set(val)
        return val

    def scan_all(self):
        self._scan_textures()
        self._scan_shaders()
        self._scan_models()

    # ------------------------------------------------------------ Tab 1: Textures
    def _build_textures_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Filter:').pack(side='left', padx=(0, 6))
        self.tex_q = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.tex_q, width=28)
        ent.pack(side='left', padx=(0, 8))
        ent.bind('<KeyRelease>', lambda _e: self._filter_textures())
        ttk.Label(bar, text='Category:').pack(side='left', padx=(0, 6))
        self.tex_cat = tk.StringVar(value='All')
        self.tex_cat_box = ttk.Combobox(
            bar, textvariable=self.tex_cat, state='readonly', width=26,
            values=['All', 'Ship & Model Textures', 'Material Normal/Gloss Maps', 'UI & Icons',
                    'World & Islands', 'Effects & Particles', 'Sky & Water', 'Fonts (SpriteFont)', 'Other Textures'],
        )
        self.tex_cat_box.pack(side='left', padx=(0, 8))
        self.tex_cat_box.bind('<<ComboboxSelected>>', lambda _e: self._filter_textures())
        ttk.Button(bar, text='Scan Textures', style='Small.TButton', command=self._scan_textures).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Export Selected PNG', style='Accent.TButton', command=self._export_selected_texture).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Export Filtered…', style='Small.TButton', command=self._export_filtered_textures).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Unpack UI Atlases…', style='Small.TButton', command=self._unpack_atlases).pack(side='left')

        self.tex_count_var = tk.StringVar(value='Click "Scan Textures" (or "Scan All Assets") to index game textures.')
        ttk.Label(parent, textvariable=self.tex_count_var, style='Muted.TLabel').pack(anchor='w', pady=(0, 4))

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)

        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=5)
        pane.add(right, weight=4)

        self.tex_tree = ttk.Treeview(left, columns=('name', 'category', 'size', 'path'), show='headings', height=18)
        for col, w in (('name', 200), ('category', 170), ('size', 80), ('path', 260)):
            self.tex_tree.heading(col, text=col.title())
            self.tex_tree.column(col, width=w)
        ys = ttk.Scrollbar(left, orient='vertical', command=self.tex_tree.yview)
        self.tex_tree.configure(yscrollcommand=ys.set)
        self.tex_tree.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.tex_tree.bind('<<TreeviewSelect>>', self._on_texture_select)

        ctrl = ttk.Frame(right)
        ctrl.pack(fill='x', padx=(10, 0), pady=(0, 6))
        ttk.Label(ctrl, text='Channel preview:').pack(side='left', padx=(0, 6))
        self.tex_channel = tk.StringVar(value='RGBA')
        ch_box = ttk.Combobox(
            ctrl, textvariable=self.tex_channel, state='readonly', width=24,
            values=['RGBA', 'RGB (No Alpha)', 'Alpha Channel', 'Normal Map (RGB)', 'Roughness (255 - Alpha)'],
        )
        ch_box.pack(side='left')
        ch_box.bind('<<ComboboxSelected>>', lambda _e: self._render_tex_preview())

        self.tex_preview_canvas = tk.Canvas(right, bg='#1a202c', highlightthickness=1, highlightbackground=self.C['BORDER'], height=360)
        self.tex_preview_canvas.pack(fill='both', expand=True, padx=(10, 0))
        self.tex_meta_var = tk.StringVar(value='Select a texture on the left to decode and preview it live.')
        ttk.Label(right, textvariable=self.tex_meta_var, style='Muted.TLabel', wraplength=420, justify='left').pack(anchor='w', padx=(10, 0), pady=(6, 0))

    def _scan_textures(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Asset Studio', 'Set a valid WoSB game folder first.', kind='warning')
        def task(_ctx=None):
            return asset_recreator.index_game_textures(root)
        def done(items):
            self._textures = items
            self._filter_textures()
        self.app._run_async(task, done, 'Indexing game textures…')

    def _filter_textures(self):
        q = self.tex_q.get().strip().lower()
        cat = self.tex_cat.get()
        terms = [t for t in q.split() if t]
        out = []
        for it in self._textures:
            if cat != 'All' and it['category'] != cat:
                continue
            hay = f'{it["name"]} {it["relative"]} {it["category"]}'.lower()
            if terms and not all(t in hay for t in terms):
                continue
            out.append(it)
        self._filtered_textures = out
        for child in self.tex_tree.get_children():
            self.tex_tree.delete(child)
        for i, it in enumerate(out[:1500]):
            self.tex_tree.insert('', 'end', iid=str(i), values=(it['name'], it['category'], _fmt_bytes(it['size']), it['relative']))
        mats = sum(1 for x in out if x['is_material_map'])
        shown = min(len(out), 1500)
        self.tex_count_var.set(f'Showing {shown:,} of {len(out):,} matching textures ({len(self._textures):,} total · {mats:,} normal/gloss material maps).')

    def _on_texture_select(self, _e=None):
        sel = self.tex_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx >= len(self._filtered_textures):
            return
        item = self._filtered_textures[idx]
        def task(_ctx=None):
            return asset_recreator.decode_texture_file(item['path'])
        def done(res):
            im, info = res
            self._current_tex_image = im
            self._current_tex_info = {**item, **info}
            self.tex_meta_var.set(
                f"{info.get('name')}  ·  {info.get('Width')}×{info.get('Height')}  ·  "
                f"{info.get('format_name')}  ·  Mips: {info.get('MipLevels', 1)}  ·  "
                f"{'PBR Normal+Gloss Material Map' if info.get('is_material_map') else info.get('asset_type', 'Texture2D')}\n"
                f"Source: {item['relative']}"
            )
            self._render_tex_preview()
        self.app._run_async(task, done, f'Decoding {item["name"]}…')

    def _render_tex_preview(self):
        im = self._current_tex_image
        if im is None or Image is None:
            return
        mode = self.tex_channel.get()
        try:
            if mode == 'RGB (No Alpha)':
                disp = im.convert('RGB')
            elif mode == 'Alpha Channel':
                disp = im.convert('RGBA').split()[3].convert('RGB')
            elif mode == 'Normal Map (RGB)':
                norm, _, _ = asset_recreator.split_material_channels(im)
                disp = norm
            elif mode == 'Roughness (255 - Alpha)':
                _, rough, _ = asset_recreator.split_material_channels(im)
                disp = rough.convert('RGB')
            else:
                disp = im.convert('RGBA')
            cw = max(240, self.tex_preview_canvas.winfo_width() - 16)
            ch = max(240, self.tex_preview_canvas.winfo_height() - 16)
            disp = disp.copy()
            disp.thumbnail((cw, ch))
            if ImageTk is not None:
                photo = ImageTk.PhotoImage(disp)
                self._photo_ref = photo
                self.tex_preview_canvas.delete('all')
                self.tex_preview_canvas.create_image(cw // 2 + 8, ch // 2 + 8, image=photo, anchor='center')
        except Exception:
            pass

    def _export_selected_texture(self):
        if not self._current_tex_info:
            return self.app._notice('Export texture', 'Select a texture first.')
        info = self._current_tex_info
        out = filedialog.askdirectory(title='Folder to export PNG texture(s)', initialdir=str(home() / 'Exports'), parent=self.app.root)
        if not out:
            return
        def task(_ctx=None):
            return asset_recreator.export_texture_png(info['path'], out, relative=info['relative'], split_materials=True)
        def done(res):
            extra = ' (+ _normal.png & _roughness.png)' if res.get('normal_png') else ''
            self.app._notice('Texture exported', f"Saved to {res['png']}{extra}", kind='success')
        self.app._run_async(task, done, 'Exporting texture PNG…')

    def _export_filtered_textures(self):
        items = list(self._filtered_textures)
        if not items:
            return self.app._notice('Export textures', 'No textures in current filter.')
        if not messagebox.askyesno(
            'Export filtered textures',
            f'Export all {len(items):,} currently filtered textures to PNG (and auto-split *.material.xnb normal/roughness maps)?',
            parent=self.app.root,
        ):
            return
        out = filedialog.askdirectory(title='Destination folder for PNG textures', parent=self.app.root)
        if not out:
            return
        def task(ctx):
            ok = split = fail = 0
            for i, it in enumerate(items):
                if i % 8 == 0:
                    ctx.progress(i / max(1, len(items)), f'Exporting {i+1}/{len(items)}: {it["name"]}')
                try:
                    r = asset_recreator.export_texture_png(it['path'], out, relative=it['relative'], split_materials=True)
                    ok += 1
                    if r.get('normal_png'):
                        split += 1
                except Exception:
                    fail += 1
            return {'exported': ok, 'material_maps_split': split, 'skipped': fail, 'output': out}
        def done(res):
            self.app._notice('Textures exported', f"Exported {res['exported']:,} PNGs ({res['material_maps_split']:,} PBR normal/roughness splits, {res['skipped']} skipped) to {res['output']}", kind='success')
        self.app._run_async(task, done, f'Exporting {len(items):,} textures…')

    def _unpack_atlases(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Unpack UI Atlases', 'Set a valid WoSB game folder first.', kind='warning')
        out = filedialog.askdirectory(title='Folder to unpack all UI sprite atlases into named PNGs', parent=self.app.root)
        if not out:
            return
        def task(_ctx=None):
            return asset_recreator.unpack_sprite_atlases(root, out)
        def done(res):
            self.app._notice('UI Atlases unpacked', f"Unpacked {res['sprites_written']:,} named sprites from {res['atlases']} atlases to {res['output']}", kind='success')
        self.app._run_async(task, done, 'Unpacking UI sprite atlases…')

    # ------------------------------------------------------------ Tab 2: Shaders
    def _build_shaders_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Button(bar, text='Scan Game Shaders', style='Accent.TButton', command=self._scan_shaders).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Export Selected (.fxb + .json + .asm)', style='Small.TButton', command=self._export_selected_shader).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Export ALL Shaders…', style='Small.TButton', command=self._export_all_shaders).pack(side='left', padx=(0, 12))
        ttk.Label(bar, text='Find in ASM:').pack(side='left', padx=(0, 4))
        self.sh_find_var = tk.StringVar()
        fent = ttk.Entry(bar, textvariable=self.sh_find_var, width=22)
        fent.pack(side='left')
        fent.bind('<Return>', lambda _e: self._find_in_shader_asm())
        ttk.Button(bar, text='Find', style='Small.TButton', command=self._find_in_shader_asm).pack(side='left', padx=(4, 0))

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=3)
        pane.add(right, weight=6)

        self.sh_tree = ttk.Treeview(left, columns=('name', 'size'), show='headings', height=18)
        self.sh_tree.heading('name', text='Shader (.xnb)')
        self.sh_tree.heading('size', text='Size')
        self.sh_tree.column('name', width=220)
        self.sh_tree.column('size', width=70)
        ys = ttk.Scrollbar(left, orient='vertical', command=self.sh_tree.yview)
        self.sh_tree.configure(yscrollcommand=ys.set)
        self.sh_tree.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.sh_tree.bind('<<TreeviewSelect>>', self._on_shader_select)

        self.sh_nb = ttk.Notebook(right)
        self.sh_nb.pack(fill='both', expand=True, padx=(8, 0))
        f1, f2, f3 = ttk.Frame(self.sh_nb), ttk.Frame(self.sh_nb), ttk.Frame(self.sh_nb)
        self.sh_nb.add(f1, text='Parameters & Samplers')
        self.sh_nb.add(f2, text='Techniques & Render States')
        self.sh_nb.add(f3, text='SM 2.0/3.0 Assembly (CTAB)')
        self.sh_params_txt = self._text_box(f1, wrap='word')
        self.sh_params_txt.pack(fill='both', expand=True)
        self.sh_tech_txt = self._text_box(f2, wrap='word')
        self.sh_tech_txt.pack(fill='both', expand=True)
        self.sh_asm_txt = self._text_box(f3, wrap='none')
        self.sh_asm_txt.pack(fill='both', expand=True)

    def _scan_shaders(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Shaders', 'Set a valid WoSB game folder first.', kind='warning')
        def task(_ctx=None):
            return shader_recovery.list_game_shaders(root)
        def done(items):
            self._shaders = items
            for child in self.sh_tree.get_children():
                self.sh_tree.delete(child)
            for i, sh in enumerate(items):
                self.sh_tree.insert('', 'end', iid=str(i), values=(sh['name'], _fmt_bytes(sh['size'])))
            self.app._status(f'Indexed {len(items)} game shader XNBs')
        self.app._run_async(task, done, 'Scanning game shaders…')

    def _on_shader_select(self, _e=None):
        sel = self.sh_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx >= len(self._shaders):
            return
        sh = self._shaders[idx]
        def task(_ctx=None):
            meta, _compiled = shader_recovery.decode_shader_full(sh['path'])
            return meta
        def done(meta):
            self._current_shader = {**sh, **meta}
            pfx = meta.get('parsed_fx') or {}
            # Parameters & Samplers
            plines = [
                f"Shader: {sh['name']} ({sh['relative']})",
                f"Compiled FX9 size: {_fmt_bytes(meta.get('compiled_effect_size', 0))}  |  "
                f"Parameters: {meta.get('parameter_count', 0)}  |  Techniques: {meta.get('technique_count', 0)}  |  "
                f"Shader Programs: {meta.get('program_count', 0)}",
                '',
                '=== PARAMETERS & SAMPLERS ===',
            ]
            for p in pfx.get('parameters', []):
                sem = f" : {p['semantic']}" if p.get('semantic') else ''
                plines.append(f"  {p.get('type','?'):14s} {p.get('name','?')}{sem}")
            self.sh_params_txt.delete('1.0', 'end')
            self.sh_params_txt.insert('1.0', '\n'.join(plines))
            # Techniques & Render States
            tlines = ['=== TECHNIQUES, PASSES & RENDER STATES ===', '']
            for t in pfx.get('techniques', []):
                tlines.append(f"technique {t.get('name', '?')}:")
                for ps in t.get('passes', []):
                    tlines.append(f"  pass {ps.get('name', '?')}:")
                    for st in ps.get('states', []):
                        tlines.append(f"    {st.get('name', st.get('state', '?'))} = {st.get('value', '')}")
                tlines.append('')
            self.sh_tech_txt.delete('1.0', 'end')
            self.sh_tech_txt.insert('1.0', '\n'.join(tlines))
            # Disassembly
            asm = meta.get('asm_text') or '// No D3D9 shader bytecode decoded.'
            self.sh_asm_txt.delete('1.0', 'end')
            self.sh_asm_txt.insert('1.0', asm[:300000] + ('\n// ... truncated for display; use Export Selected for full .asm' if len(asm) > 300000 else ''))
        self.app._run_async(task, done, f'Decoding {sh["name"]}…')

    def _find_in_shader_asm(self):
        needle = self.sh_find_var.get().strip()
        if not needle:
            return
        self.sh_nb.select(2)
        try:
            pos = self.sh_asm_txt.search(needle, 'insert', nocase=True, stopindex='end')
            if not pos:
                pos = self.sh_asm_txt.search(needle, '1.0', nocase=True, stopindex='end')
            if pos:
                self.sh_asm_txt.mark_set('insert', f'{pos}+{len(needle)}c')
                self.sh_asm_txt.see(pos)
        except Exception:
            pass

    def _export_selected_shader(self):
        if not self._current_shader:
            return self.app._notice('Export shader', 'Select a shader first.')
        out = filedialog.askdirectory(title='Folder to export shader bundle (.fxb + .json + .asm)', parent=self.app.root)
        if not out:
            return
        sh_path = self._current_shader['path']
        def task(_ctx=None):
            return shader_recovery.export_shader_bundle(sh_path, out)
        def done(res):
            self.app._notice('Shader exported', f"Exported:\n{res['fxb']}\n{res['json']}\n{res['asm']}", kind='success')
        self.app._run_async(task, done, 'Exporting shader bundle…')

    def _export_all_shaders(self):
        if not self._shaders:
            self._scan_shaders()
            return
        out = filedialog.askdirectory(title='Folder to export ALL decoded shaders', parent=self.app.root)
        if not out:
            return
        shaders = list(self._shaders)
        def task(ctx):
            ok = 0
            for i, sh in enumerate(shaders):
                ctx.progress(i / max(1, len(shaders)), f'Exporting {sh["name"]}…')
                try:
                    shader_recovery.export_shader_bundle(sh['path'], out)
                    ok += 1
                except Exception:
                    pass
            return ok
        def done(ok):
            self.app._notice('Shaders exported', f'Decoded and exported {ok}/{len(shaders)} shaders (.fxb + .shader.json + .asm) to {out}', kind='success')
        self.app._run_async(task, done, 'Exporting all shaders…')

    # ------------------------------------------------------------ Tab 3: 3D Models & GLB
    def _build_models_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Filter:').pack(side='left', padx=(0, 6))
        self.mod_q = tk.StringVar()
        ment = ttk.Entry(bar, textvariable=self.mod_q, width=28)
        ment.pack(side='left', padx=(0, 8))
        ment.bind('<KeyRelease>', lambda _e: self._filter_models())
        ttk.Label(bar, text='Category:').pack(side='left', padx=(0, 6))
        self.mod_cat = tk.StringVar(value='All')
        mcat = ttk.Combobox(
            bar, textvariable=self.mod_cat, state='readonly', width=24,
            values=['All', 'Ships', 'Weapons & Cannons', 'Forts, Ports & Buildings',
                    'Islands & Environment', 'Characters & Wildlife', 'Ship Hitbox Meshes', 'Other Models'],
        )
        mcat.pack(side='left', padx=(0, 8))
        mcat.bind('<<ComboboxSelected>>', lambda _e: self._filter_models())
        ttk.Button(bar, text='Scan Models', style='Small.TButton', command=self._scan_models).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Export Textured GLB + PNGs', style='Accent.TButton', command=self._export_selected_model).pack(side='left')

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=5)
        pane.add(right, weight=4)

        self.mod_tree = ttk.Treeview(left, columns=('name', 'category', 'size', 'path'), show='headings', height=18)
        for col, w in (('name', 200), ('category', 165), ('size', 80), ('path', 250)):
            self.mod_tree.heading(col, text=col.title())
            self.mod_tree.column(col, width=w)
        ys = ttk.Scrollbar(left, orient='vertical', command=self.mod_tree.yview)
        self.mod_tree.configure(yscrollcommand=ys.set)
        self.mod_tree.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.mod_tree.bind('<<TreeviewSelect>>', self._on_model_select)

        self.mod_detail = self._text_box(right, wrap='word')
        self.mod_detail.pack(fill='both', expand=True, padx=(8, 0))
        self.mod_detail.insert('1.0', 'Click "Scan Models" to list all 3D XNB models (ships, cannons, forts, islands, animated crew/birds).\n\nSelect any model to inspect its vertex count, true normals, skeletal animation clips, hardpoints, and linked diffuse + normal/gloss textures.')

    def _scan_models(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Models', 'Set a valid WoSB game folder first.', kind='warning')
        def task(_ctx=None):
            return asset_recreator.index_game_models(root)
        def done(items):
            self._models = items
            self._filter_models()
        self.app._run_async(task, done, 'Indexing 3D models…')

    def _filter_models(self):
        q = self.mod_q.get().strip().lower()
        cat = self.mod_cat.get()
        terms = [t for t in q.split() if t]
        out = []
        for it in self._models:
            if cat != 'All' and it['category'] != cat:
                continue
            hay = f'{it["name"]} {it["relative"]} {it["category"]}'.lower()
            if terms and not all(t in hay for t in terms):
                continue
            out.append(it)
        self._filtered_models = out
        for child in self.mod_tree.get_children():
            self.mod_tree.delete(child)
        for i, it in enumerate(out[:1500]):
            self.mod_tree.insert('', 'end', iid=str(i), values=(it['name'], it['category'], _fmt_bytes(it['size']), it['relative']))

    def _on_model_select(self, _e=None):
        sel = self.mod_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx >= len(self._filtered_models):
            return
        item = self._filtered_models[idx]
        root = self._root()
        def task(_ctx=None):
            info = asset_recreator.inspect_model_xnb(item['path'], root)
            info.pop('_payload', None)
            return info
        def done(info):
            self._current_model = {**item, **info}
            lines = [
                f"Model: {info['name']}  ({item['relative']})",
                f"Meshes: {info['meshes']}  |  Bones: {info['bones']}  |  Vertices: {info['vertices']:,}  |  Triangles: {info['triangles']:,}",
                f"True Vertex Normals: {'Yes' if info['has_normals'] else 'No'}  |  Skeletal Skinning: {'Yes' if info['has_skinning'] else 'No'}  |  Hardpoints: {len(info['hardpoints'])}",
                '',
            ]
            if info['animation_clips']:
                lines.append(f"=== ANIMATION CLIPS ({len(info['animation_clips'])}) ===")
                for cname, cdata in info['animation_clips'].items():
                    lines.append(f"  • {cname}: {cdata['duration']}s ({cdata['keyframes']} keyframes)")
                lines.append('')
            lines.append(f"=== LINKED TEXTURES & NORMAL MAPS ({len(info['matched_textures'])}) ===")
            for mt in info['matched_textures']:
                d = 'Diffuse FOUND' if mt['diffuse_path'] else 'diffuse missing'
                n = 'Normal/Gloss FOUND' if mt['material_normal_path'] else 'no normal map'
                lines.append(f"  • {mt['texture']}  [{d} · {n}]")
            if info['mesh_names']:
                lines += ['', f"=== MESH PARTS ({len(info['mesh_names'])}) ===", ', '.join(info['mesh_names'][:40])]
            self.mod_detail.delete('1.0', 'end')
            self.mod_detail.insert('1.0', '\n'.join(lines))
        self.app._run_async(task, done, f'Inspecting {item["name"]}…')

    def _export_selected_model(self):
        if not self._current_model:
            return self.app._notice('Export model', 'Select a 3D model first.')
        out = filedialog.askdirectory(title='Folder to export textured GLB + OBJ + PNGs', parent=self.app.root)
        if not out:
            return
        mpath = self._current_model['path']
        mname = self._current_model['name']
        root = self._root()
        def task(_ctx=None):
            return asset_recreator.export_model_textured(mpath, root, Path(out) / mname, export_obj=True, export_glb=True, embed_textures=True)
        def done(res):
            self.app._notice(
                'Model exported',
                f"Exported {res['name']} ({res['triangles']:,} tris, {len(res['exported_textures'])} texture files, {len(res['animation_clips'])} animations)\nGLB: {res['glb']}",
                kind='success',
            )
        self.app._run_async(task, done, f'Exporting textured GLB for {mname}…')

    # ------------------------------------------------------------ Tab 4: Recreate Locally
    def _build_recreate_tab(self, parent):
        ttk.Label(
            parent,
            text='Build a clean, self-contained local mirror of your WoSB client assets (textures as PNG, PBR normal/roughness maps, decoded FX9 shaders, textured GLB models, JSON data tables, and verified client formulas) so you can inspect or recreate scenes locally in Blender, Godot, Unity, or Three.js.',
            style='Muted.TLabel', wraplength=980, justify='left',
        ).pack(anchor='w', pady=(0, 10))

        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(0, 8))
        ttk.Label(row, text='Output folder:').pack(side='left', padx=(0, 8))
        self.rec_out_var = tk.StringVar(value=str(home() / 'LocalRecreation'))
        ttk.Entry(row, textvariable=self.rec_out_var).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='Browse', style='Small.TButton', command=lambda: self.app._browse_dir(self.rec_out_var)).pack(side='left', padx=(6, 0))

        self.rec_tex = tk.BooleanVar(value=True)
        self.rec_split = tk.BooleanVar(value=True)
        self.rec_atlases = tk.BooleanVar(value=True)
        self.rec_sh = tk.BooleanVar(value=True)
        self.rec_mod = tk.BooleanVar(value=True)
        self.rec_data = tk.BooleanVar(value=True)
        self.rec_form = tk.BooleanVar(value=True)
        self.rec_audio = tk.BooleanVar(value=False)

        opts = ttk.LabelFrame(parent, text='What to extract & recreate locally', padding=10)
        opts.pack(fill='x', pady=(0, 10))
        for label, var in (
            ('All game textures as PNG (ships, sails, icons, terrain, sky, UI)', self.rec_tex),
            ('Split *.material.xnb into PBR *_normal.png + *_roughness.png maps (411 maps)', self.rec_split),
            ('Unpack all 5 UI sprite atlases (*.atlas.json -> individual named PNG sprites)', self.rec_atlases),
            ('All Direct3D 9 FX9 shaders (.fxb + .shader.json + CTAB-annotated .asm)', self.rec_sh),
            ('All 3D models as Textured GLB 2.0 (diffuse, normal, TERRAIN1..28, sails & animations)', self.rec_mod),
            ('All _lzcommon.wosb game data tables (JSON), Material Registry & localization (.lang)', self.rec_data),
            ('Extracted client formulas & enums from Common.dll (Markdown + JSON)', self.rec_form),
            ('Extract XACT audio wave banks (.xwb -> .wav)', self.rec_audio),
        ):
            ttk.Checkbutton(opts, text=label, variable=var).pack(anchor='w', pady=2)

        btns = ttk.Frame(parent)
        btns.pack(fill='x', pady=(0, 8))
        self.rec_start_btn = ttk.Button(btns, text='Recreate Game Assets Locally', style='Accent.TButton', command=self._start_recreate)
        self.rec_start_btn.pack(side='left')
        self.rec_stop_btn = ttk.Button(btns, text='Stop', state='disabled', command=self._stop_recreate)
        self.rec_stop_btn.pack(side='left', padx=8)
        ttk.Button(btns, text='Open Output Folder', command=lambda: self.app._open_path(Path(self.rec_out_var.get()))).pack(side='left')

        self.rec_status_var = tk.StringVar(value='Ready. Strictly read-only on your game install.')
        ttk.Label(parent, textvariable=self.rec_status_var).pack(anchor='w', pady=(4, 4))
        self.rec_prog = ttk.Progressbar(parent, orient='horizontal', mode='determinate', maximum=100)
        self.rec_prog.pack(fill='x', pady=(0, 8))
        self.rec_log = self._text_box(parent, height=10, wrap='word')
        self.rec_log.pack(fill='both', expand=True)

    def _start_recreate(self):
        root = self._root()
        out = self.rec_out_var.get().strip()
        if not root or not Path(root).is_dir():
            return self.app._notice('Local Recreation', 'Set a valid WoSB game folder first.', kind='warning')
        self._recreate_cancel = threading.Event()
        self.rec_start_btn.configure(state='disabled')
        self.rec_stop_btn.configure(state='normal')
        opts = dict(
            include_textures=self.rec_tex.get(),
            split_materials=self.rec_split.get(),
            unpack_atlases=self.rec_atlases.get(),
            include_shaders=self.rec_sh.get(),
            include_models=self.rec_mod.get(),
            include_data=self.rec_data.get(),
            include_formulas=self.rec_form.get(),
            include_audio=self.rec_audio.get(),
        )
        cancel = self._recreate_cancel
        def task(ctx):
            def on_prog(frac, msg):
                ctx.progress(frac, msg)
                self.app.root.after(0, lambda f=frac, m=msg: (self.rec_prog.configure(value=f * 100), self.rec_status_var.set(m)))
            return asset_recreator.recreate_local_assets(root, out, progress=on_prog, cancel=cancel, **opts)
        def done(res):
            manifest, mpath = res
            self.rec_start_btn.configure(state='normal')
            self.rec_stop_btn.configure(state='disabled')
            self.rec_prog.configure(value=100)
            self.rec_status_var.set(f'Complete! Manifest saved to {mpath}')
            self.rec_log.delete('1.0', 'end')
            self.rec_log.insert('1.0', json.dumps(manifest, indent=2, ensure_ascii=False))
            self.app._notice('Local recreation finished', f'Saved to {out}', kind='success')
        self.app._run_async(task, done, 'Recreating game assets locally…')

    def _stop_recreate(self):
        if self._recreate_cancel:
            self._recreate_cancel.set()
            self.rec_status_var.set('Stopping after current file…')


class CodeFormulasView:
    """Zero-dependency Client Code Disassembler, Verified Formula Extractor & Quick Calculator."""

    def __init__(self, app, parent, colors):
        self.app = app
        self.parent = parent
        self.C = colors
        self.game_root_var = tk.StringVar(value=_default_game_root(app))
        self._formula_report = None
        self._assemblies = []
        self._asm_index = None
        self._method_results = []
        self._build()

    def _text_box(self, parent, **kwargs):
        kwargs.setdefault('wrap', 'word')
        return tk.Text(
            parent,
            bg=self.C['PANEL'],
            fg=self.C['TEXT'],
            insertbackground=self.C['TEXT'],
            selectbackground=self.C['TEXT_SELECT'],
            relief='flat',
            borderwidth=8,
            font=('Consolas', 10),
            **kwargs,
        )

    def _build(self):
        self.app._heading(
            self.parent,
            'Code & Formulas — Client Decompiler, Damage & Mechanics Extractor',
            'Pull every combat, damage, armor, fire, hitbox, boarding, sailing, whale, and factory formula directly from Common.dll & TheraEngine.dll — works out of the box with zero external tools, and integrates ILSpy C# if decompiled.',
        )
        top = ttk.Frame(self.parent)
        top.pack(fill='x', pady=(0, 8))
        ttk.Label(top, text='Game client folder:').pack(side='left', padx=(0, 8))
        ttk.Entry(top, textvariable=self.game_root_var).pack(side='left', fill='x', expand=True)
        ttk.Button(top, text='Browse', style='Small.TButton', command=self._browse_root).pack(side='left', padx=(6, 0))
        ttk.Button(top, text='Extract All Formulas', style='Accent.TButton', command=self.extract_formulas).pack(side='left', padx=(8, 0))

        self.nb = ttk.Notebook(self.parent)
        self.nb.pack(fill='both', expand=True)

        self.tab_form = ttk.Frame(self.nb, padding=8)
        self.tab_code = ttk.Frame(self.nb, padding=8)
        self.tab_calc = ttk.Frame(self.nb, padding=8)
        self.tab_deep = ttk.Frame(self.nb, padding=8)
        self.tab_patch = ttk.Frame(self.nb, padding=8)

        self.nb.add(self.tab_form, text='  Extracted Client Formulas  ')
        self.nb.add(self.tab_code, text='  .NET Class & IL Disassembler  ')
        self.nb.add(self.tab_calc, text='  Quick Formula Calculator  ')
        self.nb.add(self.tab_deep, text='  Deep Wiki Dataminer  ')
        self.nb.add(self.tab_patch, text='  Patch Diff & Media Browser  ')

        self._build_formulas_tab(self.tab_form)
        self._build_code_tab(self.tab_code)
        self._build_calc_tab(self.tab_calc)
        self._build_deep_datamine_tab(self.tab_deep)
        self._build_patch_media_tab(self.tab_patch)

    def _browse_root(self):
        d = filedialog.askdirectory(title='Select WoSB game folder', parent=self.app.root)
        if d:
            self.game_root_var.set(str(client_inspector.resolve_game_root(d)))

    def _root(self) -> str:
        val = self.game_root_var.get().strip()
        if not val:
            val = _default_game_root(self.app)
            self.game_root_var.set(val)
        return val

    # ------------------------------------------------------------ Tab 1: Formulas
    def _build_formulas_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Button(bar, text='Extract from Common.dll', style='Accent.TButton', command=self.extract_formulas).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Export Formulas (Markdown + JSON)', style='Small.TButton', command=self._export_formulas).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Open Full Mechanics Lab', style='Small.TButton', command=lambda: self.app.tabs.select_named('Mechanics Lab')).pack(side='left', padx=(0, 8))
        ttk.Button(bar, text='Open Combat Evidence', style='Small.TButton', command=lambda: self.app.tabs.select_named('Combat evidence')).pack(side='left')

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=3)
        pane.add(right, weight=6)

        self.form_tree = ttk.Treeview(left, columns=('topic', 'count'), show='headings', height=18)
        self.form_tree.heading('topic', text='Formula Group / Enum')
        self.form_tree.heading('count', text='Items')
        self.form_tree.column('topic', width=240)
        self.form_tree.column('count', width=60)
        self.form_tree.pack(fill='both', expand=True)
        self.form_tree.bind('<<TreeviewSelect>>', self._on_formula_select)

        self.form_detail = self._text_box(right)
        self.form_detail.pack(fill='both', expand=True, padx=(8, 0))
        self.form_detail.insert('1.0', 'Click "Extract from Common.dll" to pull all verified damage, armor, fire, hitbox, boarding, sailing, mine/factory, whale, and enum definitions straight from your installed client.')

    def extract_formulas(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Code & Formulas', 'Set a valid WoSB game folder first.', kind='warning')
        def task(_ctx=None):
            return client_inspector.extract_all_formulas(root)
        def done(rep):
            self._formula_report = rep
            for child in self.form_tree.get_children():
                self.form_tree.delete(child)
            for i, sec in enumerate(rep.get('sections', [])):
                self.form_tree.insert('', 'end', iid=f'sec:{i}', values=(sec['title'], len(sec.get('formulas', []))))
            for ename, evals in (rep.get('enums') or {}).items():
                self.form_tree.insert('', 'end', iid=f'enum:{ename}', values=(f'Enum: {ename.split(".")[-1]}', len(evals)))
            st = rep.get('assembly_stats') or {}
            self.app._status(f"Extracted formulas from Common.dll ({st.get('types',0):,} types · {st.get('methods',0):,} methods · {st.get('decrypted_strings',0):,} strings)")
            if rep.get('sections'):
                self.form_tree.selection_set('sec:0')
                self._on_formula_select()
        self.app._run_async(task, done, 'Extracting formulas from Common.dll…')

    def _on_formula_select(self, _e=None):
        if not self._formula_report:
            return
        sel = self.form_tree.selection()
        if not sel:
            return
        iid = sel[0]
        self.form_detail.delete('1.0', 'end')
        if iid.startswith('sec:'):
            sec = self._formula_report['sections'][int(iid.split(':', 1)[1])]
            lines = [f"=== {sec['title']} ===", sec['scope'], '']
            for f in sec.get('formulas', []):
                lines.append(f"• {f['name']}:")
                lines.append(f"    Formula: {f['expression']}")
                lines.append(f"    Source:  {f['source']}")
                lines.append('')
            if sec.get('factories_extracted'):
                lines.append('=== LIVE EXTRACTED FACTORY RATES (Common.Game.WosbCrafting) ===')
                for fac in sec['factories_extracted']:
                    lines.append(f"  {fac['factory_type']}:")
                    for lv in fac['levels']:
                        lines.append(f"    Lv{lv['level']}: out={lv['output_per_hour']}  in={lv['input_per_hour']}  hold={lv['base_storage']:,}")
                lines.append('')
            if sec.get('methods'):
                lines.append(f"=== MATCHING CLIENT METHODS ({len(sec['methods'])}) ===")
                for m in sec['methods']:
                    consts = (m.get('summary') or {}).get('constants') or []
                    c_preview = ', '.join(str(x) for x in consts[:10])
                    lines.append(f"  {m['token']}  {m['owner']}::{m['name']}" + (f"  [consts: {c_preview}]" if c_preview else ''))
            self.form_detail.insert('1.0', '\n'.join(lines))
        elif iid.startswith('enum:'):
            ename = iid.split(':', 1)[1]
            evals = (self._formula_report.get('enums') or {}).get(ename, {})
            lines = [f'=== ENUM {ename} ({len(evals)} values) ===', '']
            for k, v in sorted(evals.items(), key=lambda kv: (kv[1] if isinstance(kv[1], int) else 0, kv[0])):
                lines.append(f'  {str(v):>8s}  =  {k}')
            self.form_detail.insert('1.0', '\n'.join(lines))

    def _export_formulas(self):
        if not self._formula_report:
            return self.app._notice('Export formulas', 'Click "Extract from Common.dll" first.')
        out = filedialog.askdirectory(title='Folder to export Client-Formulas.md & .json', parent=self.app.root)
        if not out:
            return
        d = Path(out)
        (d / 'Client-Formulas.json').write_text(json.dumps(self._formula_report, indent=2, ensure_ascii=False), encoding='utf-8')
        (d / 'Client-Formulas.md').write_text(client_inspector.formulas_to_markdown(self._formula_report), encoding='utf-8')
        self.app._notice('Formulas exported', f'Saved Client-Formulas.md and Client-Formulas.json to {out}', kind='success')

    # ------------------------------------------------------------ Tab 2: .NET Class & IL Disassembler
    def _build_code_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Assembly:').pack(side='left', padx=(0, 6))
        self.asm_var = tk.StringVar(value='Common.dll')
        self.asm_box = ttk.Combobox(bar, textvariable=self.asm_var, state='readonly', width=28)
        self.asm_box.pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Load Assembly', style='Accent.TButton', command=self._load_assembly).pack(side='left', padx=(0, 10))
        ttk.Label(bar, text='Search class / method:').pack(side='left', padx=(0, 6))
        self.code_q = tk.StringVar(value='MakeDamage')
        qent = ttk.Entry(bar, textvariable=self.code_q, width=26)
        qent.pack(side='left', padx=(0, 6))
        qent.bind('<KeyRelease>', lambda _e: self._search_methods())
        ttk.Button(bar, text='Decompile to C# (ILSpy)', style='Small.TButton', command=self.app._dm_decompile).pack(side='right')

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=4)
        pane.add(right, weight=6)

        self.method_tree = ttk.Treeview(left, columns=('owner', 'method', 'token'), show='headings', height=18)
        for col, w in (('owner', 220), ('method', 150), ('token', 90)):
            self.method_tree.heading(col, text=col.title())
            self.method_tree.column(col, width=w)
        ys = ttk.Scrollbar(left, orient='vertical', command=self.method_tree.yview)
        self.method_tree.configure(yscrollcommand=ys.set)
        self.method_tree.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.method_tree.bind('<<TreeviewSelect>>', self._on_method_select)

        self.code_nb = ttk.Notebook(right)
        self.code_nb.pack(fill='both', expand=True, padx=(8, 0))
        c1, c2, c3 = ttk.Frame(self.code_nb), ttk.Frame(self.code_nb), ttk.Frame(self.code_nb)
        self.code_nb.add(c1, text='Annotated IL Disassembly')
        self.code_nb.add(c2, text='Constants, Strings & Calls')
        self.code_nb.add(c3, text='ILSpy C# Source (if decompiled)')
        self.il_txt = self._text_box(c1, wrap='none')
        self.il_txt.pack(fill='both', expand=True)
        self.sum_txt = self._text_box(c2, wrap='word')
        self.sum_txt.pack(fill='both', expand=True)
        self.cs_txt = self._text_box(c3, wrap='none')
        self.cs_txt.pack(fill='both', expand=True)

    def _load_assembly(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Client Disassembler', 'Set a valid WoSB game folder first.', kind='warning')
        want = self.asm_var.get().strip()
        def task(_ctx=None):
            asms = client_inspector.find_assemblies(root)
            if not asms:
                raise FileNotFoundError('No managed .NET assemblies found in ' + root)
            chosen = next((a for a in asms if a['name'].lower() == want.lower()), asms[0])
            idx = client_inspector.AssemblyIndex(chosen['path'])
            return asms, chosen, idx
        def done(res):
            asms, chosen, idx = res
            self._assemblies = asms
            self._asm_index = idx
            self.asm_box['values'] = [a['name'] for a in asms]
            self.asm_var.set(chosen['name'])
            self._search_methods()
            self.app._status(f"Loaded {chosen['name']}: {len(idx.types):,} types, {len(idx.methods):,} methods, {len(idx.meta.strings):,} decrypted strings")
        self.app._run_async(task, done, f'Indexing {want or "Common.dll"}…')

    def _search_methods(self):
        if not self._asm_index:
            return
        res = self._asm_index.search(self.code_q.get(), limit=400)
        self._method_results = res
        for child in self.method_tree.get_children():
            self.method_tree.delete(child)
        for i, m in enumerate(res):
            self.method_tree.insert('', 'end', iid=str(i), values=(m['owner'], m['name'], m['token']))

    def _on_method_select(self, _e=None):
        if not self._asm_index:
            return
        sel = self.method_tree.selection()
        if not sel:
            return
        m = self._method_results[int(sel[0])]
        il = self._asm_index.disassemble_method(m['rid'])
        summ = self._asm_index.summarize_method(m['rid'])
        self.il_txt.delete('1.0', 'end')
        self.il_txt.insert('1.0', f"// {m['owner']}::{m['name']}  ({m['token']})\n\n{il}")
        self.sum_txt.delete('1.0', 'end')
        self.sum_txt.insert('1.0', json.dumps(summ, indent=2, ensure_ascii=False))
        cs = client_inspector._find_ilspy_cs(home() / 'Research' / 'Decompiled', m['owner'])
        self.cs_txt.delete('1.0', 'end')
        self.cs_txt.insert('1.0', cs or '// No ILSpy C# files found in LocalAppData/WoSBWorkbench/Research/Decompiled.\n// Click "Decompile to C# (ILSpy)" above to generate full C# projects.')

    # ------------------------------------------------------------ Tab 3: Quick Formula Calculator
    def _build_calc_tab(self, parent):
        grid = ttk.Frame(parent)
        grid.pack(fill='x', pady=(0, 10))
        self.c_armor = tk.StringVar(value='12.0')
        self.c_parmor = tk.StringVar(value='15')
        self.c_marmor = tk.StringVar(value='1.5')
        self.c_maxhp = tk.StringVar(value='4000')
        self.c_pen = tk.StringVar(value='26.5')
        self.c_ammopen = tk.StringVar(value='0')
        self.c_dmgf = tk.StringVar(value='1.0')
        self.c_reload = tk.StringVar(value='12.5')
        self.c_whale_hp = tk.StringVar(value='800')
        self.c_mine_base = tk.StringVar(value='40')

        fields = [
            ('Base Armor', self.c_armor), ('PArmor (%)', self.c_parmor), ('MArmor (flat)', self.c_marmor),
            ('Ship MaxHP', self.c_maxhp), ('Cannon Pen', self.c_pen), ('Ammo Pen', self.c_ammopen),
            ('Ammo DamageFactor', self.c_dmgf), ('Cannon Reload (s)', self.c_reload),
            ('Whale MaxHP', self.c_whale_hp), ('Mine Base Output/h', self.c_mine_base),
        ]
        for i, (lbl, var) in enumerate(fields):
            r, c = divmod(i, 5)
            cell = ttk.Frame(grid)
            cell.grid(row=r, column=c, sticky='ew', padx=(0, 8), pady=4)
            grid.columnconfigure(c, weight=1)
            ttk.Label(cell, text=lbl).pack(anchor='w')
            ttk.Entry(cell, textvariable=var, width=14).pack(fill='x')

        ttk.Button(parent, text='Calculate All Client Formulas', style='Accent.TButton', command=self._run_quick_calc).pack(anchor='w', pady=(4, 8))
        self.calc_out = self._text_box(parent, height=16)
        self.calc_out.pack(fill='both', expand=True)
        self._run_quick_calc()

    def _run_quick_calc(self):
        try:
            ba = float(self.c_armor.get()); pa = float(self.c_parmor.get()); ma = float(self.c_marmor.get())
            hp = float(self.c_maxhp.get()); pen = float(self.c_pen.get()); apen = float(self.c_ammopen.get())
            df = float(self.c_dmgf.get()); rel = max(0.1, float(self.c_reload.get()))
            whp = max(1.0, float(self.c_whale_hp.get())); mb = float(self.c_mine_base.get())
        except ValueError as exc:
            self.calc_out.delete('1.0', 'end')
            self.calc_out.insert('1.0', f'Invalid numeric input: {exc}')
            return
        eff_armor = ba * (1.0 + pa / 100.0) + ma
        ui_ball = (pen + apen - 2.1) * df
        ui_dpm = (pen + apen - 2.0) * 60.0 / rel
        mf_gate = 1 + int(Decimal(str(hp / 1000.0)).quantize(Decimal('1'), rounding=ROUND_HALF_EVEN))
        w_scale = 0.8 * ((whp / 100.0) ** 0.4)
        w_cls = 'Small (<=300)' if whp <= 300 else ('Medium (301-500)' if whp <= 500 else ('Large (501-2000)' if whp <= 2000 else 'Giant (>2000)'))
        lines = [
            '=== VERIFIED CLIENT FORMULA OUTPUTS ===',
            '',
            f'1. Effective Armor:          {eff_armor:.2f}   [BasicArmor * (1 + PArmor) + MArmor]',
            f'2. UI Per-Ball Damage:       {ui_ball:.2f}   [(CannonPen + AmmoPen - 2.1) * DamageFactor]',
            f'   UI DPM (per gun):         {ui_dpm:.1f}    [(Pen - 2.0) * 60 / Reload]',
            f'   After 1 / 2 / 3 sails:    {ui_ball*0.5:.2f}  /  {ui_ball/3.0:.2f}  /  0.00 (stopped)',
            f'3. Large-Fire Escalation:    >= {mf_gate} minor fires  [1 + round(MaxHP/1000)]',
            f'   Eligible HP Window:       {0.05*hp:,.0f} to {0.95*hp:,.0f} HP  (5%–95%)',
            f'   Sinking Timeline:         13.0 s once HP < 0.5  (ram accelerates by +0.8 s)',
            f'4. Whale Scale & Class:      {w_scale:.3f}x  ·  {w_cls}  [0.8 * (MaxHP/100)^0.4]',
            f'5. Mine Output Modifiers:    Base {mb:.1f}/h  |  +Sub (+50%): {mb*1.5:.1f}/h  |  +Captives (x2): {mb*2.0:.1f}/h  |  Both (x2.5): {mb*2.5:.1f}/h',
            '',
            'Note: Post-hit rules, getters, and UI formulas come directly from Common.dll.',
            'Exact live server penetration-vs-armor HealthDamage curves remain server-side.',
        ]
        self.calc_out.delete('1.0', 'end')
        self.calc_out.insert('1.0', '\n'.join(lines))

    # ------------------------------------------------------------ Tab 4: Deep Wiki Dataminer
    def _build_deep_datamine_tab(self, parent):
        self._deep_files = {}
        self._deep_current_text = ''
        top = ttk.Frame(parent)
        top.pack(fill='x', pady=(0, 6))
        self.deep_run_btn = ttk.Button(
            top,
            text='Run Deep Wiki Datamine (Loot, Constants, Tables, Enums & State Contract)',
            style='Accent.TButton',
            command=self.run_deep_datamine,
        )
        self.deep_run_btn.pack(side='left', padx=(0, 8))
        ttk.Button(top, text='Load Latest', style='Small.TButton', command=self._load_existing_deep_datamine).pack(side='left', padx=(0, 8))
        ttk.Button(top, text='Open Output Folder', style='Small.TButton', command=self._open_deep_folder).pack(side='left')

        self.deep_status_var = tk.StringVar(value='Mines WosbLoot.cs drop tables, Common.dll shared constants/dictionaries/switches, under-used _lzcommon.wosb tables, 232+ enums, and 553 static DTOs (read-only).')
        ttk.Label(parent, textvariable=self.deep_status_var).pack(anchor='w', pady=(2, 4))
        self.deep_prog = ttk.Progressbar(parent, orient='horizontal', mode='determinate', maximum=100)
        self.deep_prog.pack(fill='x', pady=(0, 6))

        flt = ttk.Frame(parent)
        flt.pack(fill='x', pady=(0, 6))
        ttk.Label(flt, text='Filter lines in dossier:').pack(side='left', padx=(0, 6))
        self.deep_filter_var = tk.StringVar()
        ent = ttk.Entry(flt, textvariable=self.deep_filter_var)
        ent.pack(side='left', fill='x', expand=True)
        ent.bind('<KeyRelease>', lambda _e: self._apply_deep_filter())
        ttk.Button(flt, text='Clear', style='Small.TButton', command=lambda: (self.deep_filter_var.set(''), self._apply_deep_filter())).pack(side='left', padx=(6, 0))

        pane = ttk.PanedWindow(parent, orient='horizontal')
        pane.pack(fill='both', expand=True)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=3)
        pane.add(right, weight=7)

        self.deep_tree = ttk.Treeview(left, columns=('dossier', 'metric'), show='headings', height=16)
        self.deep_tree.heading('dossier', text='Wiki Dossier')
        self.deep_tree.heading('metric', text='Items')
        self.deep_tree.column('dossier', width=230)
        self.deep_tree.column('metric', width=70)
        self.deep_tree.pack(fill='both', expand=True)
        self.deep_tree.bind('<<TreeviewSelect>>', self._on_deep_select)

        self.deep_txt = self._text_box(right, wrap='none')
        self.deep_txt.pack(fill='both', expand=True, padx=(8, 0))
        self._load_existing_deep_datamine()

    def _open_deep_folder(self):
        out = home() / 'Research' / 'DeepDatamine'
        out.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == 'nt':
                os.startfile(str(out))
            else:
                self.app._notice('Deep Datamine Folder', str(out))
        except Exception as exc:
            self.app._notice('Deep Datamine Folder', f'{out}\n{exc}')

    def _populate_deep_tree(self, summary: dict):
        counts = summary.get('counts') or {}
        files = summary.get('files') or {}
        self._deep_files = {}
        for child in self.deep_tree.get_children():
            self.deep_tree.delete(child)
        rows = [
            ('master', 'Wiki Master Dossier', str(counts.get('lzcommon_tables', 0)) + ' tbl', files.get('master_dossier', '')),
            ('loot', 'Sea Loot & Drop Tables', str(counts.get('sea_loot_generators', 0)), files.get('loot_md', '')),
            ('mechanics', 'Shared Mechanics & Constants', str(counts.get('shared_constants', 0)), files.get('mechanics_md', '')),
            ('tables', 'Under-Used Game Tables', str(counts.get('ship_designs_total', 0)), files.get('tables_md', '')),
            ('enums', 'Game Enums Catalog', str(counts.get('enums_total', 0)), files.get('enums_md', '')),
            ('contract', 'Client-Server State Contract', str(counts.get('state_contract_messages', 0)), files.get('contract_md', '')),
            ('localization', 'Official Localization Glossaries', str(counts.get('localization_languages', 0)) + ' langs', files.get('localization_md', '')),
            ('media', 'Client Audio, Shaders & Video', str(counts.get('media_sounds', 0)) + ' snd', files.get('media_md', '')),
        ]
        for key, label, metric, path in rows:
            self._deep_files[key] = path
            self.deep_tree.insert('', 'end', iid=key, values=(label, metric))
        first = self._deep_files.get('master', '')
        if first and Path(first).is_file():
            self._deep_current_text = Path(first).read_text(encoding='utf-8', errors='replace')
            self._apply_deep_filter()

    def _load_existing_deep_datamine(self):
        spath = home() / 'Research' / 'DeepDatamine' / 'Deep-Datamine-Summary.json'
        if not spath.is_file():
            self.deep_txt.delete('1.0', 'end')
            self.deep_txt.insert('1.0', 'Click "Run Deep Wiki Datamine" above to mine all sea loot drop rates, shared Common.dll gameplay constants, under-used _lzcommon.wosb tables, 232+ game enums, and 553 static client-server DTOs into wiki-ready Markdown & JSON.')
            return
        try:
            summary = json.loads(spath.read_text(encoding='utf-8'))
            self._populate_deep_tree(summary)
            self.deep_status_var.set(f'Loaded Deep Datamine from {summary.get("generated_utc", "")} ({spath.parent})')
        except Exception as exc:
            self.deep_status_var.set(f'Could not read existing summary: {exc}')

    def _on_deep_select(self, _e=None):
        sel = self.deep_tree.selection()
        if not sel:
            return
        path = self._deep_files.get(sel[0], '')
        if path and Path(path).is_file():
            self._deep_current_text = Path(path).read_text(encoding='utf-8', errors='replace')
            self._apply_deep_filter()

    def _apply_deep_filter(self):
        q = self.deep_filter_var.get().strip().casefold()
        if not q:
            shown = self._deep_current_text
        else:
            matches = [ln for ln in self._deep_current_text.splitlines() if q in ln.casefold()]
            shown = '\n'.join(matches) if matches else f'No lines matching "{q}" in this dossier.'
        self.deep_txt.delete('1.0', 'end')
        self.deep_txt.insert('1.0', shown)

    def run_deep_datamine(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Deep Wiki Dataminer', 'Set a valid WoSB game folder first.', kind='warning')
        self.deep_run_btn.configure(state='disabled')
        self.deep_prog.configure(value=0)
        out = home() / 'Research' / 'DeepDatamine'

        def task(ctx):
            def on_prog(frac, msg):
                ctx.progress(frac, msg)
                self.app.root.after(0, lambda f=frac, m=msg: (self.deep_prog.configure(value=f * 100), self.deep_status_var.set(m)))
            return deep_datamine.run_deep_datamine(root, out, data_home=home(), progress=on_prog)

        def done(res):
            summary, spath = res
            self.deep_run_btn.configure(state='normal')
            self.deep_prog.configure(value=100)
            self._populate_deep_tree(summary)
            c = summary.get('counts') or {}
            self.deep_status_var.set(
                f"Done! {c.get('sea_loot_generators', 0)} loot generators · {c.get('shared_constants', 0)} constants · "
                f"{c.get('enums_total', 0)} enums · {c.get('state_contract_messages', 0)} DTOs -> {out}"
            )
            self.app._notice('Deep Wiki Datamine complete', f'Saved Markdown + JSON wiki dossiers to:\n{out}', kind='success')

        self.app._run_async(task, done, 'Running Deep Wiki Datamine…')

    # ------------------------------------------------------------ Tab 5: Patch Diff & Audio/Shader Browser
    def _build_patch_media_tab(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(0, 8))
        ttk.Button(bar, text='Snapshot & Diff Client', style='Accent.TButton', command=self._run_patch_diff).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Compare Client vs. Wiki Folder…', style='Small.TButton', command=self._run_wiki_diff).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Index Audio & Shaders', style='Small.TButton', command=self._run_media_index).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Export Audio Files…', style='Small.TButton', command=self._export_audio_files).pack(side='left', padx=(0, 6))
        ttk.Button(bar, text='Export Extended Tables (Arena/POIs/Audio)…', style='Small.TButton', command=self._run_extended_export).pack(side='left')
        self.patch_status_var = tk.StringVar(value='Snapshot client builds to auto-generate Patch Notes, or browse client audio & shaders.')
        ttk.Label(parent, textvariable=self.patch_status_var).pack(anchor='w', pady=(0, 6))
        self.patch_txt = self._text_box(parent, wrap='word')
        self.patch_txt.pack(fill='both', expand=True)

    def _run_patch_diff(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Patch Diff', 'Set a valid WoSB game folder first.', kind='warning')
        def task(_ctx=None):
            return patch_diff.save_latest_snapshot_and_diff(root)
        def done(res):
            diff, md_path = res
            md = patch_diff.format_diff_markdown(diff)
            self.patch_txt.delete('1.0', 'end')
            self.patch_txt.insert('1.0', md)
            self.patch_status_var.set(f'Saved Patch Diff report to {md_path}')
        self.app._run_async(task, done, 'Snapshotting and diffing client…')

    def _run_wiki_diff(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Compare vs. Wiki', 'Set a valid WoSB game folder first.', kind='warning')
        wdir = filedialog.askdirectory(title='Select local wosbwiki folder', parent=self.app.root)
        if not wdir:
            return
        def task(_ctx=None):
            return patch_diff.diff_client_vs_wiki(root, wdir)
        def done(diff):
            self.patch_txt.delete('1.0', 'end')
            self.patch_txt.insert('1.0', patch_diff.format_diff_markdown(diff))
            self.patch_status_var.set(
                f"Wiki Sync Check: {len(diff['missing_in_wiki'])} missing ships, {len(diff['stat_drifts'])} stat drifts"
            )
        self.app._run_async(task, done, 'Comparing client against wiki…')

    def _run_media_index(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Media Browser', 'Set a valid WoSB game folder first.', kind='warning')
        out = home() / 'Research' / 'DeepDatamine'
        def task(_ctx=None):
            return deep_datamine.inventory_client_media(root, out)
        def done(inv):
            md_p = out / 'Client-Media-Inventory.md'
            txt = md_p.read_text(encoding='utf-8', errors='replace') if md_p.is_file() else json.dumps(inv, indent=2)
            self.patch_txt.delete('1.0', 'end')
            self.patch_txt.insert('1.0', txt)
            self.patch_status_var.set(
                f"Indexed {inv['sounds_count']} sounds, {inv['shaders_count']} shaders, {inv['videos_count']} videos"
            )
        self.app._run_async(task, done, 'Indexing client media…')

    def _export_audio_files(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Export Audio', 'Set a valid WoSB game folder first.', kind='warning')
        dst = filedialog.askdirectory(title='Select export folder for Data/Sounds audio', parent=self.app.root)
        if not dst:
            return
        def task(_ctx=None):
            return deep_datamine.export_client_audio(root, dst)
        def done(rep):
            self.patch_status_var.set(f"Exported {rep['exported']} audio files to {rep['output_dir']}")
            self.app._notice('Audio Export Complete', f"Exported {rep['exported']} audio files to:\n{rep['output_dir']}", kind='success')
        self.app._run_async(task, done, 'Exporting client audio…')

    def _run_extended_export(self):
        root = self._root()
        if not root or not Path(root).is_dir():
            return self.app._notice('Extended Export', 'Set a valid WoSB game folder first.', kind='warning')
        dst = filedialog.askdirectory(title='Select output folder for Extended Client Tables & Audio Catalog', parent=self.app.root)
        if not dst:
            return
        def task(_ctx=None):
            return extended_exporters.export_extended_tables(root, dst)
        def done(rep):
            md_p = Path(rep['summary_md'])
            if md_p.is_file():
                self.patch_txt.delete('1.0', 'end')
                self.patch_txt.insert('1.0', md_p.read_text(encoding='utf-8', errors='replace'))
            self.patch_status_var.set(f"Exported {len(rep['files_written'])} extended files to {rep['output_dir']}")
            self.app._notice('Extended Export Complete', f"Saved {len(rep['files_written'])} JSON & Markdown exports to:\n{rep['output_dir']}", kind='success')
        self.app._run_async(task, done, 'Exporting extended client tables & audio catalog…')
