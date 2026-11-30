#!/usr/bin/env python3
"""
il2cpp_tool.py — IL2CPP v39 (Unity, PairIP-protected) static resolver & disassembler.

Solves the "token -> function address" problem for a PairIP-obfuscated libil2cpp.so
whose method pointers are stored as RELATIVE relocations (not plain .data pointers).

Pipeline:
  1. Parse ELF PT_LOAD for vaddr<->offset mapping.
  2. Parse PT_DYNAMIC -> .rela.dyn; build {r_offset: r_addend} for R_AARCH64_RELATIVE(0x403).
  3. Enumerate Il2CppCodeGenModule structs: find each ".dll" module-name string, the reloc
     whose addend == that string's vaddr gives the struct base (moduleName field). Then
     methodPointerCount = plain u64 @ base+8, methodPointers array vaddr = reloc[base+0x10].
  4. From global-metadata.dat method-def table (stride 0x20, token @ +0x14), split into
     per-module blocks at token-RID resets. Match block -> module by (block size == count).
  5. method address = reloc[ methodPointers_vaddr + (rid-1)*8 ].

Verified: LoadAndDecryptToBytes(tok 0x6000172, Runaway.UFoundation.dll) -> 0x53afb04.

Usage:
  python3 il2cpp_tool.py resolve <MethodName> [...]       # name -> module/addr
  python3 il2cpp_tool.py disasm <0xADDR> [n]              # annotated ARM64 disassembly
  python3 il2cpp_tool.py callers <0xADDR>                 # direct BL callers (per method)
  python3 il2cpp_tool.py modules                          # list codeGenModules + counts

Paths default to ../../apk/base.apk and ../../ghidra_work/libil2cpp.so relative to repo root;
override with HD env var (repo root) if needed.
"""
import struct, zipfile, sys, os, bisect

HD = os.environ.get("HD") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
BIN_PATH = os.path.join(HD, "ghidra_work", "libil2cpp.so")
APK_PATH = os.path.join(HD, "apk", "base.apk")
MD_ENTRY = "assets/bin/Data/Managed/Metadata/global-metadata.dat"

# metadata layout constants for THIS build (v39). Re-derive from the header if the apk changes.
STR  = 0xde72c     # identifier string heap (file offset within metadata)
MDEF = 0x3964c0    # method-def table
STRIDE = 0x20
NMETH = 122141
CODE_LO, CODE_HI = 0x282bdc0, 0x61d3100   # executable vaddr range (2nd PT_LOAD)

BIN = open(BIN_PATH, "rb").read()
MD  = zipfile.ZipFile(APK_PATH).read(MD_ENTRY)

# ---- ELF map ----
_e_phoff = struct.unpack_from("<Q", BIN, 0x20)[0]
_e_phentsize = struct.unpack_from("<H", BIN, 0x36)[0]
_e_phnum = struct.unpack_from("<H", BIN, 0x38)[0]
_segs = []
_dyn_off = None
for _i in range(_e_phnum):
    _o = _e_phoff + _i * _e_phentsize
    _t = struct.unpack_from("<I", BIN, _o)[0]
    if _t == 1:  # PT_LOAD
        _segs.append((struct.unpack_from("<Q", BIN, _o + 0x10)[0],   # vaddr
                      struct.unpack_from("<Q", BIN, _o + 0x08)[0],   # offset
                      struct.unpack_from("<Q", BIN, _o + 0x20)[0]))  # filesz
    elif _t == 2:  # PT_DYNAMIC
        _dyn_off = struct.unpack_from("<Q", BIN, _o + 0x08)[0]

def v2o(va):
    for vaddr, offset, filesz in _segs:
        if vaddr <= va < vaddr + filesz:
            return offset + (va - vaddr)
    return None
def o2v(o):
    for vaddr, offset, filesz in _segs:
        if offset <= o < offset + filesz:
            return vaddr + (o - offset)
    return None

