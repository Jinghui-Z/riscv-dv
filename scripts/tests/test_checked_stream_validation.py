"""Retired-PC and HTIF checks for native directed stream self-tests."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import checked_stream_validation as validator


CSR = "riscv_checked_csr_stream"
VEC = "riscv_checked_vector_stream"
A = "h0_main_7_checked_" + CSR
B = "h0_main_9_checked_" + VEC
MARKER = "7: # DV_CHECKED: {0} {1}_begin {1}_pass {1}_fail\n"
PASS = "core 0: 3 0x80003000 (0x00133023) mem 0x80005000 0x1\n"


def commit(pc):
    return "core   0: 3 0x{:016x} (0x00000013)\n".format(pc)


def visit(pc):
    return commit(pc) + commit(pc + 4) + commit(pc + 16)


class CheckedStreamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.asm = root / "case.S"
        self.log = root / "case.log"
        self.artifact = root / "case.checked-validation.json"
        self.elf = root / "case.o"
        self.asm.write_text(MARKER.format(CSR, A) + MARKER.format(VEC, B))
        self.symbols = {"tohost": 0x80005000, A + "_begin": 0x1000, A + "_pass": 0x1010,
                        A + "_fail": 0x1008, B + "_begin": 0x2000, B + "_pass": 0x2010,
                        B + "_fail": 0x2008}
        nm = patch.object(validator, "_nm_symbols", return_value=self.symbols)
        self.nm = nm.start()
        self.addCleanup(nm.stop)

    def validate(self, trace, minimum=0, required=None):
        self.log.write_text(trace)
        return validator.validate_spike(self.log, self.elf, self.asm, minimum, required)

    def test_only_completed_visits_count(self):
        result = self.validate(visit(0x1000) * 2 + visit(0x2000) + PASS, 2, CSR)
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["program_pass"])
        self.assertEqual(result["stream_hits"], {CSR: 2, VEC: 1})
        self.assertEqual(result["injection_hits"], {A + "_begin": 2, B + "_begin": 1})
        self.assertEqual(len(result["intervals"]), 3)
        self.assertEqual(json.loads(self.artifact.read_text()), result)

    def test_disassembly_and_skips_do_not_count_as_hits(self):
        decoded = visit(0x1000).replace("0: 3 ", "0: ")
        self.assertEqual(self.validate(decoded + PASS)["status"], "not_reached")
        result = self.validate(decoded + visit(0x2000) + PASS, 1)
        self.assertEqual(result["status"], "passed_partial")
        self.assertEqual(result["skipped_injections"], [A + "_begin"])
        with self.assertRaisesRegex(RuntimeError, "Only 0.*minimum is 1"):
            self.validate(decoded + visit(0x2000) + PASS, required=CSR)
        failed = json.loads(self.artifact.read_text())
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["stream_hits"][CSR], 0)
        self.assertIn("minimum is 1", failed["error"])
        with self.assertRaisesRegex(RuntimeError, "Only 1.*minimum is 2"):
            self.validate(visit(0x1000) + visit(0x2000) + PASS, 2, VEC)

    def test_bad_marker_sequence(self):
        for trace, message in ((commit(0x1008), "fail marker"),
                               (commit(0x1010), "without matching"),
                               (commit(0x1000) + commit(0x2010), "without matching"),
                               (commit(0x1000) + commit(0x2000), "Nested"),
                               (commit(0x1000), "no successful return"),
                               (visit(0x1000).replace("0: 3 ", "0: 1 "), "outside M-mode")):
            with self.subTest(trace=trace), self.assertRaisesRegex(RuntimeError, message):
                self.validate(trace)

    def test_traps_inside_directed_block_fail(self):
        for reason in ("exception trap_load_page_fault", "exception trap_illegal_instruction",
                       "interrupt #11"):
            trap = "core   0: " + reason + ", epc 0x1004\n"
            with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeError, "trap inside"):
                self.validate(commit(0x1000) + trap + commit(0x1010) + PASS)
            # The runner's independent strict trap check owns unrelated traps.
            self.validate(visit(0x1000) + trap + PASS, 1)

    def test_commit_after_all_checks_must_signal_normal_completion(self):
        for trace in (PASS + visit(0x1000), visit(0x1000),
                      visit(0x1000) + PASS.replace("0: 3 ", "0: "),
                      visit(0x1000) + PASS.replace(" 0x1\n", " 0x3\n"),
                      commit(0x1000) + PASS + commit(0x1010) + PASS,
                      visit(0x1000) + PASS + "*** FAILED ***\n"):
            with self.subTest(trace=trace), self.assertRaises(RuntimeError):
                self.validate(trace)

    def test_malformed_or_forged_labels(self):
        original = MARKER.format(CSR, A)
        for text in ("# DV_CHECKED: bad\n", "nop " + original, original + original,
                     original.replace(CSR, VEC, 1), original.replace(A + "_pass", B + "_pass")):
            self.asm.write_text(text)
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                self.validate(visit(0x1000) + PASS)

    def test_aliased_and_missing_symbols(self):
        for name in ("tohost", A + "_begin", B + "_pass"):
            with self.subTest(name=name), patch.dict(self.symbols, {A + "_fail": self.symbols[name]}):
                with self.assertRaisesRegex(RuntimeError, "distinct"):
                    self.validate(visit(0x1000) + PASS)
        del self.symbols[B + "_pass"]
        with self.assertRaisesRegex(RuntimeError, "Missing.*symbol"):
            self.validate(visit(0x1000) + PASS)

    def test_missing_optional_metadata_needs_no_elf_or_log(self):
        self.asm.write_text("nop\n")
        for absent in (False, True):
            if absent:
                self.asm.unlink()
            self.assertEqual(validator.validate_spike(self.log, self.elf, self.asm), {})
            with self.assertRaisesRegex(RuntimeError, "No DV_CHECKED"):
                self.validate(PASS, 1)
        self.nm.assert_not_called()

    def test_invalid_options(self):
        for bad in (-1, True, "1", 0.5):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, "non-negative"):
                self.validate(PASS, bad)
        for bad in ("", "two names", True):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, "Invalid required"):
                self.validate(PASS, required=bad)


if __name__ == "__main__":
    unittest.main()
