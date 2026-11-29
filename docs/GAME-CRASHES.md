# When a game crashes or misbehaves

A way to find out why one game fails and to fix it for that game with a gamefix conf
([GAMEFIXES.md](GAMEFIXES.md)), without changing Bridgeplay. The worked example at the end is
Eiyuden Chronicle: Hundred Heroes, which crashed on D3DMetal and runs on DXMT.

## 1. Collect the logs

| What | Where |
|---|---|
| Launch steps and the outcome | `bridgeplay-run.log` in the game's prefix folder: `<library>/steamapps/compatdata/<appid>/` for a Steam game, `~/Library/Application Support/bridgeplay-games/<id>/` for a game on the My Games page |
| Wine's output | `~/Library/Application Support/bridgeplay/launchers/<appid>/bridgeplay-wine.log` |
| The last launch in short | `bridgeplay-last-launch` and `notproton-backend` in the prefix folder |
| The game's own log | Unity: `pfx/drive_c/users/steamuser/AppData/LocalLow/<company>/<game>/Player.log` (and `Player-prev.log`). Unreal: `AppData/Local/<game>/Saved/Logs/` |
| Crash dumps | Unity: `pfx/drive_c/users/steamuser/AppData/Local/Temp/<company>/<game>/Crashes/Crash_<time>/crash.dmp` |

The Prefixes page › a game › Open Log opens the first two.

## 2. Read the run log

Each launch starts with `=== bridgeplay run <date> ===`. Read the last one:

```sh
L=".../bridgeplay-run.log"
sed -n "$(grep -n '=== bridgeplay run' "$L" | tail -1 | cut -d: -f1),\$p" "$L" \
  | grep -E '^runner:|^graphics: backend=|^sync:|^video:|^gamefix:|=== (exit|session)'
```

- `=== exit summary:` and `=== exit cause:` say how the game ended. `0xc0000005` (exit status
  5) is an access violation, a crash.
- `=== session health:` is `healthy` after a minute without a crash, `failed` for a crash in
  the first minute.
- `gamefix:` lines show which confs were read and which keys applied; `graphics: backend=`
  and `sync: WINEMSYNC=` show what the game ran with.
- Compare with an earlier launch that worked: the same crash every time points to one cause,
  a crash only sometimes points to timing (threads, loading).

## 3. Find where it crashed

1. Wine's line in `bridgeplay-wine.log`:
   `wine: Unhandled page fault on write access to 0000000068AC0000 at address 00007FF81DDF5EE8 (thread 021c)`.
   It names the access (read, write, execute), the address accessed and the instruction.
2. The game's log: Unity prints `Crash!!!` and a stack trace. The lines before it tell what the
   game was doing (loading a scene, starting a video).
3. The dump, for the thread that crashed and whose it is:

   ```sh
   scripts/minidump-stack.py ".../Crashes/Crash_<time>/crash.dmp"
   ```

   It prints the exception, every thread, and the stack slots of the faulting thread that point
   into a loaded module. The last slots are the thread's start routine: `dxgi.dll+0x1f18` means
   the graphics backend started the thread, `UnityPlayer.dll` or `GameAssembly.dll` the game.
4. An instruction address outside every module (`0x7ff8...` on Apple Silicon) is in a macOS
   library, run through Rosetta. The game's log or the dump usually names the library and the
   nearest symbol. Its x86_64 code shows the instruction that failed:

   ```sh
   nm -arch x86_64 -n /usr/lib/system/libsystem_platform.dylib | grep -A1 ' _os_sync_wait_on_address$'
   otool -arch x86_64 -tV /usr/lib/system/libsystem_platform.dylib \
     | awk '/^_os_sync_wait_on_address:/{p=1} p{print} /^_os_sync_wake_by_address_any:/{exit}'
   ```

   The shared cache slides the same way for every library, so take the symbol's address in the
   log (`0x7FF81DDF5E7D` for `os_sync_wait_on_address`), its offset in `nm` (`0x5e7d`), and add
   the difference to the faulting address to find the instruction (`0x5ee8`).

A write to a page-aligned address (`...0000`) is often the end of a stack. When it equals the
`stack` start plus size of the faulting thread in `minidump-stack.py`, the fault is at the
thread's TEB `StackBase`.

## 4. Try one change at a time

