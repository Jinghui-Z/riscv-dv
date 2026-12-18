"""Check randomized DV physical addresses after GNU link and objcopy."""

import json
from pathlib import Path
import re
import struct

from scripts.process_switch_validation import _nm_symbols


BASE = 0x80000000
END = 0x88000000
PAGE = 4096


def record_layout(assembly, elf, binary, gen_opts=""):
    """Require the requested layout even when reusing a generator executable."""
    with Path(assembly).open("rb") as source:
        header = source.read(1024)
    report = Path(elf).with_suffix(".phys-layout.json")
    if report.exists():
        report.unlink()
    if b"__dv_text_page" not in header:
        requested = re.search(r"(?:^|\s)\+enable_random_phys_layout=([01])(?=\s|$)", gen_opts or "")
        if requested and requested.group(1) == "1":
            raise RuntimeError("Missing physical layout in generated assembly " + str(assembly))
        return

    symbols = _nm_symbols(elf)
    required = ("_start", "h0_start", "__dv_store_data_start", "__dv_store_data_end",
                "__dv_text_page", "__dv_data_gap_pages", "_end")
    missing = set(required) - symbols.keys()
    if missing:
        raise RuntimeError("Missing physical layout symbols: " + ", ".join(sorted(missing)))
    translated = "__dv_translated_boot" in symbols
    limit = BASE + 4 * 1024 * 1024 if translated else END
    text = symbols["h0_start"]
    data = symbols["__dv_store_data_start"]
    text_page = symbols["__dv_text_page"]
    gap = symbols["__dv_data_gap_pages"]
    if not (symbols["_start"] == BASE and 1 <= text_page <= 64 and 1 <= gap <= 64
            and text == BASE + text_page * PAGE and data % PAGE == 0
            and text + gap * PAGE < data < symbols["__dv_store_data_end"]
            <= symbols["_end"] <= limit):
        raise RuntimeError("Invalid linked physical layout in " + str(elf))

    # Compare actual load addresses with the bytes a raw image loader sees.
    # This catches a displaced first load, an entry override or missing padding.
    size = Path(binary).stat().st_size
    with Path(elf).open("rb") as executable, Path(binary).open("rb") as raw:
        header = executable.read(64)
        if (len(header) != 64 or header[:6] != b"\x7fELF\x02\x01" or
                struct.unpack_from("<H", header, 18)[0] != 243 or  # EM_RISCV
                struct.unpack_from("<Q", header, 24)[0] != BASE):
            raise RuntimeError("Expected RV64 ELF entry 0x80000000")
        phoff = struct.unpack_from("<Q", header, 32)[0]
        phsize, count = struct.unpack_from("<HH", header, 54)
        if phsize != 56 or phoff + count * phsize > Path(elf).stat().st_size:
            raise RuntimeError("Invalid ELF program header table")
        pending = {BASE, text, data}
        for i in range(count):
            executable.seek(phoff + phsize * i)
            kind, flags, offset, va, pa, length, mem_size, _ = struct.unpack(
                "<IIQQQQQQ", executable.read(56))
            if kind != 1:  # PT_LOAD
                continue
            if not (BASE <= pa == va and pa + mem_size <= limit and length <= mem_size):
                raise RuntimeError("PT_LOAD outside identity-mapped DV RAM")
            executable.seek(offset)
            raw.seek(pa - BASE)
            if length and (pa - BASE + length > size or
                           raw.read(length) != executable.read(length)):
                raise RuntimeError("Binary disagrees with ELF at PA " + hex(pa))
            for address in pending.copy():
                if pa <= address < pa + length and flags & (2 if address == data else 1):
                    pending.remove(address)
        if pending:
            raise RuntimeError("Missing ELF load segments for " + str(sorted(pending)))
    addresses = ("_start", "h0_start", "main", "__dv_store_data_start", "region_0",
                 "region_1", "amo_0", "__dv_store_data_end", "tohost", "_end")
    report.write_text(json.dumps({
        "translated_boot": translated, "image_limit": hex(limit),
        "text_page": text_page, "data_gap_pages": gap, "binary_bytes": size,
        "physical_addresses": {name: hex(symbols[name]) for name in addresses if name in symbols},
    }, indent=2) + "\n", encoding="utf-8")
    return report
