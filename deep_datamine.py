"""Deep read-only static client datamining engine for WoSB Workbench.

Mines maximum wiki-ready gameplay data strictly from local client files
(_lzcommon.wosb JSON tables, en-US.lang localization, Common.dll /
WorldOfSeaBattles.dll .NET metadata, and optional local ILSpy C# sources):

1. EntityResolver           Resolves 1-based / 0-based numeric IDs and string keys
                            against en-US.lang and _lzcommon.wosb tables.
2. Sea Loot & Drop Miner    Parses Common/Game/WosbLoot.cs GoodsGenerator tables,
                            weighted drops, Rand.Chanse() probabilities, InterestPoints
                            rewards, and ArenaUpgrades probabilities with resolved names.
3. Shared Mechanics Miner   Extracts const fields, lookup dictionaries (SeaStates,
                            WindPower, SkydomeStates, etc.), and switch tables across
                            Common/Game/*.cs and Common/Resources/*.cs (with dnfile fallback).
4. Underused Tables Miner   Cross-references RangInfo, Achievements, PortLevelBonuses,
                            GuildBonuses, GuildTitles, PowderKegs, MapsArena, ArenaUpgrades,
                            MapsForPassing waves, ShipDesingElements (incl. stat bonuses),
                            EnvDesingElements, WindRoses, and ProceduralPresets.
5. Enums & State Contract   Categorizes all Common.dll enums and IMPSerializable client-server
                            DTO/packet definitions by gameplay subsystem.

Strictly read-only on game folders; never loads/executes game code and never
connects to or probes remote servers.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ENGINE = str(_HERE / 'engine')
if _ENGINE not in sys.path:
    sys.path.insert(0, _ENGINE)

import asset_recreator
import client_inspector
from workbench_db import home as workbench_home


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _parse_lang_file(path: Path) -> dict[str, str]:
    """Parse WoSB .lang file ('key value' per line, ignoring // comments)."""
    out: dict[str, str] = {}
    if not path or not path.is_file():
        return out
    text = path.read_text(encoding='utf-8-sig', errors='replace')
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('//'):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            out[parts[0]] = parts[1].replace('$', ' / ').strip()
        elif len(parts) == 1:
            out[parts[0]] = ''
    return out


def _find_decompiled_root(data_home: Path | None = None) -> Path | None:
    """Locate the newest local ILSpy decompiled Common C# directory, if available."""
    base = Path(data_home) if data_home else workbench_home()
    candidates = [
        base / 'Research' / 'Decompiled' / 'game',
        base / 'Research' / 'Decompiled',
    ]
    for cand in candidates:
        if (cand / 'Common').is_dir():
            return cand
    return None


def _load_lzcommon_tables(game_root: Path, data_home: Path | None = None) -> tuple[dict[str, object], dict[str, str]]:
    """Load all top-level JSON tables from _lzcommon.wosb (or cached LocalRecreation) + en-US.lang."""
    base = asset_recreator.resolve_game_data_root(game_root)
    lang_path = base / 'CommonData' / 'Localization' / 'en-US.lang'
    if not lang_path.is_file():
        lang_path = base / 'en-US.lang'
    en = _parse_lang_file(lang_path)

    tables: dict[str, object] = {}

    # 1. Try reading directly from _lzcommon.wosb (always authoritative for current install)
    archive = base / 'CommonData' / '_lzcommon.wosb'
    if not archive.is_file():
        archive = base / '_lzcommon.wosb'
    thera = base / 'Libs' / 'TheraEngine.dll'
    if not thera.is_file():
        thera = base / 'TheraEngine.dll'

    if archive.is_file() and thera.is_file():
        try:
            import pyzipper
            from client_metadata import Metadata

            pw = Metadata(thera).archive_password()
            with pyzipper.AESZipFile(archive) as zf:
                zf.setpassword(pw)
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    rel = info.filename.replace('\\', '/')
                    if '/' in rel:
                        continue
                    stem = Path(rel).stem
                    raw = zf.read(info.filename)
                    try:
                        txt = raw.decode('utf-8-sig')
                        txt = re.sub(r',(\s*[}\]])', r'\1', txt)
                        tables[stem] = json.loads(txt)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
        except Exception:
            pass

    # 2. Fallback to LocalRecreation/Data_JSON or Reports/Scan1/Catalog/RawData
    if not tables:
        dh = Path(data_home) if data_home else workbench_home()
        for folder in (dh / 'LocalRecreation' / 'Data_JSON', dh / 'Reports' / 'Scan1' / 'Catalog' / 'RawData'):
            if folder.is_dir():
                for jf in folder.glob('*.json'):
                    try:
                        tables[jf.stem] = json.loads(jf.read_text(encoding='utf-8-sig', errors='replace'))
                    except Exception:
                        continue
                if tables:
                    break
        if not en:
            lp = dh / 'LocalRecreation' / 'Localization' / 'en-US.lang'
            if lp.is_file():
                en = _parse_lang_file(lp)

    return tables, en


class EntityResolver:
    """Resolve WoSB numeric IDs (1-based for items/ammo/kegs/ships/units; 0-based for ports) to English names."""

    def __init__(self, tables: dict[str, object], en: dict[str, str]):
        self.tables = tables
        self.en = en
        self._res = tables.get('Resources_j') or tables.get('Resources') or []
        self._ammo = tables.get('CannonBalls_j') or tables.get('CannonBalls') or []
        self._kegs = tables.get('PowderKegs_j') or tables.get('PowderKegs') or []
        self._cannons = tables.get('Cannons_j') or tables.get('Cannons') or []
        self._ships = tables.get('ShipsToPlay_j') or tables.get('ShipsToPlay') or []
        self._units = tables.get('UnitsInfo_j') or tables.get('UnitsInfo') or []
        self._upgrades = tables.get('ShipUpgradesNew_j') or tables.get('ShipUpgradesNew') or []
        self._skills = tables.get('CaptainSkills_j') or tables.get('CaptainSkills') or []
        self._ports = tables.get('WorldPorts_j') or tables.get('WorldPorts') or []

    def lang(self, key: str, default: str = '') -> str:
        if not key:
            return default
        for cand in (key, f'{key}_name', key.lower(), f'{key.lower()}_name'):
            if cand in self.en and self.en[cand]:
                return self.en[cand]
        return default or key

    def desc(self, key: str) -> str:
        if not key:
            return ''
        for cand in (f'{key}_desc', f'{key.lower()}_desc', f'{key}_description'):
            if cand in self.en and self.en[cand]:
                return self.en[cand]
        return ''

    def _from_1based(self, arr, idx_1based: int, prefix: str, field: str = 'ID') -> str:
        if isinstance(arr, list) and 1 <= idx_1based <= len(arr):
            row = arr[idx_1based - 1]
            if isinstance(row, dict):
                key = str(row.get(field) or row.get('Name') or '').strip()
                if key:
                    return self.lang(key, key)
        return f'{prefix} #{idx_1based}'

    def resource(self, idx: int) -> str:
        return self._from_1based(self._res, idx, 'Resource')

    def ammo(self, idx: int) -> str:
        return self._from_1based(self._ammo, idx, 'Ammo')

    def powder_keg(self, idx: int) -> str:
        return self._from_1based(self._kegs, idx, 'PowderKeg')

    def cannon(self, idx: int) -> str:
        return self._from_1based(self._cannons, idx, 'Cannon')

    def ship(self, idx: int) -> str:
        if isinstance(self._ships, list) and 1 <= idx <= len(self._ships):
            row = self._ships[idx - 1]
            if isinstance(row, dict):
                for f in ('Name', 'ID', 'StaticInfoID'):
                    k = str(row.get(f) or '').strip()
                    if k:
                        name = self.lang(k, '')
                        if name and name != k:
                            return name
                        return k
        return f'Ship #{idx}'

    def unit(self, idx: int) -> str:
        return self._from_1based(self._units, idx, 'Unit')

    def port(self, idx_0based: int) -> str:
        k = f'nport_{idx_0based}'
        if k in self.en and self.en[k]:
            return self.en[k]
        if isinstance(self._ports, list) and 0 <= idx_0based < len(self._ports):
            row = self._ports[idx_0based]
            if isinstance(row, dict):
                return str(row.get('Name') or f'Port #{idx_0based}')
        return f'Port #{idx_0based}'


# ------------------------------------------------------------------ 1. Sea Loot & Drop Tables

def _extract_balanced_call(text: str, open_paren_pos: int) -> tuple[str, int]:
    """Return substring inside (...) starting at open_paren_pos and index after closing ')'."""
    depth = 0
    in_str = False
    esc = False
    i = open_paren_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    return text[open_paren_pos + 1:i], i + 1
        i += 1
    return text[open_paren_pos + 1:], n


def _split_top_level_args(arg_str: str) -> list[str]:
    args: list[str] = []
    cur: list[str] = []
    depth_p = depth_b = depth_k = 0
    in_str = False
    esc = False
    for ch in arg_str:
        if in_str:
            cur.append(ch)
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            cur.append(ch)
        elif ch == '(':
            depth_p += 1; cur.append(ch)
        elif ch == ')':
            depth_p -= 1; cur.append(ch)
        elif ch == '{':
            depth_b += 1; cur.append(ch)
        elif ch == '}':
            depth_b -= 1; cur.append(ch)
        elif ch == '[':
            depth_k += 1; cur.append(ch)
        elif ch == ']':
            depth_k -= 1; cur.append(ch)
        elif ch == ',' and depth_p == 0 and depth_b == 0 and depth_k == 0:
            args.append(''.join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        args.append(''.join(cur).strip())
    return args


def _resolve_loot_body(body: str, resolver: EntityResolver) -> list[dict]:
    """Parse C# loot generator body for item drops, chances, weighted picks, and special flags."""
    drops: list[dict] = []
    seen = set()
    claimed_items = set()

    def _add(kind: str, item_id: int | None, name: str, chance: str, detail: str, *, is_fallback: bool = False):
        if is_fallback and item_id is not None and (kind, item_id) in claimed_items:
            return
        sig = (kind, item_id, chance, detail)
        if sig in seen:
            return
        seen.add(sig)
        if not is_fallback and item_id is not None:
            claimed_items.add((kind, item_id))
        drops.append({
            'kind': kind,
            'id': item_id,
            'name': name,
            'chance': chance,
            'detail': detail,
        })

    def _extract_exs_calls(src_text: str, prefix_pat: str):
        out = []
        for em in re.finditer(prefix_pat, src_text):
            arg_str, _ = _extract_balanced_call(src_text, em.end() - 1)
            parts = _split_top_level_args(arg_str)
            if len(parts) >= 2 and parts[0].strip().isdigit():
                out.append((em.group(1) if em.lastindex else '', int(parts[0].strip()), parts[1].strip()))
        return out

    # 1. Cumulative probability ladder: if (num < (num2 += 56f)) { ... } else if ...
    cum_pat = re.compile(
        r'(?:if|else\s+if)\s*\(\s*\w+\s*<\s*(?:\(\s*\w+\s*\+=\s*([\d.]+)f?\s*\)|\+\+\w+)\s*\)\s*\{([^}]*)\}',
        re.S,
    )
    fn_map = {
        'Ammo': ('ammo', resolver.ammo),
        'Resources': ('resource', resolver.resource),
        'PowderKegs': ('powderkeg', resolver.powder_keg),
        'Crew': ('crew', resolver.unit),
        'Cannons': ('cannon', resolver.cannon),
    }
    for m in cum_pat.finditer(body):
        pct = f"{m.group(1)}%" if m.group(1) else "1%"
        blk = m.group(2)
        if 'MineTrapInside' in blk:
            _add('trap', None, 'Mine Trap', pct, 'MineTrapInside = true')
        for cat, iid, qty in _extract_exs_calls(blk, r'(Ammo|Resources|PowderKegs|Crew|Cannons)\.Exs\s*\('):
            kind, fn = fn_map[cat]
            _add(kind, iid, fn(iid), pct, qty)

    # 2. Rand.PickWeighted tuples: ((24, Rand.RangeInt(15, 26)), 35f)
    for wm in re.finditer(r'Rand\.PickWeighted[^(]*\(', body):
        arg_str, _ = _extract_balanced_call(body, wm.end() - 1)
        for item_arg in _split_top_level_args(arg_str):
            tm = re.match(r'^\(\s*\(\s*(\d+)\s*,\s*(.+)\)\s*,\s*([\d.]+)f?\s*\)$', item_arg.strip())
            if tm:
                iid = int(tm.group(1))
                _add('resource', iid, resolver.resource(iid), f'{tm.group(3)}% weight', f'qty={tm.group(2).strip()}')

    # 3. Conditional Rand.Chanse(pct) blocks
    for cm in re.finditer(r'Rand\.Chanse\(\s*([\d.]+)f?\s*\)\s*\)\s*\{([^}]*)\}', body):
        pct = f'{cm.group(1)}%'
        blk = cm.group(2)
        for _c, iid, qty in _extract_exs_calls(blk, r'(?:Exs|AddOrRemove)\s*\('):
            _add('resource', iid, resolver.resource(iid), pct, qty)
        for im in re.finditer(r'(\w+)\s*\[\s*(\d+)\s*\]\s*(?:\+\+|\+=|=)\s*([^;\n]+)?', blk):
            var, iid = im.group(1), int(im.group(2))
            is_ammo = (var == 'gSI2' and 'new DropBonusInfo(' in body and f', {var},' in body)
            kind = 'ammo' if is_ammo else 'resource'
            name = resolver.ammo(iid) if is_ammo else resolver.resource(iid)
            det = (im.group(3) or '+1').strip()
            _add(kind, iid, name, pct, det[:80])

    # 4. Direct Exs / AddOrRemove / gSI[id] calls (only if not already claimed with an exact %)
    for cat, iid, qty in _extract_exs_calls(body, r'(Ammo|Resources|PowderKegs|Crew|Cannons)\.Exs\s*\('):
        kind, fn = fn_map[cat]
        _add(kind, iid, fn(iid), 'base/roll', qty, is_fallback=True)

    for _c, iid, qty in _extract_exs_calls(body, r'(?:gSI|gSI2)\.(?:Exs|AddOrRemove)\s*\('):
        _add('resource', iid, resolver.resource(iid), 'base/roll', qty, is_fallback=True)

    for bm in re.finditer(r'gSI\s*\[\s*(\d+)\s*\]\s*(?:\+\+|\+=|=)\s*([^;\n]+)?', body):
        iid = int(bm.group(1))
        det = (bm.group(2) or '+1').strip()
        _add('resource', iid, resolver.resource(iid), 'base/roll', det[:80], is_fallback=True)

    for pm in re.finditer(r'Rand\.Pick<int>\(([\d,\s]+)\)', body):
        ids = [int(x.strip()) for x in pm.group(1).split(',') if x.strip().isdigit()]
        names = ', '.join(f'{resolver.resource(i)} (#{i})' for i in ids)
        _add('pool', None, 'Random Resource Pool', f'1/{len(ids)} each', names)

    if 'BonusXp' in body:
        xm = re.search(r'BonusXp\s*=\s*([^,\n}]+)', body)
        _add('xp', None, 'Bonus XP', 'guaranteed', xm.group(1).strip() if xm else 'BonusXp')
    if 'Server_WhaleHealth' in body:
        wm = re.search(r'Server_WhaleHealth\s*=\s*([^,\n}]+)', body)
        _add('whale', None, 'Whale / Iceberg HP', 'spawn stat', wm.group(1).strip() if wm else 'Server_WhaleHealth')

    return drops


def mine_loot_tables(decompiled_root: Path | None, resolver: EntityResolver) -> dict:
    """Mine sea floating loot generators (WosbLoot.cs), POI research rewards, and Arena upgrade rolls."""
    sea_generators: list[dict] = []
    wosb_loot_path = None
    if decompiled_root:
        for cand in (
            decompiled_root / 'Common' / 'Common' / 'Game' / 'WosbLoot.cs',
            decompiled_root / 'Common' / 'Game' / 'WosbLoot.cs',
        ):
            if cand.is_file():
                wosb_loot_path = cand
                break

    if wosb_loot_path is not None:
        src = wosb_loot_path.read_text(encoding='utf-8', errors='replace')
        # Index helper methods on nested compiler-generated class `a` (e.g. WosbLoot.a.A.A)
        helper_bodies: dict[str, str] = {}
        for hm in re.finditer(r'internal\s+DropBonusInfo\s+(\w+)\s*\([^)]*\)\s*\{', src):
            mname = hm.group(1)
            brace_start = hm.end() - 1
            depth = 0
            i = brace_start
            while i < len(src):
                if src[i] == '{':
                    depth += 1
                elif src[i] == '}':
                    depth -= 1
                    if depth == 0:
                        helper_bodies[mname] = src[brace_start:i + 1]
                        break
                i += 1

        # Extract all `new GoodsGenerator(...)` entries
        idx = 0
        pat = re.compile(r'new\s+GoodsGenerator\s*\(')
        for m in pat.finditer(src):
            arg_text, _ = _extract_balanced_call(src, m.end() - 1)
            args = _split_top_level_args(arg_text)
            if len(args) < 5:
                continue
            weight_expr = args[0]
            try:
                weight_num = float(weight_expr.rstrip('fF'))
            except ValueError:
                weight_num = None
            model = args[1].replace('DropModel.', '')
            method = args[2].replace('NDropInteropMethod.', '')
            effects = args[3].replace('DropServerEffect.', '')
            gen_expr = args[4]
            cond_expr = args[5] if len(args) >= 6 else ''

            body = gen_expr
            # Resolve compiler-generated method group reference like `WosbLoot.a.A.A`
            mg = re.search(r'WosbLoot\.a\.A\.(\w+)', gen_expr)
            if mg and mg.group(1) in helper_bodies:
                body = helper_bodies[mg.group(1)]

            line_no = src[:m.start()].count('\n') + 1
            idx += 1
            sea_generators.append({
                'index': idx,
                'drop_model': model,
                'weight_expr': weight_expr,
                'weight_numeric': weight_num,
                'interaction': method,
                'server_effects': effects,
                'condition': cond_expr.replace('() => ', '').strip(),
                'drops': _resolve_loot_body(body, resolver),
                'source': f'Common/Game/WosbLoot.cs:L{line_no}',
            })

        total_w = sum(g['weight_numeric'] for g in sea_generators if isinstance(g['weight_numeric'], float))
        for g in sea_generators:
            if isinstance(g['weight_numeric'], float) and total_w > 0:
                g['spawn_share_pct'] = round(100.0 * g['weight_numeric'] / total_w, 2)
            else:
                g['spawn_share_pct'] = None

    # InterestPoints_j rewards
    pois: list[dict] = []
    raw_pois = resolver.tables.get('InterestPoints_j') or resolver.tables.get('InterestPoints') or []
    if isinstance(raw_pois, list):
        for p in raw_pois:
            if not isinstance(p, dict):
                continue
            pid = p.get('Id', '')
            reward = p.get('ResearchReward')
            pois.append({
                'id': pid,
                'name': resolver.lang(str(pid), str(pid)),
                'category': p.get('Category', ''),
                'interaction': p.get('InteractionType', ''),
                'model': p.get('ModelName', ''),
                'reward': reward,
            })

    # ArenaUpgrades_j probabilities
    arena_rolls: list[dict] = []
    raw_au = resolver.tables.get('ArenaUpgrades_j') or resolver.tables.get('ArenaUpgrades') or []
    if isinstance(raw_au, list):
        for i, row in enumerate(raw_au, 1):
            if not isinstance(row, dict):
                continue
            arena_rolls.append({
                'index': i,
                'probability': row.get('Probability'),
                'max_quantity': row.get('MaxQuantity'),
                'effects': row.get('Effects'),
            })

    return {
        'wosb_loot_source': str(wosb_loot_path) if wosb_loot_path else '',
        'sea_generators_count': len(sea_generators),
        'sea_generators': sea_generators,
        'interest_points_count': len(pois),
        'interest_points': pois,
        'arena_upgrades_count': len(arena_rolls),
        'arena_upgrades': arena_rolls,
    }


# ------------------------------------------------------------------ 2. Shared Mechanics & Constants Miner

_DOMAIN_RULES = [
    ('Combat & Ballistics', re.compile(r'^(Cannon|Bullet|Projectile|Ballistic|Damage|Mortar|Firegun|PowderKeg)', re.I)),
    ('Fire, Flooding & Hull', re.compile(r'^(ShipFirstHp|Microburning|ShipDynamic|PlayerShipDynamic|ShipHit)', re.I)),
    ('Sailing, Physics & Weather', re.compile(r'^(ShipPhysics|WeatherEngine|CollisionCore|Ocean|Wind|Sail)', re.I)),
    ('Boarding & Crew', re.compile(r'^(Boarding|Abordage|WosbCrew|UnitInfo|Crew)', re.I)),
    ('Ports, Trading & Economy', re.compile(r'^(PortDevelopment|TradeOrder|TraderOffer|WosbTrading|IslePort|Auction|Market)', re.I)),
    ('Factions, Guilds & Politics', re.compile(r'^(Fraction|Guild|Clan|Politics|PortCaputre)', re.I)),
    ('Crafting & Personal Islands', re.compile(r'^(WosbCrafting|PersonalIsle|PlayerShipyard|Factory|Mine)', re.I)),
    ('Bonuses, Skills & Upgrades', re.compile(r'^(ComplexBonus|ShipBonus|Upgrade|CaptainSkill|ShipUpgrade|Bonus)', re.I)),
    ('Quests, NPCs, Arena & Events', re.compile(r'^(WosbNpcs|NpcShip|Quest|Arena|CalendarEvents|Achievement|Event)', re.I)),
    ('Whales & Sea Loot', re.compile(r'^(Whale|WosbLoot|Iceberg|Drop)', re.I)),
]


def _classify_domain(stem: str) -> str:
    for domain, pat in _DOMAIN_RULES:
        if pat.search(stem):
            return domain
    return 'Other Shared Systems'


_CONST_PAT = re.compile(
    r'^\s*(public|internal|protected|private)\s+(?:const|static\s+readonly)\s+'
    r'(float|double|int|uint|long|short|byte|bool|decimal|string)\s+'
    r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;]+);',
    re.M,
)

