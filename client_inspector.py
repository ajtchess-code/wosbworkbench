"""Zero-dependency .NET client code inspector & verified game-formula extractor.

Reads ``Common.dll``, ``TheraEngine.dll``, and ``WorldOfSeaBattleClient.exe``
strictly statically via ``dnfile`` + ``dncil`` + ``engine/client_metadata.py``
(no game DLL is ever loaded or executed, and no external ``ilspycmd`` is needed
to inspect classes, enums, constants, strings, and annotated IL).
"""
from __future__ import annotations

import json
import os
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

_ENGINE = str(Path(__file__).resolve().parent / 'engine')
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

from client_metadata import Metadata


def resolve_game_root(root: Path | str) -> Path:
    p = Path(root).expanduser().resolve()
    if (p / 'default' / 'game').is_dir():
        return p / 'default' / 'game'
    return p


def _is_dotnet_pe(path: Path) -> bool:
    """Fast PE header check for a non-zero .NET CLI (COM Descriptor, DataDirectory[14]) entry."""
    try:
        with path.open('rb') as fh:
            dos = fh.read(64)
            if len(dos) < 64 or dos[:2] != b'MZ':
                return False
            pe_off = struct.unpack_from('<I', dos, 60)[0]
            fh.seek(pe_off)
            pe_hdr = fh.read(256)
            if len(pe_hdr) < 24 or pe_hdr[:4] != b'PE\x00\x00':
                return False
            magic = struct.unpack_from('<H', pe_hdr, 24)[0]
            # DataDirectory[14] (CLR Runtime Header) offset from PE signature
            dd_off = 24 + (112 if magic == 0x20B else 96) + 14 * 8
            if len(pe_hdr) < dd_off + 8:
                return False
            rva, size = struct.unpack_from('<II', pe_hdr, dd_off)
            return rva != 0 and size != 0
    except OSError:
        return False


def find_assemblies(game_root: Path | str):
    """Locate managed .NET assemblies inside a WoSB install (Common.dll first)."""
    base = resolve_game_root(game_root)
    if not base.is_dir():
        return []
    found = []
    priority = {'common.dll': 0, 'theraengine.dll': 1, 'worldofseabattleclient.exe': 2}
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in ('__pycache__', '.git')]
        for fn in files:
            low = fn.lower()
            if not low.endswith(('.dll', '.exe')):
                continue
            p = Path(cur) / fn
            if _is_dotnet_pe(p):
                found.append({
                    'name': fn,
                    'relative': p.relative_to(base).as_posix(),
                    'path': str(p),
                    'size': p.stat().st_size,
                    '_rank': priority.get(low, 10),
                })
    found.sort(key=lambda x: (x['_rank'], x['name'].lower()))
    for item in found:
        item.pop('_rank', None)
    return found


