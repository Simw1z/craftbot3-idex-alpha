# Craftbot 3 IDEX Alpha build

**Work in progress. This cannot print yet, and it is not a flash-and-go image.**

This is a starting kit for running Klipper on a Craftbot 3 (Pr3Dator v4.x mainboard, ATSAM3X8E).
It grew out of a working Klipper conversion of the Craftbot **Flow IDEX**, which has a different
mainboard and a different screen. Nobody has tested this kit on a real Craftbot 3 yet.

**[Read the guide](https://simw1z.github.io/craftbot3-idex-alpha/GUIDE.html)** and follow it in order. (It is also in the download, as `GUIDE.html`.)

**[Download the package](https://github.com/Simw1z/craftbot3-idex-alpha/releases)** (`craftbot3-idex-alpha.zip`)

Do you own a Craftbot 3? Steps 1 and 2 of the guide are safe and help most. Post your photos and results under
[Issues](https://github.com/Simw1z/craftbot3-idex-alpha/issues). Everything posted there is public.

- Do not erase or flash anything before step 3 of the guide (your way back to the stock firmware).
- The Craftbot 3 does not move like the Flow: its X motors also turn when the gantry moves in Y. The draft uses Klipper's
  `hybrid_corexy` type for that since alpha 2 (alpha 1 wrongly said `cartesian`).
- Never use the files in `reference/` on a Craftbot 3. They are for reading only.
- `REPLACE_ME` in a settings file means that nobody knows that value yet. Do not guess it.

| Folder | What is in it |
| --- | --- |
| `firmware/` | Standard Klipper for the ATSAM3X8E over USB, and its build settings |
| `tools/` | Read-only USB check (Windows), flash tools for Windows and Linux |
| `config/` | Connect test, switch finder, draft printer.cfg, two-head macros |
| `PINS.csv` | Worksheet for the pin map, which is the main thing still missing |
| `reference/` | Settings of the Flow IDEX and pins of a Craftbot XL, for comparison |

A private project, not made, checked or supported by Craftbot. No warranty: you use it at your own risk.
Licences: see `NOTICE.txt`.