# ---- relocation map ----
def _build_relmap():
    p = _dyn_off; rela = relasz = 0
    while True:
        tag, val = struct.unpack_from("<qQ", BIN, p); p += 16
        if tag == 0: break
        if tag == 7: rela = val
        elif tag == 8: relasz = val
    ro = v2o(rela); m = {}
    for k in range(relasz // 24):
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", BIN, ro + k * 24)
        if r_info == 0x403:  # R_AARCH64_RELATIVE
            m[r_offset] = r_addend
    return m
RELMAP = _build_relmap()

# ---- metadata method table + module blocks ----
def mname(idx):
    e = MD.index(b"\x00", STR + idx)
    return MD[STR + idx:e].decode("ascii", "replace")
_METHS = []
for _i in range(NMETH):
    _o = MDEF + _i * STRIDE
    _METHS.append((struct.unpack_from("<i", MD, _o)[0], struct.unpack_from("<I", MD, _o + 0x14)[0]))
_BLOCKS = []; _cur = []
for _i, (_ni, _tok) in enumerate(_METHS):
    if (_tok & 0xffffff) == 1 and _cur:
        _BLOCKS.append(_cur); _cur = []
    _cur.append(_i)
_BLOCKS.append(_cur)
_IDX2BLOCK = {gi: bi for bi, b in enumerate(_BLOCKS) for gi in b}
_BYNAME = {}
for _gi, (_ni, _tok) in enumerate(_METHS):
    _BYNAME.setdefault(mname(_ni), []).append((_gi, _tok))

# ---- codeGenModules ----
def _cstr_at_va(va):
    o = v2o(va)
    if o is None: return None
    e = BIN.find(b"\x00", o)
    try: return BIN[o:e].decode("ascii")
    except Exception: return None
MODULES = {}   # name -> (structbase_vaddr, methodPointerCount, methodPointers_vaddr)
for _roff, _add in RELMAP.items():
    _s = _cstr_at_va(_add)
    if _s and _s.endswith(".dll") and len(_s) < 60:
        _mpslot = _roff + 0x10
        if _mpslot in RELMAP:
            _cnt = struct.unpack_from("<Q", BIN, v2o(_roff + 8))[0]
            if 0 < _cnt < 200000:
                MODULES[_s] = (_roff, _cnt, RELMAP[_mpslot])
BY_COUNT = {v[1]: k for k, v in MODULES.items()}

def resolve(name):
    """method name -> list of (token, rid, module, address)"""
    out = []
    for gi, tok in _BYNAME.get(name, []):
        bsize = len(_BLOCKS[_IDX2BLOCK[gi]]); rid = tok & 0xffffff
        mod = BY_COUNT.get(bsize)
        addr = None
        if mod:
            _, _, mp = MODULES[mod]
            addr = RELMAP.get(mp + (rid - 1) * 8)
        out.append((tok, rid, mod, addr))
    return out

# ---- addr -> name (all modules) ----
def build_addr2name():
    a2n = {}
    count2block = {len(b): b for b in _BLOCKS}
    for name, (base, cnt, mp) in MODULES.items():
        blk = count2block.get(cnt)
        if not blk: continue
        for gi in blk:
            ni, tok = _METHS[gi]; rid = tok & 0xffffff
            a = RELMAP.get(mp + (rid - 1) * 8)
            if a: a2n[a] = mname(ni)
    return a2n
_A2N = None
def addr2name():
    global _A2N
    if _A2N is None: _A2N = build_addr2name()
    return _A2N
def containing(addr):
    a2n = addr2name(); starts = sorted(a2n)
    i = bisect.bisect_right(starts, addr) - 1
    return (starts[i], a2n[starts[i]]) if i >= 0 else (None, None)

# ---- disassembly ----
def disasm(va, n=140, annotate=True):
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM); cs.detail = True
    a2n = addr2name() if annotate else {}
    o = v2o(va); code = BIN[o:o + n * 4]; lines = []
    for ins in cs.disasm(code, va):
        extra = ""
        if ins.mnemonic in ("bl", "b"):
            try:
                t = int(ins.op_str.replace("#", ""), 16)
                if t in a2n: extra = "  ; -> " + a2n[t]
            except Exception: pass
        lines.append(f"{ins.address:#010x}  {ins.mnemonic:<7} {ins.op_str}{extra}")
    return "\n".join(lines)

def callers(target):
    o0 = v2o(CODE_LO); data = BIN[o0:v2o(CODE_HI)]; out = []
    for i in range(0, len(data) - 3, 4):
        w = struct.unpack_from("<I", data, i)[0]
        if (w >> 26) == 0b100101:  # BL
            imm = w & 0x3ffffff
            if imm & 0x2000000: imm -= 0x4000000
            if CODE_LO + i + imm * 4 == target:
                out.append(CODE_LO + i)
    return out

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "modules"
    if cmd == "resolve":
        for nm in sys.argv[2:]:
            print(f"### {nm}")
            for tok, rid, mod, addr in resolve(nm):
                print(f"  token={hex(tok)} rid={rid} module={mod} addr={hex(addr) if addr else None}")
    elif cmd == "disasm":
        print(disasm(int(sys.argv[2], 16), int(sys.argv[3]) if len(sys.argv) > 3 else 140))
    elif cmd == "callers":
        a2n = addr2name()
        seen = set()
        for c in callers(int(sys.argv[2], 16)):
            st, n = containing(c)
            if st in seen: continue
            seen.add(st); print(f"  {hex(c)} in {n} @ {hex(st) if st else '?'}")
    elif cmd == "modules":
        for nm, (b, c, mp) in sorted(MODULES.items(), key=lambda x: -x[1][1]):
            print(f"  {c:7d}  {nm}")