_DICT_PAT = re.compile(
    r'public\s+static\s+readonly\s+Dictionary<([^>]+)>\s+([A-Za-z_]\w*)\s*=\s*new\s+Dictionary<[^>]+>\s*\{([^}]+)\};',
    re.S,
)


def mine_shared_mechanics(decompiled_root: Path | None, game_root: Path) -> dict:
    """Mine real gameplay constants, lookup dictionaries, and switch tables from Common.dll / C# sources."""
    by_domain: dict[str, list[dict]] = defaultdict(list)
    dictionaries: list[dict] = []
    switch_tables: list[dict] = []
    files_scanned = 0

    if decompiled_root and (decompiled_root / 'Common').is_dir():
        common_root = decompiled_root / 'Common'
        for cs in sorted(common_root.rglob('*.cs')):
            rel = cs.relative_to(common_root).as_posix()
            # Focus on gameplay & resource definition namespaces
            rel_check = '/' + rel
            if not any(seg in rel_check for seg in ('/Game/', '/Resources/', '/Account/', '/Data/', 'UWPhysicsWOSLib')):
                continue
            files_scanned += 1
            src = cs.read_text(encoding='utf-8', errors='replace')
            domain = _classify_domain(cs.stem)

            # 1. Named constants
            for m in _CONST_PAT.finditer(src):
                vis, ctype, name, val = m.group(1), m.group(2), m.group(3), m.group(4).strip()
                # Skip obfuscated 1-2 char private names like `m_A`, `a`, `B`
                if re.match(r'^(m_)?[A-Za-z]{1,2}$', name):
                    continue
                if len(val) > 140 or 'C12DC519_' in val:
                    continue
                line_no = src[:m.start()].count('\n') + 1
                by_domain[domain].append({
                    'class': cs.stem,
                    'name': name,
                    'type': ctype,
                    'visibility': vis,
                    'value': val,
                    'source': f'{rel}:L{line_no}',
                })

            # 2. Static lookup dictionaries (SeaStates, WindPower, SkydomeStates, etc.)
            for dm in _DICT_PAT.finditer(src):
                key_val, dname, body = dm.group(1), dm.group(2), dm.group(3)
                entries = {}
                for part in _split_top_level_args(body):
                    em = re.match(r'^\[([^\]]+)\]\s*=\s*(.+)$', part.strip(), re.S)
                    if em:
                        entries[em.group(1).strip()] = ' '.join(em.group(2).split())
                if entries:
                    line_no = src[:dm.start()].count('\n') + 1
                    dictionaries.append({
                        'domain': domain,
                        'class': cs.stem,
                        'name': dname,
                        'signature': f'Dictionary<{key_val}>',
                        'entries': entries,
                        'source': f'{rel}:L{line_no}',
                    })

            # 3. Clean numeric switch tables (like PortDevelopment.GetLevelCost)
            for sm in re.finditer(r'switch\s*\((\w+)\)\s*\{([^}]{20,1800})\}', src):
                var_name, sbody = sm.group(1), sm.group(2)
                cases = re.findall(r'case\s+(-?\d+|[\w.]+)\s*:\s*(?:return\s+|\w+\s*=\s*)([^;\n]+);', sbody)
                if len(cases) >= 4:
                    # Find enclosing method name
                    head_slice = src[max(0, sm.start() - 500):sm.start()]
                    meth = re.findall(r'(?:public|internal|private|protected)\s+(?:static\s+)?[\w<>\[\],.?]+\s+([A-Za-z_]\w{2,})\s*\(', head_slice)
                    method_name = meth[-1] if meth else '(anonymous)'
                    line_no = src[:sm.start()].count('\n') + 1
                    switch_tables.append({
                        'domain': domain,
                        'class': cs.stem,
                        'method': method_name,
                        'switch_var': var_name,
                        'mapping': {k: v.strip() for k, v in cases if 'C12DC519_' not in v},
                        'source': f'{rel}:L{line_no}',
                    })

    # Always include verified formulas from client_inspector (works even with zero ILSpy)
    formulas = client_inspector.extract_all_formulas(game_root)

    total_consts = sum(len(v) for v in by_domain.values())
    return {
        'files_scanned': files_scanned,
        'constants_count': total_consts,
        'dictionaries_count': len(dictionaries),
        'switch_tables_count': len(switch_tables),
        'constants_by_domain': dict(by_domain),
        'lookup_dictionaries': dictionaries,
        'switch_tables': switch_tables,
        'verified_formulas': formulas,
    }