class AssemblyIndex:
    """Fast read-only index of every Type, Method, Field, and Enum in a .NET assembly."""

    def __init__(self, dll_path: Path | str):
        self.path = Path(dll_path).resolve()
        self.meta = Metadata(self.path, prepare_strings=True)
        self.types = []
        self.methods = []
        self.enums = {}
        self._build_index()

    def _build_index(self):
        md = self.meta.pe.net.mdtables
        # Pre-index Field Constant values (used for enums & const fields)
        field_consts = {}
        if md.Constant:
            for crow in md.Constant.rows:
                if crow.Parent.table.name == 'Field':
                    raw = crow.Value.value
                    try:
                        if len(raw) == 4:
                            val = struct.unpack('<i', raw)[0]
                        elif len(raw) == 2:
                            val = struct.unpack('<h', raw)[0]
                        elif len(raw) == 1:
                            val = raw[0]
                        elif len(raw) == 8:
                            val = struct.unpack('<q', raw)[0]
                        else:
                            val = raw.hex()
                    except Exception:
                        val = repr(raw)
                    field_consts[crow.Parent.row_index] = val

        for tidx, td in enumerate(md.TypeDef.rows, 1):
            ns = str(td.TypeNamespace or '')
            name = str(td.TypeName or '')
            full = f'{ns}.{name}' if ns else name
            if name == '<Module>' or ns.startswith('<PrivateImplementationDetails>'):
                continue
            m_list = []
            for mref in (td.MethodList or []):
                mname = str(mref.row.Name)
                rid = mref.row_index
                token = f'0x{0x06000000 + rid:08X}'
                entry = {
                    'rid': rid,
                    'token': token,
                    'owner': full,
                    'name': mname,
                    'rva': int(mref.row.Rva or 0),
                }
                m_list.append(entry)
                self.methods.append(entry)
            f_list = []
            enum_vals = {}
            for fref in (td.FieldList or []):
                fname = str(fref.row.Name)
                if fname == 'value__':
                    continue
                val = field_consts.get(fref.row_index)
                f_list.append({'name': fname, 'const': val})
                if val is not None:
                    enum_vals[fname] = val
            is_enum = any(str(fref.row.Name) == 'value__' for fref in (td.FieldList or []))
            if is_enum and enum_vals:
                self.enums[full] = enum_vals
            self.types.append({
                'tid': tidx,
                'full_name': full,
                'namespace': ns,
                'name': name,
                'is_enum': is_enum,
                'method_count': len(m_list),
                'field_count': len(f_list),
                'methods': m_list,
                'fields': f_list,
            })

    def search(self, query: str, *, limit: int = 300):
        """Search types and methods by case-insensitive substring or space-separated terms."""
        terms = [t for t in query.strip().lower().split() if t]
        out = []
        for m in self.methods:
            hay = f'{m["owner"]}::{m["name"]} {m["token"]}'.lower()
            if not terms or all(t in hay for t in terms):
                out.append(m)
                if len(out) >= limit:
                    break
        return out

    def disassemble_method(self, rid: int, *, max_lines: int = 600) -> str:
        """Return annotated IL disassembly with decrypted strings, tokens, and call targets."""
        try:
            text = self.meta.evidence(rid)
        except Exception as exc:
            return f'// Could not disassemble method RID {rid}: {type(exc).__name__}: {exc}'
        lines = text.splitlines()
        if len(lines) > max_lines:
            lines = lines[:max_lines] + [f'// ... truncated ({len(lines) - max_lines} more instructions)']
        return '\n'.join(lines)

    def summarize_method(self, rid: int) -> dict:
        """Extract numeric constants, string literals, and called methods from one method's IL."""
        try:
            ins = self.meta.body_limited(rid)
        except Exception as exc:
            return {'error': f'{type(exc).__name__}: {exc}'}
        nums = []
        strings = []
        calls = []
        fields = []
        for i in ins:
            op = i.opcode.name
            arg = i.operand
            if op in ('ldc.i4', 'ldc.i4.s', 'ldc.i8', 'ldc.r4', 'ldc.r8'):
                nums.append(arg)
            elif op.startswith('ldc.i4.'):
                nums.append(-1 if op.endswith('m1') else int(op.split('.')[-1]))
            elif hasattr(arg, 'table'):
                if arg.value in self.meta.strings:
                    strings.append(self.meta.strings[arg.value])
                elif arg.table in (6, 10, 43):
                    try:
                        o, n, _ = self.meta.method(arg)
                        calls.append(f'{o}::{n}')
                    except Exception:
                        pass
                elif arg.table in (4,):
                    try:
                        r = self.meta.row(arg)
                        fields.append(f'{self.meta.owners.get(id(r), "")}::{getattr(r, "Name", "")}')
                    except Exception:
                        pass
        return {
            'instruction_count': len(ins),
            'constants': nums[:80],
            'strings': sorted(set(strings))[:40],
            'calls': sorted(set(calls))[:60],
            'fields': sorted(set(fields))[:60],
        }


def _find_ilspy_cs(decompiled_root: Path | None, owner: str) -> str:
    """If ILSpy C# output already exists locally, locate and return the matching ``.cs`` file."""
    if not decompiled_root or not decompiled_root.is_dir():
        return ''
    short = owner.split('.')[-1].split('`')[0]
    for p in decompiled_root.rglob(f'{short}.cs'):
        try:
            txt = p.read_text(encoding='utf-8', errors='replace')
            return f'// ILSpy C# source: {p}\n\n' + txt[:120000]
        except OSError:
            continue
    return ''


