#!/usr/bin/env python3
"""Offline test for scripts/minidump-stack.py against a minidump built here.

The dump has one module (game.dll at 0x10000, 0x1000 bytes), one thread (0x224) whose
stack holds a pointer into it, and an access violation writing 0x68ac0000 at an address
outside every module, as the Eiyuden Chronicle crash in docs/GAME-CRASHES.md had.
"""
import importlib.util
import io
from pathlib import Path
import struct
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("bridgeplay_minidump_stack", HERE.parent / "minidump-stack.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def build_dump():
    body = bytearray()
    base = 32 + 3 * 12  # header, then a directory of three streams

    def put(chunk):
        rva = base + len(body)
        body.extend(chunk)
        return rva

    name = "C:\\game\\game.dll".encode("utf-16le")
    name_rva = put(struct.pack("<I", len(name)) + name)
    module_entry = struct.pack("<QIIII", 0x10000, 0x1000, 0, 0, name_rva).ljust(108, b"\0")
    modules_rva = put(struct.pack("<I", 1) + module_entry)

    stack = struct.pack("<QQ", 0x1234, 0x10010)
    stack_rva = put(stack)
    regs = [0] * 17
    regs[4], regs[16] = 0x68abe5d8, 0x10020  # rsp, rip
    context_rva = put(bytes(0x78) + struct.pack("<17Q", *regs) + bytes(0x100))
    thread = struct.pack("<IIIIQQIIII", 0x224, 0, 0, 0, 0x63ed0000, 0x68abe5d0, len(stack), stack_rva,
                         0x4d0, context_rva)
    threads_rva = put(struct.pack("<I", 1) + thread)

    params = [1, 0x68ac0000] + [0] * 13
    exception_rva = put(struct.pack("<IIIIQQII", 0x224, 0, 0xC0000005, 0, 0, 0x7ff81b74dee8, 2, 0)
                        + struct.pack("<15Q", *params))

    header = struct.pack("<4sIIIIIQ", b"MDMP", 0xA793, 3, 32, 0, 0, 0)
    directory = b"".join(struct.pack("<III", kind, 0, rva) for kind, rva in
                         ((4, modules_rva), (3, threads_rva), (6, exception_rva)))
    return header + directory + bytes(body)


class MinidumpStackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dump = Path(self.tmp.name) / "crash.dmp"
        self.dump.write_bytes(build_dump())

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse(self):
        modules, exception, threads = module.parse(self.dump.read_bytes())
        self.assertEqual(modules, [(0x10000, 0x11000, "game.dll")])
        self.assertEqual((exception["tid"], exception["params"]), (0x224, [1, 0x68ac0000]))
        self.assertEqual([t["tid"] for t in threads], [0x224])
        self.assertEqual(threads[0]["regs"]["rip"], 0x10020)

    def test_report_names_the_fault_and_the_stack(self):
        out = io.StringIO()
        module.report(self.dump, out=out)
        text = out.getvalue()
        self.assertIn("exception 0xc0000005 in thread 0x224 at 0x7ff81b74dee8 (outside every module), "
                      "write of 0x68ac0000", text)
        self.assertIn("rip 0x10020 game.dll+0x20", text)
        self.assertIn("0x68abe5d8: 0x10010 game.dll+0x10", text)
        self.assertNotIn("0x1234", text)

    def test_not_a_minidump(self):
        with self.assertRaises(ValueError):
            module.parse(b"PK\3\4")


if __name__ == "__main__":
    unittest.main()
