"""Pure-Python read-only Direct3D 9 FX (XNA 0xBCF00BCF / DX9 0xFEFF0901) & SM 1.x-3.0 decoder.

Decodes compiled XNA/FNA Effect (.xnb) shaders without loading or executing any game DLLs:
- Effect parameters (name, semantic, class, type, rows/cols, elements, annotations, default values)
- Techniques, passes, render states, sampler states
- Embedded DX9 vertex & pixel shaders (vs_1_1..vs_3_0, ps_1_1..ps_3_0)
- CTAB constant tables (uniform names, register indices, types)
- Full SM 2.0 / 3.0 instruction disassembly with CTAB register annotations
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import struct
from pathlib import Path
from xnb_images import effect_blob

D3DXPT = {
    0: "void", 1: "bool", 2: "int", 3: "float", 4: "string",
    5: "texture", 6: "texture1D", 7: "texture2D", 8: "texture3D", 9: "textureCUBE",
    10: "sampler", 11: "sampler1D", 12: "sampler2D", 13: "sampler3D", 14: "samplerCUBE",
    15: "pixelshader", 16: "vertexshader", 17: "pixelfragment", 18: "vertexfragment",
    19: "unsupported",
}
D3DXPC = {
    0: "scalar", 1: "vector", 2: "matrix_rows", 3: "matrix_columns", 4: "object", 5: "struct",
}

FX_STATES = {
    0: "ZEnable", 1: "FillMode", 2: "ShadeMode", 3: "ZWriteEnable", 4: "AlphaTestEnable",
    5: "LastPixel", 6: "SrcBlend", 7: "DestBlend", 8: "CullMode", 9: "ZFunc",
    10: "AlphaRef", 11: "AlphaFunc", 12: "DitherEnable", 13: "AlphaBlendEnable",
    14: "FogEnable", 15: "SpecularEnable", 16: "FogColor", 17: "FogTableMode",
    18: "FogStart", 19: "FogEnd", 20: "FogDensity", 21: "RangeFogEnable",
    22: "StencilEnable", 23: "StencilFail", 24: "StencilZFail", 25: "StencilPass",
    26: "StencilFunc", 27: "StencilRef", 28: "StencilMask", 29: "StencilWriteMask",
    30: "TextureFactor", 31: "Wrap0", 32: "Wrap1", 33: "Wrap2", 34: "Wrap3",
    35: "Wrap4", 36: "Wrap5", 37: "Wrap6", 38: "Wrap7", 39: "Wrap8", 40: "Wrap9",
    41: "Wrap10", 42: "Wrap11", 43: "Wrap12", 44: "Wrap13", 45: "Wrap14", 46: "Wrap15",
    47: "Clipping", 48: "Lighting", 49: "Ambient", 50: "FogVertexMode", 51: "ColorVertex",
    52: "LocalViewer", 53: "NormalizeNormals", 54: "DiffuseMaterialSource",
    55: "SpecularMaterialSource", 56: "AmbientMaterialSource", 57: "EmissiveMaterialSource",
    58: "VertexBlend", 59: "ClipPlaneEnable", 60: "PointSize", 61: "PointSize_Min",
    62: "PointSpriteEnable", 63: "PointScaleEnable", 64: "PointScale_A", 65: "PointScale_B",
    66: "PointScale_C", 67: "MultiSampleAntialias", 68: "MultiSampleMask", 69: "PatchEdgeStyle",
    70: "DebugMonitorToken", 71: "PointSize_Max", 72: "IndexedVertexBlendEnable",
    73: "ColorWriteEnable", 74: "TweenFactor", 75: "BlendOp", 76: "PositionDegree",
    77: "NormalDegree", 78: "ScissorTestEnable", 79: "SlopeScaleDepthBias",
    80: "AntialiasedLineEnable", 81: "MinTessellationLevel", 82: "MaxTessellationLevel",
    83: "AdaptiveTess_X", 84: "AdaptiveTess_Y", 85: "AdaptiveTess_Z", 86: "AdaptiveTess_W",
    87: "EnableAdaptiveTessellation", 88: "TwoSidedStencilMode", 89: "CCW_StencilFail",
    90: "CCW_StencilZFail", 91: "CCW_StencilPass", 92: "CCW_StencilFunc",
    93: "ColorWriteEnable1", 94: "ColorWriteEnable2", 95: "ColorWriteEnable3",
    96: "BlendFactor", 97: "SRGBWriteEnable", 98: "DepthBias", 99: "SeparateAlphaBlendEnable",
    100: "SrcBlendAlpha", 101: "DestBlendAlpha", 102: "BlendOpAlpha",
    134: "Texture", 135: "AddressU", 136: "AddressV", 137: "AddressW", 138: "BorderColor",
    139: "MagFilter", 140: "MinFilter", 141: "MipFilter", 142: "MipMapLodBias",
    143: "MaxMipLevel", 144: "MaxAnisotropy", 145: "SRGBTexture",
    146: "VertexShader", 147: "PixelShader",
}

D3D_OPCODES = {
    0: "nop", 1: "mov", 2: "add", 3: "sub", 4: "mad", 5: "mul", 6: "rcp", 7: "rsq",
    8: "dp3", 9: "dp4", 10: "min", 11: "max", 12: "slt", 13: "sge", 14: "exp", 15: "log",
    16: "lit", 17: "dst", 18: "lrp", 19: "frc", 20: "m4x4", 21: "m4x3", 22: "m3x4",
    23: "m3x3", 24: "m3x2", 25: "call", 26: "callnz", 27: "loop", 28: "ret", 29: "endloop",
    30: "label", 31: "dcl", 32: "pow", 33: "crs", 34: "sgn", 35: "abs", 36: "nrm",
    37: "sincos", 38: "rep", 39: "endrep", 40: "if", 41: "ifc", 42: "else", 43: "endif",
    44: "break", 45: "breakc", 46: "mova", 47: "defb", 48: "defi",
    64: "texcoord", 65: "texkill", 66: "texld", 67: "texbem", 68: "texbeml", 69: "texreg2ar",
    70: "texreg2gb", 71: "texm3x2pad", 72: "texm3x2tex", 73: "texm3x3pad", 74: "texm3x3tex",
    76: "texm3x3spec", 77: "texm3x3vspec", 78: "expp", 79: "logp", 80: "cnd", 81: "def",
    82: "texreg2rgb", 83: "texdp3tex", 84: "texm3x2depth", 85: "texdp3", 86: "texm3x3",
    87: "texdepth", 88: "cmp", 89: "bem", 90: "dp2add", 91: "dsx", 92: "dsy",
    93: "texldd", 94: "setp", 95: "texldl", 96: "breakp",
}

D3D_REGTYPE = {
    0: "r", 1: "v", 2: "c", 3: "a", 4: "rastout", 5: "oAttr", 6: "o",
    7: "i", 8: "oC", 9: "oDepth", 10: "s", 11: "c2", 12: "c3", 13: "c4",
    14: "b", 15: "aL", 16: "tempfloat16", 17: "misc", 18: "label", 19: "p",
}
D3D_USAGE = {
    0: "position", 1: "blendweight", 2: "blendindices", 3: "normal", 4: "psize",
    5: "texcoord", 6: "tangent", 7: "binormal", 8: "tessfactor", 9: "positiont",
    10: "color", 11: "fog", 12: "depth", 13: "sample",
}
D3D_CMP = {1: "gt", 2: "eq", 3: "ge", 4: "lt", 5: "ne", 6: "le"}
D3D_SRCMOD = {
    0: "", 1: "-", 2: "_bias", 3: "-_bias", 4: "_bx2", 5: "-_bx2",
    6: "_dz", 7: "_dw", 8: "_abs", 9: "-_abs", 10: "!",
}


def _cstr(data: bytes, off: int) -> str:
    if off < 0 or off >= len(data):
        return ""
    end = data.find(b"\x00", off)
    if end < 0:
        end = len(data)
    return data[off:end].decode("ascii", "replace")


def parse_ctab(blob: bytes) -> dict:
    """Parse DX9 CTAB (D3DXSHADER_CONSTANTTABLE) chunk."""
    if len(blob) < 28:
        return {}
    size, creator_off, version, num_consts, const_off, flags, target_off = struct.unpack_from("<7I", blob, 0)
    consts = []
    for i in range(num_consts):
        off = const_off + i * 20
        if off + 20 > len(blob):
            break
        name_off, reg_set, reg_idx, reg_cnt, _reserved, type_off, def_off = struct.unpack_from("<IHHHHII", blob, off)
        t_class, t_type, rows, cols, elems, members, mem_off = struct.unpack_from("<HHHHHHI", blob, type_off)
        reg_prefix = {0: "b", 1: "i", 2: "c", 3: "s"}.get(reg_set, f"r{reg_set}_")
        entry = {
            "name": _cstr(blob, name_off),
            "register": f"{reg_prefix}{reg_idx}",
            "register_index": reg_idx,
            "register_count": reg_cnt,
            "class": D3DXPC.get(t_class, str(t_class)),
            "type": D3DXPT.get(t_type, str(t_type)),
            "rows": rows,
            "cols": cols,
            "elements": elems,
        }
        if members and mem_off:
            m_list = []
            for m in range(members):
                moff = mem_off + m * 8
                mn_off, mt_off = struct.unpack_from("<II", blob, moff)
                mc, mt, mr, mcol, me, _, _ = struct.unpack_from("<HHHHHHI", blob, mt_off)
                m_list.append({
                    "name": _cstr(blob, mn_off),
                    "type": D3DXPT.get(mt, str(mt)),
                    "rows": mr,
                    "cols": mcol,
                    "elements": me,
                })
            entry["members"] = m_list
        consts.append(entry)
    return {
        "target": _cstr(blob, target_off),
        "creator": _cstr(blob, creator_off),
        "constants": consts,
    }


def disassemble_sm(bytecode: bytes) -> dict:
    """Disassemble DX9 SM 1.x/2.0/3.0 shader bytecode and extract CTAB + instructions."""
    if len(bytecode) < 8:
        return {"error": "too short"}
    ver = struct.unpack_from("<I", bytecode, 0)[0]
    major = (ver >> 8) & 0xFF
    minor = ver & 0xFF
    stage = "ps" if (ver >> 16) == 0xFFFF else ("vs" if (ver >> 16) == 0xFFFE else f"0x{ver>>16:04x}")
    profile = f"{stage}_{major}_{minor}"
    is_vs = stage == "vs"

    pos = 4
    ctab = None
    instructions = []
    dcls = []
    defs = []
    samplers = []

    def reg_name(token):
        rnum = token & 0x7FF
        rtype = ((token >> 28) & 0x7) | (((token >> 11) & 0x3) << 3)
        if rtype == 3 and not is_vs:
            return f"t{rnum}"
        if rtype == 4:
            return {0: "oPos", 1: "oFog", 2: "oPts"}.get(rnum, f"oRast{rnum}")
        if rtype == 5:
            return f"oD{rnum}"
        if rtype == 6:
            return f"o{rnum}" if major >= 3 else f"oT{rnum}"
        if rtype == 17:
            return {0: "vPos", 1: "vFace"}.get(rnum, f"misc{rnum}")
        return f"{D3D_REGTYPE.get(rtype, f'reg{rtype}_')}{rnum}"

    def fmt_dst(token):
        name = reg_name(token)
        wmask = (token >> 16) & 0xF
        if wmask != 0xF:
            mask = "".join(c for i, c in enumerate("xyzw") if wmask & (1 << i))
            name += "." + mask
        rmod = (token >> 20) & 0xF
        mod = ""
        if rmod & 1:
            mod += "_sat"
        if rmod & 2:
            mod += "_pp"
        if rmod & 4:
            mod += "_centroid"
        return name, mod

    def fmt_src(token):
        name = reg_name(token)
        swiz = (token >> 16) & 0xFF
        if swiz != 0xE4:
            s = "".join("xyzw"[(swiz >> (2 * i)) & 3] for i in range(4))
            while len(s) > 1 and s[-1] == s[-2]:
                s = s[:-1]
            name += "." + s
        smod = (token >> 24) & 0xF
        if smod == 1:
            name = "-" + name
        elif smod == 8:
            name = f"abs({name})"
        elif smod == 9:
            name = f"-abs({name})"
        elif smod == 10:
            name = "!" + name
        elif smod != 0:
            name += D3D_SRCMOD.get(smod, f"_mod{smod}")
        return name

    while pos + 4 <= len(bytecode):
        tok = struct.unpack_from("<I", bytecode, pos)[0]
        pos += 4
        op = tok & 0xFFFF
        if op == 0xFFFF:
            break
        if op == 0xFFFE:
            clen = (tok >> 16) & 0x7FFF
            cdata = bytecode[pos:pos + clen * 4]
            pos += clen * 4
            if cdata[:4] == b"CTAB":
                ctab = parse_ctab(cdata[4:])
            continue
        inst_len = ((tok >> 24) & 0xF) if major >= 2 else 0
        if pos + inst_len * 4 > len(bytecode):
            break
        operands = [struct.unpack_from("<I", bytecode, pos + 4 * k)[0] for k in range(inst_len)]
        pos += inst_len * 4

        opname = D3D_OPCODES.get(op, f"op_{op}")
        if op in (41, 45, 94):
            opname += "_" + D3D_CMP.get((tok >> 16) & 0x7, str((tok >> 16) & 0x7))
        if op == 66 and ((tok >> 16) & 0xFF) == 1:
            opname = "texldp"
        elif op == 66 and ((tok >> 16) & 0xFF) == 2:
            opname = "texldb"

        if op == 31 and len(operands) >= 2:
            u_tok, d_tok = operands[0], operands[1]
            rname, _ = fmt_dst(d_tok)
            rtype = ((d_tok >> 28) & 0x7) | (((d_tok >> 11) & 0x3) << 3)
            if rtype == 10:
                tt = {2: "2d", 3: "cube", 4: "volume"}.get((u_tok >> 27) & 0xF, str((u_tok >> 27) & 0xF))
                line = f"dcl_{tt} {rname}"
                samplers.append(line)
            else:
                usage = D3D_USAGE.get(u_tok & 0x1F, f"u{u_tok & 0x1F}")
                uidx = (u_tok >> 16) & 0xF
                line = f"dcl_{usage}{uidx if uidx else ''} {rname}"
            dcls.append(line)
            instructions.append(line)
        elif op == 81 and len(operands) >= 5:
            rname = reg_name(operands[0])
            vals = struct.unpack("<4f", struct.pack("<4I", *operands[1:5]))
            defs.append((rname, list(vals)))
            instructions.append(f"def {rname}, " + ", ".join(f"{v:.6g}" for v in vals))
        elif op == 48 and len(operands) >= 5:
            rname = reg_name(operands[0])
            vals = struct.unpack("<4i", struct.pack("<4I", *operands[1:5]))
            instructions.append(f"defi {rname}, " + ", ".join(str(v) for v in vals))
        elif op == 47 and len(operands) >= 2:
            rname = reg_name(operands[0])
            instructions.append(f"defb {rname}, {bool(operands[1])}")
        else:
            parts = []
            idx_op = 0
            no_dst = op in (25, 26, 27, 28, 29, 30, 38, 39, 40, 41, 42, 43, 44, 45, 65, 96)
            mod = ""
            if operands and not no_dst:
                d_str, mod = fmt_dst(operands[0])
                idx_op = 1
                if operands[0] & (1 << 13) and idx_op < len(operands):
                    d_str += f"[{fmt_src(operands[idx_op])}]"
                    idx_op += 1
                parts.append(d_str)
            while idx_op < len(operands):
                s_tok = operands[idx_op]
                idx_op += 1
                s_str = fmt_src(s_tok)
                if s_tok & (1 << 13) and idx_op < len(operands):
                    s_str += f"[{fmt_src(operands[idx_op])}]"
                    idx_op += 1
                parts.append(s_str)
            instructions.append(f"{opname}{mod}" + (" " + ", ".join(parts) if parts else ""))

    return {
        "profile": profile,
        "ctab": ctab,
        "dcls": dcls,
        "defs": defs,
        "samplers": samplers,
        "instruction_count": len(instructions),
        "instructions": instructions,
    }


def parse_fx9(blob: bytes) -> dict:
    """Parse XNA/DX9 Effect binary (0xBCF00BCF wrapper + 0xFEFF0901 FX9 stream)."""
    if len(blob) < 16:
        raise ValueError("Effect blob too small")
    magic = struct.unpack_from("<I", blob, 0)[0]
    fx_off = 0
    if magic == 0xBCF00BCF:
        fx_off = struct.unpack_from("<I", blob, 4)[0]
        if fx_off + 12 > len(blob):
            raise ValueError(f"FX offset 0x{fx_off:x} out of bounds")
        magic2 = struct.unpack_from("<I", blob, fx_off)[0]
        if magic2 != 0xFEFF0901:
            raise ValueError(f"Expected 0xFEFF0901 at 0x{fx_off:x}, got 0x{magic2:08x}")
    elif magic != 0xFEFF0901:
        raise ValueError(f"Unsupported effect magic 0x{magic:08x}")

    fx = blob[fx_off:]
    base = 8
    hdr_rel = struct.unpack_from("<I", fx, 4)[0]
    pos = base + hdr_rel

    def u32(at=None):
        nonlocal pos
        if at is None:
            v = struct.unpack_from("<I", fx, pos)[0]
            pos += 4
            return v
        return struct.unpack_from("<I", fx, at)[0]

    def read_str_at(rel_off):
        if rel_off == 0:
            return ""
        at = base + rel_off
        slen = u32(at)
        if slen == 0:
            return ""
        return fx[at + 4:at + 4 + slen].rstrip(b"\x00").decode("ascii", "replace")

    def read_type_inline(at):
        ptype, pclass, name_off, sem_off = struct.unpack_from("<4I", fx, at)
        at += 16
        info = {
            "name": read_str_at(name_off),
            "semantic": read_str_at(sem_off),
            "type": D3DXPT.get(ptype, f"type_{ptype}"),
            "class": D3DXPC.get(pclass, f"class_{pclass}"),
            "elements": u32(at),
        }
        at += 4
        if pclass in (0, 1, 2, 3):
            info["cols"] = u32(at)
            info["rows"] = u32(at + 4)
            at += 8
        elif pclass == 5:
            n_mem = u32(at)
            at += 4
            mems = []
            for _ in range(n_mem):
                mi, at = read_type_inline(at)
                mems.append(mi)
            info["members"] = mems
        return info, at

    def read_type_at(rel_off):
        info, _ = read_type_inline(base + rel_off)
        return info

    def read_val_at(tinfo, val_off):
        if val_off == 0:
            return None
        at = base + val_off
        t = tinfo["type"]
        c = tinfo["class"]
        elems = max(1, tinfo.get("elements", 0))
        if c in ("scalar", "vector", "matrix_rows", "matrix_columns"):
            cnt = elems * tinfo.get("rows", 1) * tinfo.get("cols", 1)
            if cnt > 64:
                return f"<{cnt} {t}s>"
            if t == "float":
                vals = list(struct.unpack_from(f"<{cnt}f", fx, at))
                return vals[0] if cnt == 1 else vals
            if t in ("int", "bool"):
                vals = list(struct.unpack_from(f"<{cnt}i", fx, at))
                if t == "bool":
                    vals = [bool(x) for x in vals]
                return vals[0] if cnt == 1 else vals
        if t in ("sampler", "sampler1D", "sampler2D", "sampler3D", "samplerCUBE",
                 "texture", "texture1D", "texture2D", "texture3D", "textureCUBE",
                 "vertexshader", "pixelshader", "string"):
            return {"object_id": u32(at)}
        return None

    num_params = u32()
    num_techs = u32()
    _unknown = u32()
    num_objects = u32()

    params = []
    for _ in range(num_params):
        t_off, v_off, flags, n_annot = u32(), u32(), u32(), u32()
        tinfo = read_type_at(t_off)
        annots = []
        for _ in range(n_annot):
            at_off, av_off = u32(), u32()
            ai = read_type_at(at_off)
            annots.append({"name": ai["name"], "type": ai["type"], "value": read_val_at(ai, av_off)})
        params.append({
            **tinfo,
            "flags": flags,
            "default": read_val_at(tinfo, v_off),
            "annotations": annots,
        })

    techniques = []
    for _ in range(num_techs):
        name_off, n_annot, n_passes = u32(), u32(), u32()
        annots = []
        for _ in range(n_annot):
            at_off, av_off = u32(), u32()
            ai = read_type_at(at_off)
            annots.append({"name": ai["name"], "type": ai["type"], "value": read_val_at(ai, av_off)})
        passes = []
        for _ in range(n_passes):
            pname_off, pn_annot, n_states = u32(), u32(), u32()
            p_annots = []
            for _ in range(pn_annot):
                at_off, av_off = u32(), u32()
                ai = read_type_at(at_off)
                p_annots.append({"name": ai["name"], "type": ai["type"], "value": read_val_at(ai, av_off)})
            states = []
            for _ in range(n_states):
                stype, sidx, st_off, sv_off = u32(), u32(), u32(), u32()
                si = read_type_at(st_off)
                states.append({
                    "state": FX_STATES.get(stype, f"State_{stype}"),
                    "state_id": stype,
                    "index": sidx,
                    "type": si["type"],
                    "value": read_val_at(si, sv_off),
                })
            passes.append({"name": read_str_at(pname_off), "annotations": p_annots, "states": states})
        techniques.append({"name": read_str_at(name_off), "annotations": annots, "passes": passes})

    num_small_objs = u32()
    num_large_objs = u32()
    objects = {}
    for _ in range(num_small_objs):
        oid = u32()
        olen = u32()
        odata = fx[pos:pos + olen]
        pos += (olen + 3) & ~3
        if olen >= 8 and (struct.unpack_from("<I", odata, 0)[0] >> 16) in (0xFFFE, 0xFFFF):
            objects[oid] = {"kind": "shader", **disassemble_sm(odata)}
        elif olen >= 4 and odata[-1:] == b"\x00" and all(32 <= b < 127 for b in odata[:-1]):
            objects[oid] = {"kind": "string", "value": odata[:-1].decode("ascii")}
        else:
            objects[oid] = {"kind": "raw", "bytes": olen}

    large_shaders = []
    for _ in range(num_large_objs):
        tech_idx = u32()
        pass_idx = u32()
        elem_idx = u32()
        state_idx = u32()
        usage = u32()
        olen = u32()
        odata = fx[pos:pos + olen]
        pos += (olen + 3) & ~3
        entry = {
            "tech_idx": tech_idx if tech_idx != 0xFFFFFFFF else None,
            "pass_idx": pass_idx if pass_idx != 0xFFFFFFFF else None,
            "elem_idx": elem_idx if elem_idx != 0xFFFFFFFF else None,
            "state_idx": state_idx if state_idx != 0xFFFFFFFF else None,
            "usage": usage,
            "bytes": olen,
        }
        if olen >= 8 and (struct.unpack_from("<I", odata, 0)[0] >> 16) in (0xFFFE, 0xFFFF):
            entry["shader"] = disassemble_sm(odata)
        if entry["tech_idx"] is not None and 0 <= entry["tech_idx"] < len(techniques):
            entry["technique"] = techniques[entry["tech_idx"]]["name"]
            if entry["pass_idx"] is not None and 0 <= entry["pass_idx"] < len(techniques[entry["tech_idx"]]["passes"]):
                entry["pass"] = techniques[entry["tech_idx"]]["passes"][entry["pass_idx"]]["name"]
        large_shaders.append(entry)

    decoded_programs = sum(1 for o in objects.values() if o.get("kind") == "shader") + sum(
        1 for o in large_shaders if "shader" in o
    )
    return {
        "format": "dx9-fx-bc-1",
        "fx_offset": fx_off,
        "parameter_count": len(params),
        "technique_count": len(techniques),
        "decoded_program_count": decoded_programs,
        "parameters": params,
        "techniques": techniques,
        "objects": objects,
        "programs": large_shaders,
    }


def format_annotated_asm(parsed: dict) -> str:
    """Render human-readable annotated SM 2.0/3.0 disassembly for every program in a decoded FX9 shader."""
    lines = [
        f"// WoSB DX9 FX9 Decoded Shader ({parsed['parameter_count']} params, "
        f"{parsed['technique_count']} techniques, {parsed['decoded_program_count']} programs)",
        "// Parameters:",
    ]
    for p in parsed.get("parameters", []):
        sz = f"{p.get('rows', '')}x{p.get('cols', '')}" if "rows" in p else ""
        el = f"[{p['elements']}]" if p.get("elements") else ""
        lines.append(f"//   {p['type']}{sz}{el:6s} {p['name']}" + (f" : {p['semantic']}" if p.get("semantic") else ""))
    for prog in parsed.get("programs", []):
        sh = prog.get("shader")
        if not sh:
            continue
        ctab = sh.get("ctab") or {}
        reg_map = {}
        for c in ctab.get("constants", []):
            prefix = c["register"][0]
            idx = c["register_index"]
            cnt = c["register_count"]
            for k in range(cnt):
                reg_map[f"{prefix}{idx + k}"] = c["name"] if cnt == 1 else f"{c['name']}[{k}]"
        lines.append("")
        lines.append(f"// === {prog.get('technique', '?')} :: {prog.get('pass', '?')} ({sh['profile']}, {sh['instruction_count']} ops) ===")
        for c in ctab.get("constants", []):
            lines.append(f"//   {c['register']:5s} (cnt={c['register_count']:2d}) {c['type']} {c['rows']}x{c['cols']} {c['name']}")
        for ins in sh.get("instructions", []):
            refs = re.findall(r"\b([csbi]\d+)\b", ins)
            notes = [f"{r}={reg_map[r]}" for r in dict.fromkeys(refs) if r in reg_map]
            lines.append(f"  {ins:48s} // {', '.join(notes)}" if notes else f"  {ins}")
    return "\n".join(lines) + "\n"


def decode_effect_xnb(raw_xnb: bytes) -> tuple[bytes, dict, str]:
    """Unpack an EffectReader XNB and return (compiled_fxb, parsed_dict, annotated_asm)."""
    blob, info = effect_blob(raw_xnb)
    parsed = parse_fx9(blob)
    parsed["compiled_effect_bytes"] = len(blob)
    parsed["compiled_effect_sha256"] = hashlib.sha256(blob).hexdigest()
    parsed["compiled_effect_magic_hex"] = info["compiled_effect_magic_hex"]
    parsed["shader_bytecode_decoded"] = True
    return blob, parsed, format_annotated_asm(parsed)


def main():
    p = argparse.ArgumentParser(description="Read-only WoSB Direct3D 9 FX (.xnb) shader decoder")
    p.add_argument("source", help=".xnb effect file or directory of shaders")
    p.add_argument("--output-dir", required=True, help="Directory for decoded JSON + ASM output")
    args = p.parse_args()
    src = Path(args.source)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(src.rglob("*.xnb")) if src.is_dir() else [src]
    ok = 0
    for f in files:
        try:
            blob, parsed, asm = decode_effect_xnb(f.read_bytes())
        except Exception:
            continue
        stem = f.relative_to(src).with_suffix("").as_posix().replace("/", "__") if src.is_dir() else f.stem
        (out / (stem + ".shader.json")).write_text(json.dumps(parsed, indent=2), encoding="utf-8")
        (out / (stem + ".asm")).write_text(asm, encoding="utf-8")
        ok += 1
        print(f"Decoded {f.name}: {parsed['technique_count']} techs, {parsed['decoded_program_count']} programs")
    print(f"Total shaders decoded: {ok}")


if __name__ == "__main__":
    main()