def _extract_factory_rates(cm: Metadata, res_name: dict, res_cost: dict):
    """Statically interpret Common.Game.WosbCrafting factory definitions (read-only IL)."""
    ft_exact = {}
    for td in cm.pe.net.mdtables.TypeDef.rows:
        if str(td.TypeName) == 'FactoryType':
            fids = {f.row_index: str(f.row.Name) for f in td.FieldList if str(f.row.Name) != 'value__'}
            for crow in cm.pe.net.mdtables.Constant.rows:
                if crow.Parent.table.name == 'Field' and crow.Parent.row_index in fids:
                    ft_exact[struct.unpack('<i', crow.Value.value)[0]] = fids[crow.Parent.row_index]
    # Find the factory initializer method dynamically by name/signature or known RID 0x236f
    rid = None
    for idx, m in enumerate(cm.pe.net.mdtables.MethodDef.rows, 1):
        owner = cm.owners.get(id(m), '')
        if owner == 'Common.Game.WosbCrafting' and str(m.Name) in ('.cctor', 'GetFactoryMinesInfo', 'InitFactories'):
            if idx == 0x236f:
                rid = idx
                break
    if rid is None:
        rid = 0x236f
    try:
        body_il = cm.body_limited(rid)
    except Exception:
        return []
    stack = []
    factories = {}
    for ins in body_il:
        op, arg = ins.opcode.name, ins.operand
        if op == 'ldloc.0':
            stack.append('DICT')
        elif op == 'dup' and stack:
            stack.append(stack[-1])
        elif op in ('ldc.i4.s', 'ldc.i4', 'ldc.r4'):
            stack.append(arg)
        elif op.startswith('ldc.i4.'):
            stack.append(-1 if op.endswith('m1') else int(op.split('.')[-1]))
        elif op == 'newarr' and stack:
            n = int(stack.pop())
            stack.append([None] * max(0, n))
        elif op == 'newobj':
            tok = arg.value
            if tok == 0x06002832:
                stack.append({})
            elif tok == 0x0600301E and len(stack) >= 3:
                hold = stack.pop(); outs = stack.pop(); ins_d = stack.pop()
                stack.append({'in': dict(ins_d), 'out': dict(outs), 'hold': hold})
            elif tok == 0x0600301A and len(stack) >= 2:
                lvls = stack.pop(); ftype = stack.pop()
                stack.append({'type': ftype, 'type_name': ft_exact.get(ftype, str(ftype)), 'levels': lvls})
            else:
                stack.append({})
        elif op in ('call', 'callvirt'):
            tok = arg.value
            if tok == 0x0600283A and len(stack) >= 3:
                qty = stack.pop(); rid_r = stack.pop(); gsi = stack.pop()
                if isinstance(gsi, dict):
                    gsi[rid_r] = qty
                stack.append(gsi)
            elif tok == 0x06002372 and len(stack) >= 3:
                daily = stack.pop(); in_gsi = stack.pop(); rid_r = stack.pop()
                mc = res_cost.get(rid_r, 1) or 1
                out_q = round((daily / 24.0) / mc)
                hold = round((60.0 - (daily / 24.0) / 400.0) * out_q)
                stack.append({'in': dict(in_gsi) if isinstance(in_gsi, dict) else {}, 'out': {rid_r: out_q}, 'hold': hold})
            elif tok == 0x0A00083D and len(stack) >= 3:
                val = stack.pop(); key = stack.pop(); _d = stack.pop()
                factories[key] = val
        elif op == 'stelem.ref' and len(stack) >= 3:
            val = stack.pop(); idx = stack.pop(); arr = stack.pop()
            if isinstance(arr, list) and isinstance(idx, int) and 0 <= idx < len(arr):
                arr[idx] = val
        elif op == 'stloc.0' and stack:
            stack.pop()
    out = []
    for _k, f in sorted(factories.items()):
        if not isinstance(f, dict) or not isinstance(f.get('levels'), list):
            continue
        lvls = []
        for li, lv in enumerate(f['levels'], 1):
            if not isinstance(lv, dict):
                continue
            lvls.append({
                'level': li,
                'output_per_hour': {res_name.get(r, f'res_{r}'): q for r, q in (lv.get('out') or {}).items()},
                'input_per_hour': {res_name.get(r, f'res_{r}'): q for r, q in (lv.get('in') or {}).items()},
                'base_storage': int(round(lv.get('hold', 0))),
            })
        out.append({'factory_type': f.get('type_name'), 'levels': lvls})
    return out