# ------------------------------------------------------------------ 3. Underused _lzcommon Tables Miner

def mine_lzcommon_tables(resolver: EntityResolver) -> dict:
    """Mine & cross-link all rich, under-used _lzcommon.wosb tables with resolved English names."""
    t = resolver.tables

    # 1. Captain Ranks (RangInfo)
    ranks = []
    cum_xp = 0
    for i, row in enumerate(t.get('RangInfo_j') or [], 1):
        xp = int(row.get('Xp', 0)) if isinstance(row, dict) else 0
        cum_xp += xp
        ranks.append({'rank': i, 'xp_to_next': xp, 'cumulative_xp': cum_xp})

    # 2. Achievements
    achievements = []
    for row in t.get('Achievements_j') or []:
        if not isinstance(row, dict):
            continue
        aid = str(row.get('ID') or row.get('Name') or '')
        name_key = str(row.get('Name') or aid)
        achievements.append({
            'id': aid,
            'name': resolver.lang(name_key, name_key),
            'description': resolver.desc(name_key),
            'category': row.get('UiCategory', ''),
            'rating_weight': row.get('CommonRatingWeight', 0),
            'single_give': bool(row.get('IsSingleGive')),
            'enum_ref': row.get('ReferencesAsEnum', ''),
        })

    # 3. Port Level Bonuses
    port_bonuses = []
    for row in t.get('PortLevelBonuses_j') or []:
        if not isinstance(row, dict):
            continue
        btype = str(row.get('Type', ''))
        port_bonuses.append({
            'type': btype,
            'name': resolver.lang(btype, btype),
            'receiver': row.get('Receiver', ''),
            'level_values': row.get('LevelValues') or [],
        })

    # 4. Guild Bonuses & Guild Titles
    guild_bonuses = []
    for row in t.get('GuildBonuses_j') or []:
        if not isinstance(row, dict):
            continue
        btype = str(row.get('Type', ''))
        guild_bonuses.append({
            'type': btype,
            'name': resolver.lang(btype, btype),
            'duration_days': row.get('DurationDays', 0),
            'level_values': row.get('LevelValues') or [],
            'level_prices': row.get('LevelPrices') or [],
        })

    guild_titles = []
    for row in t.get('GuildTitles_j') or []:
        if not isinstance(row, dict):
            continue
        tname = str(row.get('Name', ''))
        guild_titles.append({
            'name': resolver.lang(tname, tname),
            'raw_name': tname,
            'faction': row.get('Fraction', ''),
            'place': row.get('Place', ''),
            'winner_reward_mint': row.get('WinnerRewardMint', 0),
        })

    # 5. Powder Kegs
    kegs = []
    for idx, row in enumerate(t.get('PowderKegs_j') or [], 1):
        if not isinstance(row, dict):
            continue
        kid = str(row.get('ID', ''))
        if kid == 'removed':
            continue
        kegs.append({
            'id_num': idx,
            'key': kid,
            'name': resolver.lang(kid, kid),
            'mass': row.get('Mass', 0),
            'damage': row.get('Damage', 0),
            'trigger_radius': row.get('TriggerRadius', 0),
            'damage_radius': row.get('DamageRadius', 0),
            'kegs_count': row.get('KegsCount', 0),
            'reload_sec': row.get('ReloadSec', 0),
            'crew_usage': row.get('CrewUsage', 0),
            'shop_gold': row.get('ShopGold', 0),
            'shop_voodoo': row.get('ShopVuduSkull', 0),
            'shop_war_marks': row.get('ShopWarMarks', 0),
            'is_rare': bool(row.get('IsRare')),
        })

    # 6. Arena Maps & PvE Missions
    arena_maps = []
    for row in t.get('MapsArena_j') or []:
        if not isinstance(row, dict):
            continue
        mname = str(row.get('MapName', ''))
        arena_maps.append({
            'name': resolver.lang(mname, mname),
            'raw_name': mname,
            'mode': row.get('GameplayMode', ''),
            'style': row.get('Style', ''),
            'size': row.get('Size', ''),
            'object_count': len(row.get('Objects') or []),
        })

    pve_missions = []
    for row in t.get('MapsForPassing_j') or []:
        if not isinstance(row, dict):
            continue
        mname = str(row.get('MapName', ''))
        waves = row.get('Waves') or []
        pve_missions.append({
            'name': resolver.lang(mname, mname),
            'raw_name': mname,
            'mode': row.get('Mode', ''),
            'max_ship_rank': row.get('MaxShipRank', ''),
            'players_count': row.get('PlayersCount', ''),
            'scrolls_cost': row.get('ScrollsCost', 0),
            'marks_bonus': row.get('MarksBonus', 0),
            'vskulls_bonus': row.get('VSkullsBonus', 0),
            'wave_count': len(waves),
            'waves_summary': [
                {
                    'wave': wi + 1,
                    'keys': sorted(w.keys()) if isinstance(w, dict) else [],
                    'enemy_entries': len(w.get('Enemies') or w.get('Npcs') or w.get('Ships') or []) if isinstance(w, dict) else 0,
                }
                for wi, w in enumerate(waves[:25])
            ],
        })

    # 7. Ship Design Elements (595 cosmetics — highlight ALL items with gameplay stat bonuses!)
    ship_designs_raw = t.get('ShipDesingElements_j') or []
    design_cats = Counter()
    designs_with_bonuses = []
    for row in ship_designs_raw:
        if not isinstance(row, dict):
            continue
        cat = str(row.get('Category') or 'Other')
        design_cats[cat] += 1
        btype = row.get('BonusEffectType')
        bval = row.get('BonusEffectValue')
        if btype not in (None, '', 0, 'None') and bval not in (None, 0, 0.0):
            dname = str(row.get('Name', ''))
            designs_with_bonuses.append({
                'name': resolver.lang(dname, dname),
                'raw_name': dname,
                'category': cat,
                'in_shop': bool(row.get('InShop')),
                'bonus_type': str(btype),
                'bonus_value': bval,
                'texture': row.get('Texture', ''),
            })

    # 8. Env Design Elements (Personal Island / Environment Decor)
    env_decor = []
    for row in t.get('EnvDesingElements_j') or []:
        if not isinstance(row, dict):
            continue
        ename = str(row.get('Name', ''))
        env_decor.append({
            'name': resolver.lang(ename, ename),
            'raw_name': ename,
            'in_shop': bool(row.get('InShop')),
            'icon': row.get('IconName', ''),
        })

    # 9. Wind Roses & Procedural Presets
    wind_roses = t.get('WindRoses_j') or []
    proc_presets = t.get('ProceduralPresets_j') or []
    proc_summary = {
        'count': len(proc_presets) if isinstance(proc_presets, list) else 0,
        'sample_names': [p.get('Name', '') for p in proc_presets[:20] if isinstance(p, dict)] if isinstance(proc_presets, list) else [],
    }

    return {
        'ranks': ranks,
        'achievements': achievements,
        'port_level_bonuses': port_bonuses,
        'guild_bonuses': guild_bonuses,
        'guild_titles': guild_titles,
        'powder_kegs': kegs,
        'arena_maps': arena_maps,
        'pve_missions': pve_missions,
        'ship_designs_total': len(ship_designs_raw),
        'ship_designs_by_category': dict(design_cats),
        'ship_designs_with_bonuses': designs_with_bonuses,
        'env_decor': env_decor,
        'wind_roses': wind_roses,
        'procedural_presets': proc_summary,
    }


