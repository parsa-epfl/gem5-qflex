"""gem5 CPU features of a restored QFlex guest: the release, reduced to what
the guest saw.

Why
---
In gem5 the ID registers only *announce* features. What the CPU executes is
decided by the release (release->has(FEAT_...), e.g. in isa/insts/pauth.isa).
qflex_system.py builds the machine with ArmAllRelease (minus SECURITY and
VIRTUALIZATION), the maximum gem5 implements. QEMU is lowered to
min(QEMU, gem5) with id-overrides, so the guest never sees more than gem5
executes. But gem5 can execute more than the guest saw: with the full
release, a restored guest could run instructions that were undefined in
QEMU (e.g. WFET, PACGA), and gem5 announces its own ID_AA64PFR0/PFR1 (it
does not restore them from the checkpoint).

Where the table comes from
--------------------------
gem5 computes its AArch64 ID registers from the release in
src/arch/arm/regs/misc.cc, one line per field, e.g.

    isar0_el1.aes = release->has(ArmExtension::FEAT_PMULL) ?
        0x2 : release->has(ArmExtension::FEAT_AES) ? 0x1 : 0x0;

read_table() parses these lines from the gem5 sources this config belongs
to, and the bit position of each field from src/arch/arm/regs/misc_types.hh
(BitUnion64(AA64ISAR0) ... Bitfield<7, 4> aes). The result is, for each
field, its extensions in priority order with the value each one gives
(here [(FEAT_PMULL, 2), (FEAT_AES, 1)]), 0 if none is in the release. The
table follows gem5 when gem5 changes; the parser stops if a line has a
form it does not know. Caveat: it reads the sources, so they must be those
of the gem5 binary that runs.

The extensions that set no AArch64 ID field are in NO_ID_FIELD, each with
its rule. An extension of the release that is in neither stops the restore
(a new gem5 extension must be classified).

The reduction
-------------
reduce() starts from the machine's release and, for every field, removes
each extension whose value is above what the guest saw (the converted ID
registers of m5.cpt, read by read_id_registers). Then it checks every field
again: what gem5 computes with the reduced release must equal what the
guest saw, otherwise it stops (e.g. a level gem5 cannot produce). Nothing
is hard-coded: if the guest saw a feature (e.g. a future QEMU exposing
SME2), its extension stays.

Info fields (sizes such as VMIDBits or VARange, EL2/EL3) hold gem5's value
in m5.cpt (convert.py id_merge), the value of the reference checkpoints,
which were made with the same machine release: they never remove anything.

This module has no gem5 import; the caller passes the release's extension
names.
"""

import os
import re

# Extensions of ArmAllRelease that set no AArch64 ID field in misc.cc.
# name -> (rule, reason). A rule is (register, low bit, width, min level):
# the extension is kept if that field of the guest's register is at least
# min level; None keeps it. The field positions are those of the Arm ARM
# (same as QPoints/cpu_model_features/id_fields.py); gem5 does not define
# these fields because it fills them from a parameter or not at all.
NO_ID_FIELD = {
    "FEAT_FGT": (
        ("ID_AA64MMFR0_EL1", 56, 4, 1),
        "fine-grained traps (EL2 registers); MMFR0.FGT comes from the "
        "id_aa64mmfr0_el1 parameter (0), not from the release",
    ),
    "FEAT_RNG_TRAP": (
        ("ID_AA64PFR1_EL1", 28, 4, 1),
        "trap of RNDR to EL3 (SCR_EL3.TRNDR); gem5 does not set "
        "PFR1.RNDR_trap",
    ),
    "FEAT_LPA": (
        ("ID_AA64MMFR0_EL1", 0, 4, 6),
        "52-bit physical addresses; gem5 only uses it to accept "
        "phys_addr_range_64 = 52, MMFR0.PARange comes from that parameter",
    ),
    "FEAT_AA32BF16": (
        None,
        "AArch32 only (ID_ISAR6.BF16); the AArch32 ID registers are not "
        "converted (gem5's values, see conversion_dict.py)",
    ),
    "LPAE": (
        None,
        "AArch32 only (ID_MMFR0.VMSA); the AArch32 ID registers are not "
        "converted (gem5's values, see conversion_dict.py)",
    ),
}

_INIT_REG = re.compile(
    r"InitReg\(MISCREG_ID_(AA64\w+)_EL1\)(.*?)(?=\n\s*InitReg\()", re.S
)
_ASSIGN = re.compile(r"\b\w+\.(\w+)\s*=\s*([^;]*);")
_HAS = re.compile(r"release->has\(ArmExtension::(\w+)\)")
_LEVEL = re.compile(
    r"release->has\(ArmExtension::(\w+)\)\s*\)?\s*\?\s*(0x[0-9a-fA-F]+|\d+)"
)
_ELSE_ZERO = re.compile(r":\s*\(?\s*(0x0|0)\s*\)*\s*$")
_BITUNION = re.compile(r"BitUnion64\((AA64\w+)\)(.*?)EndBitUnion", re.S)
_BITFIELD = re.compile(r"Bitfield<(\d+)(?:,\s*(\d+))?>\s+(\w+);")