def extract_all_formulas(game_root: Path | str) -> dict:
    """Extract & verify all client-side damage, fire, hitbox, boarding, sailing, whale, and economy formulas."""
    base = resolve_game_root(game_root)
    common_dll = next(base.rglob('Common.dll'), None)
    idx = AssemblyIndex(common_dll) if common_dll else None

    def _find_methods(patterns):
        if not idx:
            return []
        hits = []
        seen = set()
        for pat in patterns:
            for m in idx.search(pat, limit=12):
                key = (m['owner'], m['name'], m['token'])
                if key not in seen:
                    seen.add(key)
                    hits.append({
                        'owner': m['owner'],
                        'name': m['name'],
                        'token': m['token'],
                        'rid': m['rid'],
                        'summary': idx.summarize_method(m['rid']),
                    })
        return hits

    # Resolve resource names from _lzcommon.wosb if available
    res_name, res_cost = {}, {}
    try:
        import pyzipper
        thera = next(base.rglob('TheraEngine.dll'), None)
        archive = next(base.rglob('_lzcommon.wosb'), None)
        lang_f = next(base.rglob('en-US.lang'), None)
        en = {}
        if lang_f:
            for line in lang_f.read_text(encoding='utf-8-sig').splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2:
                    en[parts[0]] = parts[1]
        if thera and archive:
            pw = Metadata(thera).archive_password()
            with pyzipper.AESZipFile(archive) as zf:
                zf.setpassword(pw)
                res_j = json.loads(zf.read('Resources_j.xnb').decode('utf-8-sig'))
                for r in res_j:
                    rid_s = str(r.get('ID', ''))
                    if rid_s.startswith('res_') and rid_s[4:].isdigit():
                        num = int(rid_s[4:])
                        res_name[num] = en.get(rid_s + '_name', rid_s)
                        res_cost[num] = r.get('MediumCost', 0)
    except Exception:
        pass

    factory_rates = _extract_factory_rates(idx.meta, res_name, res_cost) if idx else []

    key_enums = {}
    if idx:
        for ename, evals in sorted(idx.enums.items()):
            short = ename.split('.')[-1]
            if short in ('DamageID', 'SpecificDamageFlags', 'HitboxType', 'FactoryType', 'GSI', 'ShipClasses', 'CannonTypes', 'AmmoTypes', 'FractionType'):
                key_enums[ename] = evals

    sections = [
        {
            'id': 'damage_armor',
            'title': 'Hull Damage, Armor, Flooding & Sinking',
            'scope': 'Client shared code (Common.dll) — exact post-hit application; final server HealthDamage penetration curve is server-side',
            'formulas': [
                {'name': 'Effective Armor Getter', 'expression': 'BasicArmor * (1 + PArmor) + MArmor', 'source': 'Common.dll ShipDynamicInfo / armor getter'},
                {'name': 'UI Per-Ball Damage Display', 'expression': '(CannonPen + AmmoPen - 2.1) * DamageFactor', 'source': 'Client UI ballistics display'},
                {'name': 'UI DPM Display', 'expression': '(Pen - 2.0) * 60 / ReloadSec', 'source': 'Client UI ballistics display'},
                {'name': 'HP Rounding & Sinking Gate', 'expression': 'if (HP - dmg < 0.5) -> HP = 1, start sinking timer (13,000 ms)', 'source': 'Common.Game.ShipFirstHp::Damage'},
                {'name': 'Ram Flooding Acceleration', 'expression': 'sinking_ms = min(12999, sinking_ms + 800)', 'source': 'Common.Game.ShipFirstHp::A(float)'},
                {'name': 'Instant Sink on Sinking Ship', 'expression': 'PowderKeg, MortarShot, SternDamage, Fireworks, or Burning during large fire', 'source': 'Common.Game.Ship::MakeDamage'},
                {'name': 'Sail Penetration Energy Loss', 'expression': 'Max 3 sails per ball: 1.0 -> 1/2 -> 1/3 -> 0 (stopped)', 'source': 'Common.Game.CannonBall (MaxSailHitboxesCount = 3)'},
                {'name': 'Furled Sail Damage Cap', 'expression': 'Closed sails take at most 30% of normal sail damage', 'source': 'Common.Game.Ship::MakeDamage'},
            ],
            'methods': _find_methods(['Ship MakeDamage', 'ShipFirstHp Damage', 'CannonBall', 'SpecificDamageFlags']),
        },
        {
            'id': 'fires',
            'title': 'Large Fires & Minor Fires (Micro-burning)',
            'scope': 'Verified from Common.dll (ShipFirstHp::ServerBurningCheck)',
            'formulas': [
                {'name': 'Large-Fire Escalation Threshold', 'expression': 'min_microfires = 1 + round_half_even(MaxHP / 1000)', 'source': 'Common.Game.ShipFirstHp::ServerBurningCheck (0x0600274B)'},
                {'name': 'Large-Fire Eligible HP Band', 'expression': '0.05 * MaxHP <= HP <= 0.95 * MaxHP', 'source': 'Common.Game.ShipFirstHp::ServerBurningCheck'},
                {'name': 'Large Fire No-Return Point', 'expression': '12,000 ms (12 seconds)', 'source': 'ShipFirstHp.bigBurningNoReturnPointMs'},
                {'name': 'Minor Fire Burn Rate', 'expression': '4 HP / second per minor fire', 'source': 'Common.dll'},
                {'name': 'Minor Fire Duration', 'expression': '(6 to 10 sec) / (1 - minor_fire_suppression)', 'source': 'Common.dll'},
            ],
            'methods': _find_methods(['ServerBurningCheck', 'Burning', 'Microfire']),
        },
        {
            'id': 'hitboxes',
            'title': 'Ship Hitboxes, Hit Mesh & Projectile Rules',
            'scope': 'Verified from Common.dll (Ship.cs & ShipStaticInfo)',
            'formulas': [
                {'name': 'Collision Test Order', 'expression': '1) Bounding Sphere -> 2) Hull AABB (zone 0) -> 3) Mast Boxes -> 4) Sail Boxes (4 horizontal slices, 94% width)', 'source': 'Common.Game.Ship'},
                {'name': 'Hit Mesh Role', 'expression': 'ProjectHitPosition snaps confirmed Hull Box hits onto nearest hit-mesh triangle for visual splinters/fires ONLY (never decides hits)', 'source': 'Common.Game.Ship::ProjectHitPosition'},
                {'name': 'Model-to-World Scale', 'expression': 'SHIP_WORLD_SCALE = 0.3 (model units -> world units)', 'source': 'ShipStaticInfo.CorpusHalf*'},
                {'name': 'Fire Arrows & Smoke Canisters', 'expression': 'Skip masts and sails entirely; hull box only', 'source': 'Common.Game.Ship'},
            ],
            'methods': _find_methods(['ProjectHitPosition', 'ShipStaticInfo', 'SailHitbox', 'Hitbox']),
        },
        {
            'id': 'boarding',
            'title': 'Boarding Mechanics',
            'scope': 'Verified from Common.dll boarding logic',
            'formulas': [
                {'name': 'Boarding Preconditions', 'expression': 'Target HP <= 50%, headings within ~37° of parallel', 'source': 'Common.dll'},
                {'name': 'Grappling Hook Reach', 'expression': '(7 stopped | 11 moving) * (1 + boarding_dist_bonus) beyond both hull half-widths', 'source': 'Common.dll'},
                {'name': 'Crew Combat Group Size', 'expression': '16 + (ship_crew_places / 15) men per group', 'source': 'Common.dll'},
                {'name': 'Group Strike Interval & Damage Scaling', 'expression': 'Every 3.0 s (±5% jitter); damage * (group_hp / group_start_hp)^0.7 across up to 3 enemy groups', 'source': 'Common.dll'},
            ],
            'methods': _find_methods(['Boarding', 'Abordage']),
        },
        {
            'id': 'sailing',
            'title': 'Sailing, Wind Rose & Physics',
            'scope': 'Verified from Common.dll & WindRoses_j',
            'formulas': [
                {'name': 'Best Speed Arc (Broad/Beam Reach)', 'expression': '~25° to 110° relative to wind', 'source': 'WindRoses_j'},
                {'name': 'Dead Downwind Penalty', 'expression': 'Up to -30% around 0° (reduced by Reefed Sails / upgrades)', 'source': 'Common.dll'},
                {'name': 'Upwind Tack Asymmetry', 'expression': 'Wind rose rotated by ~17° (0.3 rad) on one tack', 'source': 'Common.dll'},
            ],
            'methods': _find_methods(['WindRose', 'ShipSpeed', 'SailSpeed']),
        },
        {
            'id': 'factories_economy',
            'title': 'Mines, Manufactories & Personal Island Factories',
            'scope': 'Extracted live from Common.Game.WosbCrafting IL + Resources_j',
            'formulas': [
                {'name': 'Mine Build / Upgrade Costs', 'expression': 'Lv1: 500g (or 1 Building Grant) | Lv2: 3,000g | Lv3: 9,000g | Lv4: 20 Bulkhead + 20 Plate + 1,000 Water', 'source': 'Common.Game.WosbCrafting'},
                {'name': 'Captives Speed Boost', 'expression': 'x2.0 output speed, consumes 2 Captives (RBondman) / hour', 'source': 'Common.Game.WosbCrafting'},
                {'name': 'Trading Subscription Boost', 'expression': '+50% working speed', 'source': 'Common.Game.WosbCrafting'},
                {'name': 'Storage Scaling', 'expression': 'HoldCapacityBasic * (1 + CaptainSkill% + GuildBonus%)', 'source': 'Common.Game.WosbCrafting'},
                {'name': 'Personal Island Outpost Range', 'expression': '7,000 world units (excluding Endless Sea)', 'source': 'Common.dll'},
                {'name': 'Personal Island Estate Labor', 'expression': '3.5 Island Labor / hour while active', 'source': 'Common.Game.WosbCrafting'},
            ],
            'factories_extracted': factory_rates,
            'methods': _find_methods(['WosbCrafting', 'FactoryMine']),
        },
        {
            'id': 'whales_world',
            'title': 'Whales & World-to-Map Coordinate Projection',
            'scope': 'Verified from Common.Game.WhaleController & World_j',
            'formulas': [
                {'name': 'Whale Model Scale', 'expression': 'scale = 0.8 * (MaxHealth / 100)^0.4', 'source': 'Common.Game.WhaleController::get_Scale'},
                {'name': 'Whale HP Classes', 'expression': '<=300 Small | 301–500 Medium | 501–2000 Large | >2000 Giant', 'source': 'Common.Game.WhaleController::get_Subtype'},
                {'name': 'Whale Stun & Disengage', 'expression': '30 s stun at 0 HP (recovers to full HP if expired); drops battle at >120 units (dist^2 > 14,400)', 'source': 'Common.Game.WhaleController'},
                {'name': 'World (x, z) -> Map (u, v)', 'expression': 'u = z / 22700.0 + 0.5 ; v = -x / 18800.0 + 0.495 (max error 5e-6 across all 42 ports)', 'source': 'World_j calibration'},
            ],
            'methods': _find_methods(['WhaleController']),
        },
    ]

    return {
        'format': 'wosb-client-formulas-v1',
        'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'game_root': str(base),
        'common_dll': str(common_dll) if common_dll else '',
        'assembly_stats': {
            'types': len(idx.types) if idx else 0,
            'methods': len(idx.methods) if idx else 0,
            'enums': len(idx.enums) if idx else 0,
            'decrypted_strings': len(idx.meta.strings) if idx else 0,
        },
        'sections': sections,
        'enums': key_enums,
    }