# ------------------------------------------------------------------ 4. Game Enums & Client-Server State Contract

_SUBSYSTEM_PATTERNS = [
    ('Combat, Damage & Ballistics', re.compile(r'(Damage|Shot|Cannon|Ball|Hit|Fire|Flood|Sink|Burn|Hole|Mortar|Keg|Target|Combat|Battle|Explosion|Penetrat|Armor)', re.I)),
    ('Ships, Sailing & Movement', re.compile(r'(Ship|Sail|Mast|Wind|Physics|Move|Speed|Turn|Rudder|Anchor|Position|Transform|Hull|Design|Skin)', re.I)),
    ('Boarding & Crew', re.compile(r'(Board|Abordage|Crew|Unit|Sailor|Musket|Officer|Captain)', re.I)),
    ('Ports, Trading & Economy', re.compile(r'(Port|Trade|Market|Auction|Order|Gold|Coin|Price|Tax|Shop|Store|Buy|Sell|Currency|Bank|Cargo|Hold|Storage)', re.I)),
    ('Crafting & Personal Islands', re.compile(r'(Craft|Factory|Mine|Recipe|Resource|PersonalIsle|Island|Build|Workshop|Decor|Repair)', re.I)),
    ('Guilds, Factions & Politics', re.compile(r'(Guild|Clan|Fraction|Faction|Nation|Ally|War|Capture|PB|Dispute|Title|Tax|Reputation|Diplomacy)', re.I)),
    ('Arena, PvE & Events', re.compile(r'(Arena|Passing|Wave|Mission|Npc|Bot|Boss|Whale|Event|Calendar|Tournament|Season|Iceberg|Loot|Drop|Chest|Reward)', re.I)),
    ('Quests, Skills & Progression', re.compile(r'(Quest|Skill|Upgrade|Bonus|Effect|Buff|Achievement|Rank|Rang|Xp|Level|Perk|Medal)', re.I)),
    ('World Map & Weather', re.compile(r'(World|Map|Region|Weather|Storm|Ocean|Water|Vortex|Poi|Interest|Zone|Shallow)', re.I)),
    ('Account, Chat & Social', re.compile(r'(Account|Player|Profile|Chat|Message|Friend|Contact|Mail|Invite|Party|Squad|Auth|Login|Session|Ping|Server|Lobby)', re.I)),
]


