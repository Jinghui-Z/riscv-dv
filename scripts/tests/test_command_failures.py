"""Regression checks for subprocess signals and early Spike termination."""

import json
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

import run
from scripts import lib


SIGNALLED = "/bin/bash -c 'kill -TERM $$'"
NONZERO = "/bin/bash -c 'exit 9'"


class CommandFailures(unittest.TestCase):
    def setUp(self):
        terminal = patch.object(lib.os, "system")
        terminal.start()
        self.addCleanup(terminal.stop)

    def test_serial_signal_and_positive_exit_fail(self):
        for command, code in ((SIGNALLED, -signal.SIGTERM), (NONZERO, 9)):
            with self.subTest(code=code), self.assertLogs(level="ERROR") as logs, \
                    self.assertRaises(SystemExit) as status:
                lib.run_cmd(command)
            self.assertEqual(status.exception.code, lib.RET_FAIL)
            self.assertIn("return code: {}".format(code), logs.output[0])

    def test_parallel_collects_every_failure_with_the_correct_command(self):
        with self.assertLogs(level="ERROR") as logs, self.assertRaises(SystemExit) as status:
            lib.run_parallel_cmd([SIGNALLED, NONZERO, "/bin/true"])
        self.assertEqual(status.exception.code, lib.RET_FAIL)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("return code: -{}, cmd:{}".format(int(signal.SIGTERM), SIGNALLED),
                      logs.output[0])
        self.assertIn("return code: 9, cmd:" + NONZERO, logs.output[1])

    def test_parallel_timeout_on_first_child_is_failure(self):
        with self.assertLogs(level="ERROR") as logs, self.assertRaises(SystemExit):
            lib.run_parallel_cmd(["/bin/sleep 10"], timeout_s=0.05)
        self.assertIn("Timeout", logs.output[0])

    def test_explicit_opt_outs_and_success_still_work(self):
        self.assertEqual(lib.run_cmd("/bin/echo hello"), "hello\n")
        lib.run_parallel_cmd(["/bin/true"])
        with patch.object(lib.logging, "error") as error:
            lib.run_cmd(NONZERO, check_return_code=False)
            lib.run_parallel_cmd([NONZERO], check_return_code=False)
            error.assert_not_called()
        with self.assertLogs(level="ERROR") as logs:
            lib.run_cmd(SIGNALLED, exit_on_error=0)
            lib.run_parallel_cmd([SIGNALLED], exit_on_error=0)
        self.assertEqual(len(logs.output), 2)


class IssFailureReports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "asm_test").mkdir()
        self.log = self.root / "spike_sim" / "mixed_0.log"
        self.assembly = self.root / "asm_test" / "mixed_0.S"
        self.assembly.write_text(
            "# PROCESS_SWITCH_INJECTION: p_begin p_pass\n"
            "# DV_CHECKED: riscv_checked_csr_stream h0_checked_riscv_checked_csr_stream_begin "
            "h0_checked_riscv_checked_csr_stream_pass h0_checked_riscv_checked_csr_stream_fail\n")
        self.symbols = {
            "tohost": 0x80005000, "p_begin": 0x1000, "p_pass": 0x1010,
            "h0_checked_riscv_checked_csr_stream_begin": 0x2000,
            "h0_checked_riscv_checked_csr_stream_pass": 0x2010,
            "h0_checked_riscv_checked_csr_stream_fail": 0x2020,
        }

    def simulate(self, command, iss="spike"):
        with patch.object(run, "parse_iss_yaml", return_value=command):
            run.iss_sim([{"test": "mixed", "iterations": 1}], str(self.root), iss,
                        "unused", "", "rv64i", "msu", "", 10, True, None)

    def test_failed_spike_still_writes_both_reports(self):
        # Fake an abbreviated retire log and an HTIF failure, without a DUT or ISS.
        command = ("/bin/bash -c 'echo \"core 0: 3 0x2000 (0x00000013)\"; "
                   "echo \"core 0: 3 0x2020 (0x00100513)\"; exit 1'")
        with patch("scripts.process_switch_validation._nm_symbols", return_value=self.symbols), \
                patch("scripts.checked_stream_validation._nm_symbols", return_value=self.symbols), \
                self.assertLogs(level="ERROR"), self.assertRaises(SystemExit) as status:
            self.simulate(command)
        self.assertEqual(status.exception.code, lib.RET_FAIL)
        for suffix, reason in (("process-switch", "no normal DV tohost pass"),
                               ("checked", "fail marker")):
            artifact = self.log.with_suffix("." + suffix + "-validation.json")
            report = json.loads(artifact.read_text())
            self.assertEqual(report["status"], "failed")
            self.assertIn(reason, report["error"])

    def test_signal_not_hidden_by_successful_validators(self):
        with patch.object(run, "validate_process_switch_spike") as process, \
                patch.object(run, "validate_checked_spike") as checked, \
                self.assertLogs(level="ERROR"), self.assertRaises(SystemExit) as status:
            self.simulate(SIGNALLED)
        self.assertEqual(status.exception.code, lib.RET_FAIL)
        process.assert_called_once()
        checked.assert_called_once()

    def test_validator_error_does_not_replace_process_error(self):
        with patch.object(run, "run_cmd", side_effect=SystemExit(7)), \
                patch.object(run, "validate_process_switch_spike", side_effect=OSError("disk")), \
                patch.object(run, "validate_checked_spike", side_effect=RuntimeError("check")), \
                self.assertLogs(level="ERROR"), self.assertRaises(SystemExit) as status:
            self.simulate("unused")
        self.assertEqual(status.exception.code, 7)

    def test_interrupt_and_other_iss_exit_immediately(self):
        for iss, code in (("spike", 130), ("ovpsim", 1)):
            with self.subTest(iss=iss), patch.object(run, "run_cmd", side_effect=SystemExit(code)), \
                    patch.object(run, "validate_checked_spike") as checked, \
                    self.assertRaises(SystemExit) as status:
                self.simulate("unused", iss)
            self.assertEqual(status.exception.code, code)
            checked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