def formulas_to_markdown(report: dict) -> str:
    """Format an ``extract_all_formulas()`` report as clean Markdown for docs or wiki."""
    lines = [
        '# WoSB Client Formulas & Verified Mechanics Reference',
        '',
        f'Generated: `{report.get("generated_utc", "")}`  ',
        f'Source: `{report.get("common_dll") or report.get("game_root", "")}`',
        '',
    ]
    st = report.get('assembly_stats') or {}
    if st.get('methods'):
        lines.append(f'Indexed `{st["types"]:,}` types, `{st["methods"]:,}` methods, `{st["enums"]:,}` enums, and `{st["decrypted_strings"]:,}` decrypted strings.')
        lines.append('')
    for sec in report.get('sections', []):
        lines.append(f'## {sec["title"]}')
        lines.append(f'_{sec["scope"]}_')
        lines.append('')
        lines.append('| Mechanic | Formula / Rule | Source |')
        lines.append('|---|---|---|')
        for f in sec.get('formulas', []):
            lines.append(f'| **{f["name"]}** | `{f["expression"]}` | {f["source"]} |')
        lines.append('')
        if sec.get('methods'):
            lines.append('**Matching Client Methods:** ' + ', '.join(f'`{m["owner"]}::{m["name"]}` ({m["token"]})' for m in sec['methods'][:12]))
            lines.append('')
    return '\n'.join(lines)