def _categorize_symbol(name: str) -> str:
    for cat, pat in _SUBSYSTEM_PATTERNS:
        if pat.search(name):
            return cat
    return 'Core / Other'


def mine_enums_and_contract(game_root: Path, data_home: Path | None = None) -> dict:
    """Categorize all Common.dll enums and static client-server packet/DTO definitions."""
    base = asset_recreator.resolve_game_data_root(game_root)
    common_dll = base / 'Libs' / 'Common.dll'
    if not common_dll.is_file():
        common_dll = base / 'Common.dll'

    enums_by_cat: dict[str, list[dict]] = defaultdict(list)
    total_enums = 0
    if common_dll.is_file():
        idx = client_inspector.AssemblyIndex(common_dll)
        for ename, values in sorted(idx.enums.items()):
            short = ename.rsplit('.', 1)[-1]
            cat = _categorize_symbol(short)
            enums_by_cat[cat].append({
                'full_name': ename,
                'name': short,
                'count': len(values),
                'values': values,
            })
            total_enums += 1

    # Load existing Protocol-Definitions-game.json or extract statically
    dh = Path(data_home) if data_home else workbench_home()
    proto = None
    for cand in (
        dh / 'Research' / 'Protocol' / 'Protocol-Definitions-game.json',
        dh / 'Research' / 'Protocol' / 'Protocol-Definitions.json',
    ):
        if cand.is_file():
            try:
                proto = json.loads(cand.read_text(encoding='utf-8'))
                break
            except Exception:
                pass
    if proto is None:
        try:
            import protocol_extract
            proto = protocol_extract.extract(base, label='game', include=r'^(Common|WorldOfSeaBattles)\.dll$')
        except Exception:
            proto = {'message_types': [], 'opcode_enums': [], 'dispatch_hints': []}

    contract_by_sys: dict[str, list[dict]] = defaultdict(list)
    for mt in proto.get('message_types') or []:
        tname = str(mt.get('full_name') or mt.get('name') or '')
        short = tname.rsplit('.', 1)[-1]
        cat = _categorize_symbol(short)
        fields = [
            f"{f.get('name', '?')}: {f.get('type', '?')}"
            for f in (mt.get('fields') or [])[:25]
        ]
        wire = []
        for meth in (mt.get('methods') or []):
            ops = meth.get('wire_ops') or []
            if ops:
                wire.append({'method': meth.get('name', ''), 'ops': [o.get('type') or o.get('call', '') for o in ops[:30]]})
        contract_by_sys[cat].append({
            'name': short,
            'full_name': tname,
            'assembly': mt.get('assembly', ''),
            'field_count': len(mt.get('fields') or []),
            'fields': fields,
            'wire_layouts': wire,
        })

    return {
        'enums_total': total_enums,
        'enums_by_category': dict(enums_by_cat),
        'messages_total': sum(len(v) for v in contract_by_sys.values()),
        'opcode_enums_count': len(proto.get('opcode_enums') or []),
        'dispatch_hints_count': len(proto.get('dispatch_hints') or []),
        'contract_by_subsystem': dict(contract_by_sys),
    }


# ------------------------------------------------------------------ 5. Markdown Renderers

def _md_loot(loot: dict) -> str:
    lines = [
        '# WoSB Sea Loot, POI Rewards & Arena Upgrade Tables',
        '',
        f'Source: `{loot.get("wosb_loot_source") or "Common.dll / _lzcommon.wosb"}`  ',
        f'Sea Drop Generators: **{loot["sea_generators_count"]}** | Interest Points: **{loot["interest_points_count"]}** | Arena Upgrade Cards: **{loot["arena_upgrades_count"]}**',
        '',
        '## 1. Floating Sea Loot & World Drop Generators (`WosbLoot.cs`)',
        '',
        '| # | Drop Model | Weight | Share | Interaction | Effects / Spawn Rules | Condition | Source |',
        '|---:|---|---:|---:|---|---|---|---|',
    ]
    for g in loot.get('sea_generators', []):
        share = f"{g['spawn_share_pct']}%" if g.get('spawn_share_pct') is not None else 'config'
        lines.append(
            f"| {g['index']} | **{g['drop_model']}** | `{g['weight_expr']}` | {share} | `{g['interaction']}` | `{g['server_effects']}` | `{g['condition'] or 'Always'}` | `{g['source']}` |"
        )
    lines += ['', '### Resolved Item Drops per Generator', '']
    for g in loot.get('sea_generators', []):
        lines.append(f"#### {g['index']}. {g['drop_model']} (`{g['source']}`)")
        if g.get('condition'):
            lines.append(f"- **Active condition:** `{g['condition']}`")
        if not g.get('drops'):
            lines.append('- _(Complex dynamic generator — inspect source line directly)_')
        else:
            for d in g['drops']:
                id_tag = f" (#{d['id']})" if d.get('id') is not None else ''
                lines.append(f"- **{d['name']}{id_tag}** [{d['kind']}] — `{d['chance']}` ({d['detail']})")
        lines.append('')

    lines += ['## 2. Arena Upgrade Roll Probabilities (`ArenaUpgrades_j.json`)', '', '| # | Probability | Max Qty | Effects |', '|---:|---:|---:|---|']
    for a in loot.get('arena_upgrades', []):
        lines.append(f"| {a['index']} | `{a['probability']}` | `{a['max_quantity']}` | `{json.dumps(a['effects'], ensure_ascii=False)}` |")

    lines += ['', '## 3. Points of Interest Rewards (`InterestPoints_j.json`)', '', '| ID | Name | Category | Interaction | Research Reward |', '|---|---|---|---|---|']
    for p in loot.get('interest_points', []):
        rew = json.dumps(p['reward'], ensure_ascii=False) if p['reward'] is not None else '—'
        lines.append(f"| `{p['id']}` | {p['name']} | `{p['category']}` | `{p['interaction']}` | `{rew[:120]}` |")
    return '\n'.join(lines) + '\n'