def read_table(gem5_root):
    """[{reg, field, lo, width, levels: [(extension, value), ...]}, ...]:
    every AArch64 ID register field gem5 computes from the release."""
    regs_dir = os.path.join(gem5_root, "src", "arch", "arm", "regs")
    with open(os.path.join(regs_dir, "misc_types.hh")) as f:
        types = f.read()
    with open(os.path.join(regs_dir, "misc.cc")) as f:
        misc = f.read()

    layout = {}
    for m in _BITUNION.finditer(types):
        for b in _BITFIELD.finditer(m.group(2)):
            hi = int(b.group(1))
            lo = int(b.group(2) or hi)
            layout.setdefault(m.group(1), {})[b.group(3)] = (lo, hi - lo + 1)

    table = []
    for m in _INIT_REG.finditer(misc):
        reg = m.group(1)
        reset = m.group(2).split(".faultRead")[0]   # the .reset(...) part
        for a in _ASSIGN.finditer(reset):
            name, expr = a.group(1), " ".join(a.group(2).split())
            uses = _HAS.findall(expr)
            if not uses:
                continue                             # not from the release
            levels = [(e, int(v, 0)) for e, v in _LEVEL.findall(expr)]
            if len(levels) != len(uses) or not _ELSE_ZERO.search(expr):
                raise ValueError(f"misc.cc: cannot read ID_{reg}_EL1.{name} "
                                 f"= {expr}")
            if name not in layout.get(reg, {}):
                raise ValueError(f"misc_types.hh: no field {name} in {reg}")
            lo, width = layout[reg][name]
            row = dict(reg=f"ID_{reg}_EL1", field=name, lo=lo,
                       width=width, levels=levels)
            # A later assignment to the same field replaces the earlier one,
            # as in C++ (gem5 v26 sets ISAR0.sha2 twice).
            same = [i for i, r in enumerate(table)
                    if r["reg"] == row["reg"] and r["field"] == name]
            if same:
                table[same[0]] = row
            else:
                table.append(row)
    if not table:
        raise ValueError(f"no ID register field read from {regs_dir}")
    return table


def read_id_registers(m5cpt, names):
    """ID registers {REGISTER: value} of the guest, from a converted m5.cpt.

    Reads the [...cpus<N>.isa.miscRegs] section of every CPU (cpus with one
    CPU, cpus0 or cpus00 with several) and checks that all CPUs have the same
    values: the release is shared by all CPUs.
    """
    section_re = re.compile(r"\.cpus(\d*)\.isa\.miscRegs\]$")
    wanted = {reg.lower(): reg for reg in names}
    per_cpu, cpu = {}, None
    with open(m5cpt) as f:
        for line in f:
            line = line.strip()
            if line.startswith("["):
                m = section_re.search(line)
                cpu = m.group(1) if m else None
                if cpu is not None:
                    per_cpu.setdefault(cpu, {})
                continue
            if cpu is not None and "=" in line:
                key, val = line.split("=", 1)
                if key in wanted:
                    per_cpu[cpu][wanted[key]] = int(val)
    if not per_cpu:
        raise ValueError(f"no CPU miscRegs section in {m5cpt}")
    first, *others = per_cpu.values()
    missing = sorted(set(names) - set(first))
    if missing:
        raise ValueError(f"{m5cpt}: missing {', '.join(missing)}")
    if any(regs != first for regs in others):
        raise ValueError(f"{m5cpt}: the CPUs have different ID registers")
    return first


def _get(regs, reg, lo, width):
    return (regs[reg] >> lo) & ((1 << width) - 1)


def _computed(row, kept):
    """What gem5 computes for a field with the extensions in kept."""
    return next((v for e, v in row["levels"] if e in kept), 0)


def _short(reg, field):
    return f"{reg[3:-4].replace('AA64', '')}.{field}"     # e.g. ISAR0.aes


def reduce(extensions, table, m5cpt):
    """Reduce a release to the features the guest saw.

    extensions: names of the machine release's extensions.
    Returns (kept, removed): the names to keep, in the given order, and
    [(name, reason)] for the others.
    Raises ValueError if an extension is unknown or a field cannot match.
    """
    known = {e for row in table for e, _ in row["levels"]} | set(NO_ID_FIELD)
    unknown = [e for e in extensions if e not in known]
    if unknown:
        raise ValueError(
            f"extensions in no ID field of misc.cc and not in NO_ID_FIELD: "
            f"{', '.join(unknown)} (classify them in qflex_features.py)")

    names = {row["reg"] for row in table}
    names |= {rule[0] for rule, _ in NO_ID_FIELD.values() if rule}
    regs = read_id_registers(m5cpt, names)

    kept, why = set(extensions), {}
    for row in table:
        seen = _get(regs, row["reg"], row["lo"], row["width"])
        for ext, value in row["levels"]:
            if value > seen and ext in kept:
                kept.discard(ext)
                why[ext] = (f"{_short(row['reg'], row['field'])}: gem5 {value},"
                            f" guest {seen}")
    for ext, (rule, _) in NO_ID_FIELD.items():
        if rule is None or ext not in kept:
            continue
        reg, lo, width, level = rule
        seen = _get(regs, reg, lo, width)
        if seen < level:
            kept.discard(ext)
            why[ext] = f"{reg[3:-4]}[{lo + width - 1}:{lo}] = {seen} < {level}"

    wrong = [
        f"{_short(row['reg'], row['field'])}: guest "
        f"{_get(regs, row['reg'], row['lo'], row['width'])}, gem5 "
        f"{_computed(row, kept)}"
        for row in table
        if _computed(row, kept)
        != _get(regs, row["reg"], row["lo"], row["width"])
    ]
    if wrong:
        raise ValueError(f"no release gives the guest's ID fields: "
                         f"{'; '.join(wrong)}")
    removed = [(e, why[e]) for e in extensions if e not in kept]
    return [e for e in extensions if e in kept], removed
