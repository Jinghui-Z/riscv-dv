"""Verify NanHu native directed self-checks against Spike's retired PCs."""

import json
from pathlib import Path
import re

from scripts.process_switch_validation import _COMMENT, _SYMBOL, _nm_symbols, _COMMIT, _WRITE


_MARKER = re.compile(_COMMENT + r"DV_CHECKED:[ \t]*" +
                     r"[ \t]+".join([_SYMBOL] * 4) + r"[ \t]*$", re.MULTILINE)
_DECLARATION = re.compile(r"#[ \t]*DV_CHECKED\b")
_TRAP = re.compile(r"^core\s+0:\s+(?:exception|interrupt)\b")


def _markers(text, symbols):
    entries = _MARKER.findall(text)
    if len(entries) != len(_DECLARATION.findall(text)):
        raise RuntimeError("Malformed DV_CHECKED metadata")
    # Match the ELF tags to the named class, including when a caller requests
    # one specific stream in a program containing several other checks.
    markers = {}
    if "tohost" not in symbols:
        raise RuntimeError("Missing checked stream ELF symbol: tohost")
    for stream, begin, passed, failed in entries:
        tag = begin[:-len("_begin")]
        if (not tag.endswith("_checked_" + stream) or begin != tag + "_begin" or
                passed != tag + "_pass" or failed != tag + "_fail"):
            raise RuntimeError("Mismatched DV_CHECKED labels for " + stream)
        for kind, name in (("begin", begin), ("pass", passed), ("fail", failed)):
            if name not in symbols:
                raise RuntimeError("Missing checked stream ELF symbol: " + name)
            pc = symbols[name]
            if pc in markers or pc == symbols["tohost"]:
                raise RuntimeError("Checked marker PCs must be distinct: " + name)
            markers[pc] = kind, begin, stream
    return markers


def _trace(log, markers, tohost, report):
    active = None
    hits, streams = report["injection_hits"], report["stream_hits"]
    for _, begin, stream in markers.values():
        hits[begin] = streams[stream] = 0
    with log.open(encoding="utf-8", errors="replace") as trace:
        for index, line in enumerate(trace, 1):
            if "***FAILED***" in line or "*** FAILED ***" in line:
                raise RuntimeError("Spike reports failure at line {}".format(index))
            if active and _TRAP.match(line):
                raise RuntimeError("Unexpected trap inside {} at line {}".format(active, index))
            commit = _COMMIT.match(line)
            if not commit:
                continue
            pc = int(commit.group(1), 16)
            if pc in markers:
                kind, begin, stream = markers[pc]
                if kind == "fail":
                    raise RuntimeError("Checked fail marker for {} at line {}".format(begin, index))
                if not re.match(r"^core\s+0:\s+3\s+", line):
                    raise RuntimeError("Checked marker outside M-mode at line {}".format(index))
                if kind == "begin":
                    if active:
                        raise RuntimeError("Nested checked begin at line {}".format(index))
                    active, start = begin, index
                    report["program_pass"] = False
                else:
                    if active != begin:
                        raise RuntimeError("Checked pass without matching begin at line {}".format(index))
                    hits[begin] += 1
                    streams[stream] += 1
                    report["intervals"].append({"injection": begin, "stream": stream,
                                                "begin_line": start, "pass_line": index})
                    active = None
            for write in _WRITE.finditer(line):
                if int(write.group(1), 16) != tohost:
                    continue
                value = int(write.group(2), 16)
                if value and (active or value != 1):
                    raise RuntimeError("Unexpected tohost value 0x{:x} at line {}".format(value, index))
                if value == 1:
                    report["program_pass"] = True
    if active:
        raise RuntimeError("Checked begin {} has no successful return".format(active))
    report["skipped_injections"] = [name for name, count in hits.items() if not count]
    if not report["program_pass"]:
        raise RuntimeError("No normal DV tohost pass after checked streams")


def validate_spike(log, elf, assembly, minimum_hits=0, required_stream=None):
    """Count completed visits, optionally requiring hits of one named class.

    Random branches can skip entire blocks. No trap inside an executed block
    is expected, and no exemption is granted to the caller's ISS trap checks.
    """
    if type(minimum_hits) is not int or minimum_hits < 0:
        raise RuntimeError("min_checked_hits must be a non-negative integer")
    if required_stream is not None:
        if not isinstance(required_stream, str) or not re.fullmatch(_SYMBOL, required_stream):
            raise RuntimeError("Invalid required checked stream")
        minimum_hits = max(1, minimum_hits)
    log = Path(log)
    artifact = log.with_suffix(".checked-validation.json")
    try:
        text = Path(assembly).read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""  # Direct input tests need not produce a generator .S.
    except (OSError, UnicodeError) as exc:
        raise RuntimeError("Cannot inspect checked assembly: {}".format(exc)) from exc
    marked = "DV_CHECKED" in text and _DECLARATION.search(text)
    if not marked and not minimum_hits:
        return {}

    report = {"assembly": str(assembly), "elf": str(elf), "log": str(log),
              "status": "failed", "stream_hits": {}, "injection_hits": {},
              "skipped_injections": [], "intervals": [], "program_pass": False,
              "required_stream": required_stream, "minimum_hits": minimum_hits}
    try:
        if not marked:
            raise RuntimeError("No DV_CHECKED injections generated")
        symbols = _nm_symbols(elf)
        markers = _markers(text, symbols)
        _trace(log, markers, symbols["tohost"], report)
        total = sum(report["stream_hits"].values())
        actual = report["stream_hits"].get(required_stream, 0) if required_stream else total
        if actual < minimum_hits:
            raise RuntimeError("Only {} {} hits; minimum is {}".format(
                actual, required_stream or "checked stream", minimum_hits))
        report["status"] = ("not_reached" if not total else
                            "passed_partial" if report["skipped_injections"] else "passed")
        return report
    except (OSError, ValueError, RuntimeError) as exc:
        report["error"] = str(exc)
        raise RuntimeError("Checked stream validation failed: {}".format(exc)) from exc
    finally:
        try:
            artifact.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        except OSError as exc:
            raise RuntimeError("Cannot write checked validation: {}".format(exc)) from exc