Write the change into `~/Library/Application Support/bridgeplay/gamefixes/<appid>.conf` (the
game's id, also for My Games entries) and launch again. One key per launch, so a fix is known
to be the fix. Keep a comment line saying why.

| What the evidence shows | Try |
|---|---|
| A crash in a thread the graphics backend started (`dxgi.dll`, `d3d11.dll`, `libd3dshared`), or rendering errors | `BACKEND=dxmt`, then `BACKEND=dxvk` |
| The game takes an NVIDIA-only path (DLSS, Reflex, a crash in `nvngx.dll` or `nvapi64.dll`) | `NVAPI=0` |
| A crash or hang in a wait or lock (`os_sync_wait_on_address`, `__ulock_wait`, msync lines) | `MSYNC=0` |
| The game stops after probing the CPU, or names AVX | `ROSETTA_ADVERTISE_AVX=1` |
| A publisher launcher fails and the game itself runs | `EXE` and `EXE_FROM` ([GAMEFIXES.md](GAMEFIXES.md#skipping-a-launcher)) |
| A resolution list stuck at the display's size in points (1280×720 on a 1280×832 Mac) | `RETINA=1` |
| No frame rate shown | `PERF_OVERLAY=fps`; Show FPS on the My Games page does the same |

The run log confirms each one (`gamefix: <KEY>=<value> from the user conf`). If none helps,
try the other engine on the Prefixes page, then report it with the logs and the dump.

## 5. Share the fix

A fix that holds for a Steam game goes into `gamefixes/<appid>.conf` in this repo, with the
evidence in a comment: the crash, what was tried, and a test run in `compat/runs/`
([gamefixes/README.md](../gamefixes/README.md)). My Games ids (`5000000000` and up) are local
to one Mac and are never shipped. A crash that is a bug in Wine or a backend goes to an issue
with the dump and the analysis.

## Worked example: Eiyuden Chronicle on D3DMetal

Eiyuden Chronicle: Hundred Heroes (Unity 2021.3, IL2CPP, Direct3D 11), started from My Games
on WineCX 11.17 with D3DMetal, 2026-11-29.

1. **Run log:** `exit status 5 after 44s ... 0xc0000005, an access violation`, and
   `exit cause: wine: Unhandled page fault on write access to 0000000068AC0000 at address 00007FF81DDF5EE8`.
   Three crashes, always writing `0x68AC0000`. Two earlier launches had been healthy.
2. **Player.log:** the crash came right after the first scene loaded (`UnloadTime`), and the
   stack stopped at `0x00007FF81DDF5E7D (libsystem_platform.dylib) os_sync_wait_on_address`.
3. **First guess, `MSYNC=0`:** `os_sync_wait_on_address` is what msync waits with. The run log
   showed `sync: WINEMSYNC=0 from gamefix` and the game crashed the same way, so msync was not
   the cause. The key was removed again.
4. **The instruction:** `0x5ee8 - 0x5e7d` is 0x6b into `os_sync_wait_on_address`. `otool`
   showed `movl %ebx, (%rax)` right after `callq ___error`: storing `errno`. macOS finds
   `errno` through `%gs`; Wine points `%gs` at the Windows TEB while Windows code runs. With
   the TEB in `%gs`, `errno` lands on the TEB's `StackBase`, the first byte past the stack.
5. **The dump:** `minidump-stack.py` showed thread `0x224` with stack `0x68abe5d0+0x1a30`,
   which ends at `0x68ac0000`, the address written. The last slot on its stack was
   `dxgi.dll+0x1f18`: a worker thread of D3DMetal's `dxgi.dll`. That thread was running macOS
   code with the Windows `%gs`, likely after the IL2CPP garbage collector suspended and resumed
   it (not proven).
6. **Fix:** `BACKEND=dxmt`, which runs no D3DMetal thread. The game ran with no crash.
7. **Then:** the resolution list offered only 1280×720 on a 2560×1664 display looking like
   1280×832, so `RETINA=1`; and `PERF_OVERLAY=fps` for the frame rate.

The conf it ended with:

```
# Eiyuden Chronicle crashed on D3DMetal: a dxgi.dll worker thread faults writing errno to its TEB StackBase
# (0x68AC0000) inside os_sync_wait_on_address. MSYNC=0 did not help (2026-11-29).
BACKEND=dxmt
RETINA=1
PERF_OVERLAY=fps
```
