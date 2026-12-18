"""NanHu's standalone directed testlist also supplies the automatic SV pool."""

import re
from pathlib import Path

from scripts.lib import read_yaml


CATALOG = "yaml/nanhu_directed.yaml"
_DIRECTED = re.compile(r"\+directed_instr_0=(riscv_(?:checked_\w+|process_switch)_stream),[1-9][0-9]*")


def directed_name(entry):
    """Require a single unambiguous primary stream in each standalone case."""
    if not isinstance(entry.get("gen_opts"), str):
        raise ValueError("Expected a string of gen_opts in the directed test")
    opts = entry["gen_opts"].split()
    specs = [opt for opt in opts if opt.startswith(("+directed_instr_", "+stream_name_"))]
    match = _DIRECTED.fullmatch(specs[0]) if len(specs) == 1 else None
    if not match:
        raise ValueError("{} needs exactly one +directed_instr_0=riscv_checked_*_stream,N"
                         .format(entry.get("test", "<unnamed>")))
    return match.group(1)


def catalog_streams(entries):
    """Read enabled cases in file order. Repeated variants do not bias the draw."""
    streams = []
    names = set()
    if not isinstance(entries, list):
        raise ValueError("Expected a list of standalone NanHu tests")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("test"), str) or not entry["test"]:
            raise ValueError("Each NanHu directed entry must have a test name")
        name = entry["test"]
        if name in names:
            raise ValueError("Duplicate directed test: " + name)
        names.add(name)
        if type(entry.get("iterations")) is not int or entry["iterations"] < 0:
            raise ValueError(name + " requires non-negative integer iterations")
        if not entry["iterations"]:
            continue
        stream = directed_name(entry)
        switch = stream == "riscv_process_switch_stream"
        primary = entry.get("check_primary_stream", False)
        if not entry.get("gen_test") or type(primary) is not bool or primary == switch:
            raise ValueError(name + " needs gen_test and the correct primary stream check")
        minimum = entry.get("min_process_switch_hits" if switch else "min_checked_hits")
        if type(minimum) is not int or minimum < 1 or entry.get("no_iss") or entry.get("no_gcc"):
            raise ValueError(name + " requires GNU, Spike and a positive self-check minimum")
        if stream not in streams:
            streams.append(stream)
    if not streams:
        raise ValueError("No enabled NanHu directed streams")
    return streams


def automatic_pool_arg(root, target, cmd):
    """Only augment NanHu automatic draws. Explicit weighted lists stay closed."""
    if target != "nanhu_v5_1":
        return ""
    opts = cmd.split()
    if any(re.match(r"\+(?:directed_instr|stream_name)_\d+=", arg) for arg in opts):
        return ""
    # Like the SV command line processor, honor the first explicit value
    # of a key. The short alias takes precedence over the long spelling.
    values = {}
    for opt in opts:
        name, sep, value = opt.partition("=")
        if sep:
            values.setdefault(name, value)
    enabled = values.get("+random_directed_instr",
                         values.get("+enable_random_directed_instr",
                                    "1" if "+enable_random_directed_instr" in opts else "0"))
    if enabled != "1" or values.get("+no_directed_instr") == "1":
        return ""
    streams = catalog_streams(read_yaml(Path(root) / CATALOG))
    return " +nanhu_directed_pool=" + ",".join(streams) + " "
