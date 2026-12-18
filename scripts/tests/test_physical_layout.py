"""GNU link and raw image regression checks for the physical placement option."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts.physical_layout import BASE, PAGE, record_layout


REPO = Path(__file__).resolve().parents[2]
GCC = os.environ.get("RISCV_GCC")
OBJCOPY = os.environ.get("RISCV_OBJCOPY")
BODY = """
.section .text
h0_start:
    nop
main:
    nop
    .balign 4096
    nop
.section .dv_store_data.random.region_0,"aw",@progbits
    .balign 4096
region_0:
    .word 0x12345678
"""
HEADER = """
.globl _start, __dv_text_page, __dv_data_gap_pages, h0_start
.set __dv_text_page, {page}
.set __dv_data_gap_pages, {gap}
.section .dv_boot,"ax",@progbits
_start:
    la x6, h0_start
    jalr x0, x6, 0
"""
OPTION = "+enable_random_phys_layout=1"


class LayoutTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.asm = Path(temp.name) / "test.S"
        self.elf = self.asm.with_suffix(".o")
        self.binary = self.asm.with_suffix(".bin")

    def build(self, source, should_link=True, flags=()):
        if not (GCC and OBJCOPY and shutil.which(GCC) and shutil.which(OBJCOPY)):
            self.skipTest("Set RISCV_GCC and RISCV_OBJCOPY for GNU link tests")
        self.asm.write_text(source)
        result = subprocess.run([
            GCC, "-march=rv64imac", "-mabi=lp64", "-nostdlib", "-static",
            *flags, "-T", str(REPO / "scripts/link.ld"), str(self.asm), "-o", str(self.elf)
        ], capture_output=True, text=True)
        if not should_link:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("DV physical layout", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        subprocess.run([OBJCOPY, "-O", "binary", str(self.elf), str(self.binary)], check=True)

    def test_stale_generator(self):
        self.asm.write_text(".text\n_start: nop\n")
        self.assertIsNone(record_layout(self.asm, self.elf, self.binary))
        override = "+enable_random_phys_layout=0 " + OPTION
        self.assertIsNone(record_layout(self.asm, self.elf, self.binary, override))
        with self.assertRaisesRegex(RuntimeError, "Missing physical layout"):
            record_layout(self.asm, self.elf, self.binary, OPTION)

    def test_legacy_layout(self):
        self.build(".globl _start\n.text\n_start: nop\n" + BODY.replace(".random.", "."))
        self.assertIsNone(record_layout(self.asm, self.elf, self.binary))
        self.assertEqual(self.binary.stat().st_size, 2 * PAGE + 4)

    def test_text_and_data_draws_and_replay(self):
        first_image = None
        for page, gap in [(1, 1), (1, 64), (64, 1), (64, 64), (1, 1)]:
            with self.subTest(page=page, gap=gap):
                self.build(HEADER.format(page=page, gap=gap) + BODY)
                report = record_layout(self.asm, self.elf, self.binary, OPTION)
                record = json.loads(report.read_text())
                addresses = record["physical_addresses"]
                self.assertEqual(addresses["_start"], hex(BASE))
                self.assertEqual(addresses["h0_start"], hex(BASE + page * PAGE))
                self.assertEqual(addresses["region_0"], hex(BASE + (page + 2 + gap) * PAGE))
                self.assertEqual(self.binary.read_bytes()[-4:], bytes.fromhex("78563412"))
                if (page, gap) == (1, 1):
                    if first_image is not None:
                        self.assertEqual(first_image, self.binary.read_bytes())
                    first_image = self.binary.read_bytes()

    def test_translated_boot_bounds_keep_kernel_pages_in_l0_tables(self):
        source = HEADER.format(page=64, gap=64) + BODY
        translated = ".globl __dv_translated_boot\n.set __dv_translated_boot, 1\n"
        large_stack = '.section .kernel_stack,"aw",@nobits\n.space 0x400000\n'
        self.build(translated + source)
        report = record_layout(self.asm, self.elf, self.binary, OPTION)
        info = json.loads(report.read_text())
        self.assertTrue(info["translated_boot"])
        self.assertEqual(info["image_limit"], "0x80400000")
        self.build(translated + source + large_stack, should_link=False)
        self.build(source + large_stack)
        report = record_layout(self.asm, self.elf, self.binary, OPTION)
        self.assertEqual(json.loads(report.read_text())["image_limit"], "0x88000000")

    def test_data_pages_survive_hypertest_gc(self):
        self.build(HEADER.format(page=1, gap=2) + BODY, flags=["-Wl,--gc-sections"])
        report = record_layout(self.asm, self.elf, self.binary, OPTION)
        self.assertIn("region_0", json.loads(report.read_text())["physical_addresses"])

    def test_binary_corruption(self):
        self.build(HEADER.format(page=2, gap=8) + BODY)
        with self.binary.open("r+b") as raw:
            raw.seek(2 * PAGE)
            raw.write(b"\xff")
        with self.assertRaisesRegex(RuntimeError, "Binary disagrees"):
            record_layout(self.asm, self.elf, self.binary, OPTION)

    def test_bad_draws_fail_link(self):
        for page, gap in [(0, 1), (1, 0), (65, 1), (1, 65)]:
            with self.subTest(page=page, gap=gap):
                self.build(HEADER.format(page=page, gap=gap) + BODY, should_link=False)
