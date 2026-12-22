"""Keep native standalone coverage, strict stores and the NanHu pool in sync."""

from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import run
from scripts.directed_catalog import CATALOG, automatic_pool_arg, catalog_streams, directed_name
from scripts.lib import read_yaml


ROOT = Path(__file__).resolve().parents[2]
TARGET = "nanhu_v5_1"
ENABLE = "+enable_random_directed_instr=1"


class DirectedCatalogTest(unittest.TestCase):
    def setUp(self):
        self.entries = read_yaml(ROOT / CATALOG)

    def test_every_native_check_has_a_standalone_entry_and_strict_store_review(self):
        pkg = (ROOT / "src/riscv_instr_pkg.sv").read_text()
        registered = set()
        for filename in re.findall(r'`include\s+"([^"]+\.sv)"', pkg):
            source = ROOT / "src" / filename
            if not source.is_file():
                continue
            text = source.read_text()
            for name in re.findall(r"class\s+(\w+)\s+extends\s+riscv_checked_stream\b", text):
                self.assertIn("`uvm_object_utils(" + name + ")", text)
                registered.add(name)
        self.assertTrue(registered)
        registered.add("riscv_process_switch_stream")
        self.assertEqual(set(directed_name(e) for e in self.entries), registered)
        generator = (ROOT / "src/riscv_asm_program_gen.sv").read_text()
        whitelist = generator.split("function void check_restricted_directed_stream", 1)[1]
        whitelist = whitelist.split("endfunction", 1)[0]
        for name in registered:
            self.assertIn('"' + name + '"', whitelist, "review strict store safety for " + name)

    def test_default_mix_includes_catalog_and_enables_vector(self):
        profiles = read_yaml(ROOT / "yaml/big_random_feature_matrix.yaml")
        mix = next(t for t in profiles if t["test"] == "nanhu_big_random_checked")
        self.assertGreaterEqual(mix["min_checked_hits"], 1)
        opts = mix["gen_opts"].split()
        for flag in (ENABLE, "+boot_mode=m", "+enable_vector_extension=1", "+use_vector_1_0=1",
                     "+enable_random_phys_layout=1", "+restrict_store_to_data=1"):
            self.assertIn(flag, opts)
        actual = automatic_pool_arg(ROOT, TARGET, mix["gen_opts"])
        self.assertEqual(actual.strip(), "+nanhu_directed_pool=" + ",".join(catalog_streams(self.entries)))
        self.assertIn("riscv_process_switch_stream", actual)
        self.assertIn("riscv_checked_vector_stream", actual)

    def test_fetch_and_commit_cases_run_standalone_and_enter_the_pool(self):
        pool = catalog_streams(self.entries)
        by_name = {entry["test"]: entry for entry in self.entries}
        for scenario in ("ftq_boundary", "ftq_branches", "rob_walk", "vector_commit"):
            with self.subTest(scenario=scenario):
                entry = by_name["nanhu_directed_" + scenario]
                name = "riscv_checked_" + scenario + "_stream"
                self.assertEqual(directed_name(entry), name)
                self.assertEqual(pool.count(name), 1)
                self.assertEqual(entry["min_checked_hits"], 2)
                self.assertTrue(entry["check_primary_stream"])
                opts = entry["gen_opts"].split()
                self.assertIn("+directed_instr_0=" + name + ",2", opts)
                self.assertIn("+restrict_store_to_data=1", opts)
                if scenario == "vector_commit":
                    self.assertIn("+enable_vector_extension=1", opts)
                    self.assertIn("+use_vector_1_0=1", opts)

    def test_closed_or_disabled_selections_never_read_catalog(self):
        for cmd in ("", "+enable_random_directed_instr=0", "+random_directed_instr_ratio=5",
                    ENABLE + " +no_directed_instr=1", ENABLE + " +random_directed_instr=0",
                    ENABLE + " +directed_instr_0=old_stream,2", ENABLE + " +stream_name_1=old"):
            self.assertEqual(automatic_pool_arg("/missing", TARGET, cmd), "")
        self.assertEqual(automatic_pool_arg("/missing", "rv64gc", ENABLE), "")

    def test_catalog_is_the_pool_source(self):
        base = self.entries[0]
        extra = dict(base, test="new_check", gen_opts="+directed_instr_0=riscv_checked_new_stream,7")
        disabled = dict(self.entries[1], iterations=0)
        variant = dict(extra, test="another_variant")
        expected = [directed_name(base), "riscv_checked_new_stream"]
        inputs = [base, disabled, extra, variant]
        self.assertEqual(catalog_streams(inputs), expected)
        with patch("scripts.directed_catalog.read_yaml", return_value=inputs):
            for opt in (ENABLE, "+enable_random_directed_instr", "+random_directed_instr=1"):
                self.assertEqual(automatic_pool_arg(ROOT, TARGET, opt).strip(),
                                 "+nanhu_directed_pool=" + ",".join(expected))

    def test_multiline_options_reach_the_simulator_and_catalog_once_per_test(self):
        explicit = "+directed_instr_0=riscv_int_numeric_corner_stream,1"
        tests = [dict(test=name, iterations=2, gen_test="riscv_instr_base_test", gen_opts=opts)
                 for name, opts in (("closed", ENABLE + "\n " + explicit), ("auto", ENABLE))]
        with TemporaryDirectory() as root, patch("scripts.directed_catalog.read_yaml",
                                                 return_value=self.entries) as read:
            log = StringIO()
            run.do_simulate("sim <sim_opts>", "vcs", tests, root, "+boot_mode=m\n",
                            run.SeedGen(3, None, None), "", "rv64gc", "", "", 10, "", 1, root,
                            False, True, log, TARGET)
            read.assert_called_once()
        lines = [line for line in log.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 4)
        for line in lines[:2]:
            self.assertIn(explicit, line.split())
            self.assertNotIn("+nanhu_directed_pool=", line)
        for line in lines[2:]:
            self.assertIn("+nanhu_directed_pool=", line)
            self.assertNotIn(explicit, line)

    def test_malformed_entries_fail_before_generation(self):
        case = self.entries[0]
        invalid = [None, [], {}, ["bad"], [case, case], [dict(case, iterations=0)]]
        for update in ({"iterations": -1}, {"iterations": "2"}, {"iterations": True},
                       {"no_iss": 1}, {"no_gcc": 1}, {"min_checked_hits": 0},
                       {"min_checked_hits": True}, {"check_primary_stream": False},
                       {"gen_opts": None}, {"gen_opts": "+directed_instr_0=unsafe,4"},
                       {"gen_opts": case["gen_opts"] + " +directed_instr_1=unsafe,4"},
                       {"gen_opts": case["gen_opts"] + " +stream_name_1=another"}):
            invalid.append([dict(case, **update)])
        switch = next(e.copy() for e in self.entries if "min_process_switch_hits" in e)
        del switch["min_process_switch_hits"]
        invalid.append([switch])
        for bad in invalid:
            with self.subTest(value=bad), self.assertRaises(ValueError):
                catalog_streams(bad)


if __name__ == "__main__":
    unittest.main()