def _md_mechanics(mech: dict) -> str:
    lines = [
        '# WoSB Shared Client-Server Gameplay Constants & Formulas',
        '',
        f'C# files scanned: **{mech["files_scanned"]}** | Named constants: **{mech["constants_count"]}** | Lookup dictionaries: **{mech["dictionaries_count"]}** | Switch tables: **{mech["switch_tables_count"]}**',
        '',
        '## 1. Static Lookup Dictionaries (`Common.dll`)',
        '',
    ]
    for d in mech.get('lookup_dictionaries', []):
        lines.append(f"### {d['class']}.{d['name']} ({d['domain']})")
        lines.append(f"Source: `{d['source']}` — `{d['signature']}`")
        lines.append('')
        lines.append('| Key | Value |')
        lines.append('|---|---|')
        for k, v in d['entries'].items():
            lines.append(f'| `{k}` | `{v}` |')
        lines.append('')

    lines += ['## 2. Numeric Switch Tables', '']
    for sw in mech.get('switch_tables', []):
        lines.append(f"### {sw['class']}.{sw['method']} (`switch ({sw['switch_var']})`)")
        lines.append(f"Source: `{sw['source']}` ({sw['domain']})")
        lines.append('')
        lines.append('| Case | Value |')
        lines.append('|---|---|')
        for k, v in sw['mapping'].items():
            lines.append(f'| `{k}` | `{v}` |')
        lines.append('')

    lines += ['## 3. Gameplay Constants by Domain', '']
    for dom, items in sorted(mech.get('constants_by_domain', {}).items()):
        lines.append(f'### {dom} ({len(items)})')
        lines.append('')
        lines.append('| Class | Constant | Type | Value | Source |')
        lines.append('|---|---|---|---|---|')
        for c in items[:150]:
            lines.append(f"| `{c['class']}` | `{c['name']}` | `{c['type']}` | `{c['value']}` | `{c['source']}` |")
        lines.append('')
    return '\n'.join(lines) + '\n'


