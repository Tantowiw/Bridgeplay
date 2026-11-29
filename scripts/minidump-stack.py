#!/usr/bin/env python3
"""Show where a game crashed, from the crash.dmp a game's crash handler wrote under Wine.

Unity writes one to <prefix>/drive_c/users/steamuser/AppData/Local/Temp/<company>/<game>/
Crashes/Crash_<time>/crash.dmp; other engines and Wine's own crash handler write the same format.

  scripts/minidump-stack.py crash.dmp [--thread TID] [--all-threads]

Prints the exception (code, faulting address, the address read or written), every thread
with its TEB, stack and instruction pointer, and, for the faulting thread (or --thread), each
stack slot that points into a loaded module. These are candidate return addresses, newest
first: a scan, not an unwound stack, so expect some stale values. The bottom of the stack
(the last lines) names the thread's start routine, which tells whose thread it is.

An address outside every module (0x7ff8... on Apple Silicon) is in a macOS library; see
docs/GAME-CRASHES.md for how to name it.
"""
import argparse
import struct
import sys
from pathlib import Path

THREAD_LIST, MODULE_LIST, EXCEPTION = 3, 4, 6
ACCESS = {0: "read", 1: "write", 8: "execute"}
# AMD64 CONTEXT: Rax..R15 then Rip, from offset 0x78
REGS = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
        "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15", "rip"]


def parse(data):
    if data[:4] != b"MDMP":
        raise ValueError("not a minidump (no MDMP signature)")
    _, _, count, directory = struct.unpack_from("<IIII", data, 0)
    streams = {}
    for i in range(count):
        kind, _, rva = struct.unpack_from("<III", data, directory + 12 * i)
        streams.setdefault(kind, []).append(rva)

    def utf16(rva):
        n = struct.unpack_from("<I", data, rva)[0]
        return data[rva + 4:rva + 4 + n].decode("utf-16le", "replace")

    modules = []
    for rva in streams.get(MODULE_LIST, []):
        for i in range(struct.unpack_from("<I", data, rva)[0]):
            entry = rva + 4 + 108 * i
            base, size = struct.unpack_from("<QI", data, entry)
            name = utf16(struct.unpack_from("<I", data, entry + 20)[0])
            modules.append((base, base + size, name.replace("/", "\\").split("\\")[-1]))

    exception = None
    for rva in streams.get(EXCEPTION, []):
        tid = struct.unpack_from("<I", data, rva)[0]
        code, _, _, address, nparams = struct.unpack_from("<IIQQI", data, rva + 8)
        params = struct.unpack_from("<15Q", data, rva + 40)[:min(nparams, 15)]
        exception = {"tid": tid, "code": code, "address": address, "params": list(params)}

    threads = []
    for rva in streams.get(THREAD_LIST, []):
        for i in range(struct.unpack_from("<I", data, rva)[0]):
            tid, _, _, _, teb, start, size, mem_rva, _, ctx_rva = struct.unpack_from(
                "<IIIIQQIIII", data, rva + 4 + 48 * i)
            regs = dict(zip(REGS, struct.unpack_from("<17Q", data, ctx_rva + 0x78)))
            threads.append({"tid": tid, "teb": teb, "stack": (start, size),
                            "stack_bytes": data[mem_rva:mem_rva + size], "regs": regs})
    return modules, exception, threads


def where(modules, address):
    for base, end, name in modules:
        if base <= address < end:
            return f"{name}+{address - base:#x}"
    return None


def stack_hits(modules, thread):
    start, _ = thread["stack"]
    raw = thread["stack_bytes"]
    for off in range(0, len(raw) - 7, 8):
        value = struct.unpack_from("<Q", raw, off)[0]
        name = where(modules, value)
        if name:
            yield start + off, value, name


def report(path, tid=None, all_threads=False, out=sys.stdout):
    modules, exception, threads = parse(Path(path).read_bytes())
    if exception:
        e = exception
        line = f"exception {e['code']:#010x} in thread {e['tid']:#x} at {e['address']:#x}"
        line += f" ({where(modules, e['address']) or 'outside every module'})"
        if e["code"] == 0xC0000005 and len(e["params"]) >= 2:
            line += f", {ACCESS.get(e['params'][0], e['params'][0])} of {e['params'][1]:#x}"
        print(line, file=out)
        if tid is None:
            tid = e["tid"]
    print(f"{len(threads)} threads:", file=out)
    for t in threads:
        start, size = t["stack"]
        rip = t["regs"]["rip"]
        print(f"  {t['tid']:#06x} teb {t['teb']:#x} stack {start:#x}+{size:#x}"
              f" rip {rip:#x} {where(modules, rip) or ''}", file=out)
    for t in threads:
        if not (all_threads or t["tid"] == tid):
            continue
        print(f"\nthread {t['tid']:#x} registers:", file=out)
        print("  " + " ".join(f"{k}={v:#x}" for k, v in t["regs"].items()), file=out)
        print(f"thread {t['tid']:#x} stack slots pointing into modules (newest first, the thread start last):", file=out)
        for slot, value, name in stack_hits(modules, t):
            print(f"  {slot:#x}: {value:#x} {name}", file=out)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("dump")
    p.add_argument("--thread", type=lambda s: int(s, 16), help="thread id in hex (default: the faulting one)")
    p.add_argument("--all-threads", action="store_true")
    a = p.parse_args()
    try:
        report(a.dump, a.thread, a.all_threads)
    except (OSError, ValueError, struct.error) as e:
        sys.exit(f"minidump-stack: {a.dump}: {e}")


if __name__ == "__main__":
    main()