def _md_tables(tbl: dict) -> str:
    lines = [
        '# WoSB Under-Used Game Tables (Wiki Reference Pack)',
        '',
        '## 1. Captain Ranks (`RangInfo_j.json`)',
        '',
        '| Rank | XP to Next | Cumulative XP |',
        '|---:|---:|---:|',
    ]
    for r in tbl.get('ranks', []):
        lines.append(f"| {r['rank']} | {r['xp_to_next']:,} | {r['cumulative_xp']:,} |")

    lines += ['', '## 2. Powder Kegs (`PowderKegs_j.json`)', '', '| ID | Name | Damage | Trigger R | Damage R | Count | Reload (s) | Crew | Mass | Gold | Voodoo | War Marks |', '|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for k in tbl.get('powder_kegs', []):
        lines.append(f"| {k['id_num']} | **{k['name']}** | {k['damage']} | {k['trigger_radius']} | {k['damage_radius']} | {k['kegs_count']} | {k['reload_sec']} | {k['crew_usage']} | {k['mass']} | {k['shop_gold']} | {k['shop_voodoo']} | {k['shop_war_marks']} |")

    lines += ['', '## 3. Port Level Bonuses (`PortLevelBonuses_j.json`)', '', '| Bonus | Receiver | Level Values (Lv1..Lv7) |', '|---|---|---|']
    for b in tbl.get('port_level_bonuses', []):
        lines.append(f"| **{b['name']}** (`{b['type']}`) | `{b['receiver']}` | `{b['level_values']}` |")

    lines += ['', '## 4. Guild Bonuses (`GuildBonuses_j.json`)', '', '| Bonus | Days | Level Values | Level Prices |', '|---|---:|---|---|']
    for g in tbl.get('guild_bonuses', []):
        lines.append(f"| **{g['name']}** (`{g['type']}`) | {g['duration_days']} | `{g['level_values']}` | `{g['level_prices']}` |")

    lines += ['', '## 5. Guild Titles (`GuildTitles_j.json`)', '', '| Faction | Place | Title | Winner Mint |', '|---|---|---|---:|']
    for gt in tbl.get('guild_titles', []):
        lines.append(f"| `{gt['faction']}` | `{gt['place']}` | **{gt['name']}** | {gt['winner_reward_mint']} |")

    lines += ['', '## 6. PvE Missions (`MapsForPassing_j.json`)', '', '| Mission | Mode | Max Rank | Players | Scrolls | Marks | Voodoo Skulls | Waves |', '|---|---|---:|---:|---:|---:|---:|---:|']
    for m in tbl.get('pve_missions', []):
        lines.append(f"| **{m['name']}** | `{m['mode']}` | {m['max_ship_rank']} | {m['players_count']} | {m['scrolls_cost']} | {m['marks_bonus']} | {m['vskulls_bonus']} | {m['wave_count']} |")

    lines += ['', '## 7. Arena Maps (`MapsArena_j.json`)', '', '| Arena Map | Mode | Style | Size | Objects |', '|---|---|---|---|---:|']
    for a in tbl.get('arena_maps', []):
        lines.append(f"| **{a['name']}** | `{a['mode']}` | `{a['style']}` | `{a['size']}` | {a['object_count']} |")

    lines += ['', f"## 8. Ship Designs With Gameplay Stat Bonuses ({len(tbl.get('ship_designs_with_bonuses', []))} of {tbl.get('ship_designs_total', 0)})", '', '| Design | Category | In Shop | Bonus Type | Value |', '|---|---|---|---|---|']
    for d in tbl.get('ship_designs_with_bonuses', []):
        lines.append(f"| **{d['name']}** | `{d['category']}` | {'Yes' if d['in_shop'] else 'No'} | `{d['bonus_type']}` | `{d['bonus_value']}` |")

    lines += ['', f"## 9. Achievements ({len(tbl.get('achievements', []))})", '', '| ID | Name | Category | Weight | Single |', '|---|---|---|---:|---|']
    for a in tbl.get('achievements', []):
        lines.append(f"| `{a['id']}` | **{a['name']}** | `{a['category']}` | {a['rating_weight']} | {'Yes' if a['single_give'] else 'No'} |")

    lines += ['', f"## 10. Wind Roses (`WindRoses_j.json`)", '', '```json', json.dumps(tbl.get('wind_roses', []), indent=2, ensure_ascii=False), '```']
    return '\n'.join(lines) + '\n'


def _md_enums(ec: dict) -> str:
    lines = [
        '# WoSB Client Game Enums Catalog (`Common.dll`)',
        '',
        f'Total enums indexed: **{ec["enums_total"]}**',
        '',
    ]
    for cat, items in sorted(ec.get('enums_by_category', {}).items()):
        lines.append(f'## {cat} ({len(items)} enums)')
        lines.append('')
        for e in items:
            vals = ', '.join(f'`{k}={v}`' for k, v in list(e['values'].items())[:24])
            if len(e['values']) > 24:
                vals += f' … (+{len(e["values"]) - 24} more)'
            lines.append(f"- **`{e['name']}`** ({e['count']}): {vals}")
        lines.append('')
    return '\n'.join(lines) + '\n'


def _md_contract(ec: dict) -> str:
    lines = [
        '# WoSB Client-Server Shared State & Message Contract (Static Read-Only)',
        '',
        f'Total shared packet/DTO classes: **{ec["messages_total"]}** | Opcode enums: **{ec["opcode_enums_count"]}** | Dispatch hints: **{ec["dispatch_hints_count"]}**',
        '',
        '> Extracted statically from `Common.dll` and `WorldOfSeaBattles.dll` `IMPSerializable` definitions. Shows every gameplay state structure and field the client exchanges with the server without ever touching live traffic or remote servers.',
        '',
    ]
    for sys_name, msgs in sorted(ec.get('contract_by_subsystem', {}).items()):
        lines.append(f'## {sys_name} ({len(msgs)} types)')
        lines.append('')
        lines.append('| Type | Assembly | Fields | Sample Fields |')
        lines.append('|---|---|---:|---|')
        for m in msgs[:120]:
            fpreview = ', '.join(m['fields'][:6])
            if m['field_count'] > 6:
                fpreview += f' … (+{m["field_count"] - 6})'
            lines.append(f"| `{m['name']}` | `{m['assembly']}` | {m['field_count']} | `{fpreview}` |")
        lines.append('')
    return '\n'.join(lines) + '\n'


# ------------------------------------------------------------------ 6. Public Entry Point

# ---------------------------------------------------------------------------
# 6. Official Multi-Language Localization Glossaries & Client Media Inventory
# ---------------------------------------------------------------------------
_WIKI_LANG_FILES = {
    'zh': 'zh-CN.lang', 'zh-TW': 'zh-TW.lang', 'es': 'es-419.lang', 'ar': 'ar-SA.lang',
    'fr': 'fr-FR.lang', 'pt': 'pt-BR.lang', 'ru': 'ru-RU.lang', 'de': 'de-DE.lang',
    'ja': 'ja-JP.lang', 'tr': 'tr-TR.lang', 'ko': 'ko-KR.lang', 'cs': 'cs-CZ.lang',
    'it': 'it-IT.lang', 'pl': 'pl-PL.lang', 'th': 'th-TH.lang',
}

_ENTITY_KEY_RX = re.compile(
    r'^(?:ship_\d+_name|cannon_\d+_name|ball_\d+_name|res_\d+_name|item_\d+_name|'
    r'skill_[A-Za-z0-9_]+_name|upgrade_[A-Za-z0-9_]+_name|unit_\d+_name|'
    r'port_\d+_name|achiv_[A-Za-z0-9_]+_name|keg_\d+_name|guild_bonus_[A-Za-z0-9_]+|'
    r'guild_title_[A-Za-z0-9_]+|fraction_[A-Za-z0-9_]+|subclass_[A-Za-z0-9_]+|'
    r'map_arena_\d+_name|map_passing_\d+_name|powerup_[A-Za-z0-9_]+_name)$',
    re.I,
)


def extract_multilingual_glossaries(game_root: Path | str, out_dir: Path | str | None = None) -> dict:
    """Extract official client entity glossaries across all shipped CommonData/Localization/*.lang files."""
    base = asset_recreator.resolve_game_data_root(game_root)
    loc_dir = base / 'CommonData' / 'Localization'
    if not loc_dir.is_dir():
        return {'languages': {}, 'glossaries': {}, 'languages_count': 0, 'total_terms': 0}

    en = _parse_lang_file(loc_dir / 'en-US.lang')
    entity_keys: list[tuple[str, str]] = []
    for k, v in en.items():
        if not v or len(v) < 3 or len(v) > 48 or '{' in v or '%' in v or '\n' in v:
            continue
        if _ENTITY_KEY_RX.match(k) or k.endswith('_name') or k.startswith(('ship_', 'cannon_', 'port_', 'res_', 'unit_', 'skill_', 'achiv_', 'fraction_', 'keg_')):
            if any(x in k.lower() for x in ('_desc', '_info', '_text', '_hint')):
                continue
            entity_keys.append((k, v.strip()))

    languages: dict[str, dict] = {}
    glossaries: dict[str, dict[str, str]] = {}
    for code, fname in _WIKI_LANG_FILES.items():
        lp = loc_dir / fname
        if not lp.is_file():
            continue
        tr = _parse_lang_file(lp)
        mapping: dict[str, str] = {}
        for k, en_val in entity_keys:
            tv = (tr.get(k) or '').strip()
            if tv and tv != en_val and '{' not in tv and len(tv) <= 64:
                mapping.setdefault(en_val, tv)
        glossaries[code] = mapping
        languages[code] = {'file': fname, 'total_keys': len(tr), 'entity_terms': len(mapping)}

    result = {
        'languages_count': len(languages),
        'total_terms': sum(len(m) for m in glossaries.values()),
        'languages': languages,
        'glossaries': glossaries,
    }
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / 'Localization-Glossaries.json').write_text(json.dumps(glossaries, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        md = ['# WoSB Official Client Localization Glossaries', '', '| Lang | File | Total Keys | Entity Glossary Terms |', '|---|---|---:|---:|']
        for code, info in sorted(languages.items()):
            md.append(f"| `{code}` | `{info['file']}` | {info['total_keys']:,} | **{info['entity_terms']:,}** |")
        (out / 'Localization-Coverage.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    return result


def inventory_client_media(game_root: Path | str, out_dir: Path | str | None = None) -> dict:
    """Index all local client audio (Data/Sounds), shaders (Data/Shaders), and videos (Data/Video)."""
    base = asset_recreator.resolve_game_data_root(game_root)
    data_dir = base / 'Data'
    sounds, shaders, videos = [], [], []
    if (data_dir / 'Sounds').is_dir():
        for f in sorted((data_dir / 'Sounds').rglob('*')):
            if f.is_file():
                sounds.append({'path': f.relative_to(base).as_posix(), 'ext': f.suffix.lower(), 'bytes': f.stat().st_size})
    if (data_dir / 'Shaders').is_dir():
        for f in sorted((data_dir / 'Shaders').rglob('*')):
            if f.is_file():
                shaders.append({'path': f.relative_to(base).as_posix(), 'ext': f.suffix.lower(), 'bytes': f.stat().st_size})
    if (data_dir / 'Video').is_dir():
        for f in sorted((data_dir / 'Video').rglob('*')):
            if f.is_file():
                videos.append({'path': f.relative_to(base).as_posix(), 'ext': f.suffix.lower(), 'bytes': f.stat().st_size})
    inv = {
        'sounds_count': len(sounds),
        'shaders_count': len(shaders),
        'videos_count': len(videos),
        'sounds_bytes': sum(x['bytes'] for x in sounds),
        'shaders_bytes': sum(x['bytes'] for x in shaders),
        'videos_bytes': sum(x['bytes'] for x in videos),
        'sounds': sounds,
        'shaders': shaders,
        'videos': videos,
    }
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / 'Client-Media-Inventory.json').write_text(json.dumps(inv, indent=2), encoding='utf-8')
        md = [
            '# WoSB Client Media Inventory (Audio, Shaders & Video)',
            '',
            f'- **Audio (`Data/Sounds`):** {len(sounds)} files ({inv["sounds_bytes"] / 1_048_576:.1f} MB)',
            f'- **Shaders (`Data/Shaders`):** {len(shaders)} files ({inv["shaders_bytes"] / 1_048_576:.2f} MB)',
            f'- **Videos (`Data/Video`):** {len(videos)} files ({inv["videos_bytes"] / 1_048_576:.1f} MB)',
            '',
            '## Shaders (`Data/Shaders`)',
            '',
            '| Shader Asset | Size (B) |',
            '|---|---:|',
        ] + [f"| `{s['path']}` | {s['bytes']:,} |" for s in shaders]
        (out / 'Client-Media-Inventory.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    return inv


def export_client_audio(game_root: Path | str, out_dir: Path | str) -> dict:
    """Copy all local Data/Sounds audio files into a clean export folder (read-only on game install)."""
    import shutil
    base = asset_recreator.resolve_game_data_root(game_root)
    src = base / 'Data' / 'Sounds'
    dst = Path(out_dir)
    copied = 0
    if src.is_dir():
        for f in sorted(src.rglob('*')):
            if f.is_file() and f.suffix.lower() in ('.wav', '.ogg', '.mp3'):
                target = dst / f.relative_to(src)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target)
                copied += 1
    return {'exported': copied, 'output_dir': str(dst)}


def run_deep_datamine(
    game_root: Path | str,
    out_dir: Path | str | None = None,
    *,
    data_home: Path | str | None = None,
    progress=None,
) -> tuple[dict, str]:
    """Run the full deep static client datamine and write the Wiki Research Pack."""
    base = asset_recreator.resolve_game_data_root(game_root)
    dh = Path(data_home) if data_home else workbench_home()
    out = Path(out_dir) if out_dir else (dh / 'Research' / 'DeepDatamine')
    out.mkdir(parents=True, exist_ok=True)

    def _emit(frac: float, msg: str):
        if progress:
            try:
                progress(frac, msg)
            except Exception:
                pass

    _emit(0.10, 'Loading _lzcommon.wosb tables and en-US.lang localization…')
    tables, en = _load_lzcommon_tables(base, dh)
    resolver = EntityResolver(tables, en)
    dec_root = _find_decompiled_root(dh)

    _emit(0.28, 'Mining WosbLoot.cs sea drop tables, POI rewards, and Arena upgrade probabilities…')
    loot = mine_loot_tables(dec_root, resolver)

    _emit(0.48, 'Mining Common.dll shared gameplay constants, lookup dictionaries, and switch tables…')
    mech = mine_shared_mechanics(dec_root, base)

    _emit(0.66, 'Cross-referencing under-used _lzcommon.wosb tables (ranks, kegs, PvE waves, cosmetics, bonuses)…')
    underused = mine_lzcommon_tables(resolver)

    _emit(0.84, 'Categorizing all Common.dll enums and static client-server state DTOs…')
    ec = mine_enums_and_contract(base, dh)

    _emit(0.90, 'Extracting multi-language official glossaries and indexing client audio/shaders/videos…')
    loc_rep = extract_multilingual_glossaries(base, out)
    media_rep = inventory_client_media(base, out)

    _emit(0.94, 'Writing Markdown Wiki Dossiers and structured JSON exports…')
    (out / 'Loot-And-Drop-Tables.json').write_text(json.dumps(loot, indent=2, ensure_ascii=False), encoding='utf-8')
    (out / 'Loot-And-Drop-Tables.md').write_text(_md_loot(loot), encoding='utf-8')

    (out / 'Shared-Mechanics-Constants.json').write_text(json.dumps(mech, indent=2, ensure_ascii=False), encoding='utf-8')
    (out / 'Shared-Mechanics-Constants.md').write_text(_md_mechanics(mech), encoding='utf-8')

    (out / 'Underused-Game-Tables.json').write_text(json.dumps(underused, indent=2, ensure_ascii=False), encoding='utf-8')
    (out / 'Underused-Game-Tables.md').write_text(_md_tables(underused), encoding='utf-8')

    (out / 'Game-Enums-Catalog.json').write_text(json.dumps(ec['enums_by_category'], indent=2, ensure_ascii=False), encoding='utf-8')
    (out / 'Game-Enums-Catalog.md').write_text(_md_enums(ec), encoding='utf-8')

    (out / 'Client-Server-State-Contract.json').write_text(json.dumps(ec['contract_by_subsystem'], indent=2, ensure_ascii=False), encoding='utf-8')
    (out / 'Client-Server-State-Contract.md').write_text(_md_contract(ec), encoding='utf-8')

    summary = {
        'format': 'wosb-deep-datamine-v1',
        'generated_utc': _utc(),
        'game_root': str(base),
        'decompiled_root': str(dec_root) if dec_root else '',
        'output_dir': str(out),
        'counts': {
            'lzcommon_tables': len(tables),
            'english_keys': len(en),
            'sea_loot_generators': loot['sea_generators_count'],
            'interest_points': loot['interest_points_count'],
            'arena_upgrades': loot['arena_upgrades_count'],
            'csharp_files_scanned': mech['files_scanned'],
            'shared_constants': mech['constants_count'],
            'lookup_dictionaries': mech['dictionaries_count'],
            'switch_tables': mech['switch_tables_count'],
            'ranks': len(underused['ranks']),
            'achievements': len(underused['achievements']),
            'port_level_bonuses': len(underused['port_level_bonuses']),
            'guild_bonuses': len(underused['guild_bonuses']),
            'guild_titles': len(underused['guild_titles']),
            'powder_kegs': len(underused['powder_kegs']),
            'arena_maps': len(underused['arena_maps']),
            'pve_missions': len(underused['pve_missions']),
            'ship_designs_total': underused['ship_designs_total'],
            'ship_designs_with_bonuses': len(underused['ship_designs_with_bonuses']),
            'env_decor': len(underused['env_decor']),
            'enums_total': ec['enums_total'],
            'state_contract_messages': ec['messages_total'],
            'localization_languages': loc_rep['languages_count'],
            'localization_terms': loc_rep['total_terms'],
            'media_sounds': media_rep['sounds_count'],
            'media_shaders': media_rep['shaders_count'],
            'media_videos': media_rep['videos_count'],
        },
        'files': {
            'master_dossier': str(out / 'Wiki-Master-Dossier.md'),
            'loot_md': str(out / 'Loot-And-Drop-Tables.md'),
            'mechanics_md': str(out / 'Shared-Mechanics-Constants.md'),
            'tables_md': str(out / 'Underused-Game-Tables.md'),
            'enums_md': str(out / 'Game-Enums-Catalog.md'),
            'contract_md': str(out / 'Client-Server-State-Contract.md'),
            'localization_md': str(out / 'Localization-Coverage.md'),
            'media_md': str(out / 'Client-Media-Inventory.md'),
        },
    }

    master_md = [
        '# WoSB Deep Static Client Datamine — Wiki Master Dossier',
        '',
        f'Generated: `{summary["generated_utc"]}`  ',
        f'Client: `{summary["game_root"]}`  ',
        f'Decompiled C# Source: `{summary["decompiled_root"] or "(not decompiled yet — run ILSpy for full C# constant/loot mining)"}`',
        '',
        '| Mined Dataset | Count | Markdown Dossier | JSON Export |',
        '|---|---:|---|---|',
        f"| Sea Loot Generators (`WosbLoot.cs`) | **{summary['counts']['sea_loot_generators']}** | `Loot-And-Drop-Tables.md` | `Loot-And-Drop-Tables.json` |",
        f"| Shared Mechanics Constants | **{summary['counts']['shared_constants']}** | `Shared-Mechanics-Constants.md` | `Shared-Mechanics-Constants.json` |",
        f"| Lookup Dictionaries & Switch Tables | **{summary['counts']['lookup_dictionaries'] + summary['counts']['switch_tables']}** | `Shared-Mechanics-Constants.md` | `Shared-Mechanics-Constants.json` |",
        f"| Under-Used `_lzcommon` Tables (Ranks/Kegs/PvE/Designs/Bonuses) | **{summary['counts']['ship_designs_total'] + summary['counts']['achievements'] + summary['counts']['guild_bonuses'] + summary['counts']['port_level_bonuses']}** | `Underused-Game-Tables.md` | `Underused-Game-Tables.json` |",
        f"| `Common.dll` Game Enums | **{summary['counts']['enums_total']}** | `Game-Enums-Catalog.md` | `Game-Enums-Catalog.json` |",
        f"| Client-Server Shared DTO / Packet Schemas | **{summary['counts']['state_contract_messages']}** | `Client-Server-State-Contract.md` | `Client-Server-State-Contract.json` |",
        f"| Official Localization Glossaries | **{summary['counts']['localization_languages']} langs ({summary['counts']['localization_terms']:,} terms)** | `Localization-Coverage.md` | `Localization-Glossaries.json` |",
        f"| Client Media (Audio / Shaders / Video) | **{summary['counts']['media_sounds']} / {summary['counts']['media_shaders']} / {summary['counts']['media_videos']}** | `Client-Media-Inventory.md` | `Client-Media-Inventory.json` |",
        '',
        '> Strictly read-only static analysis of your local WoSB client installation.',
    ]
    (out / 'Wiki-Master-Dossier.md').write_text('\n'.join(master_md) + '\n', encoding='utf-8')
    sum_path = out / 'Deep-Datamine-Summary.json'
    sum_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')

    _emit(1.0, f'Deep datamine complete! Saved to {out}')
    return summary, str(sum_path)


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='Deep read-only static client datamine for WoSB Wiki')
    ap.add_argument('--game', required=True, help='Installed WoSB game folder')
    ap.add_argument('--output', help='Output folder (defaults to <WorkbenchHome>/Research/DeepDatamine)')
    args = ap.parse_args()
    rep, spath = run_deep_datamine(args.game, args.output, progress=lambda f, m: print(f'[{int(f*100):3d}%] {m}', flush=True))
    print(json.dumps(rep['counts'], indent=2))
    print('Summary:', spath)
