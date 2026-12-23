#!/bin/bash
# Craftbot 3 IDEX Alpha: writes Klipper to a Pr3Dator v4.x board (ATSAM3X8E).
# Needs bossac:  sudo apt install bossa-cli
# Erase the board with the ERASE button first (guide, step 4).
set -eu
stop() { echo "STOPPED: $*" >&2; exit 1; }
image="$(cd "$(dirname "$0")/../firmware" && pwd)/klipper-craftbot3-sam3x8e.bin"
echo "4d9a95345a31b1a499cdb1ad41f32fd368795f97161f86d1d40cd53ce754b3fb  $image" | sha256sum -c --quiet || stop "The firmware file is damaged."
command -v bossac >/dev/null || stop "bossac is missing: sudo apt install bossa-cli"
echo "ALPHA: the printer cannot print afterwards, and its touch screen stops working."
read -rp "Have you already put the stock firmware back once with CraftPrint? Type YES: " a
[ "$a" = YES ] || stop "Nothing was done. Do that first: it is your way back."
read -rp "Are the BED plug and both head cables unplugged from the mainboard? Type YES: " a
[ "$a" = YES ] || stop "Nothing was done. Switch off and unplug them first."
ports=()
for t in "${SYS_TTY:-/sys/class/tty}"/ttyACM*; do
  [ -e "$t" ] || continue
  d="$(readlink -f "$t/device")/.."
  if [ "$(cat "$d/idVendor" 2>/dev/null):$(cat "$d/idProduct" 2>/dev/null)" = 03eb:6124 ]; then ports+=("$(basename "$t")"); fi
done
[ ${#ports[@]} -gt 0 ] || stop "The chip loader was not found. Erase the board first."
[ ${#ports[@]} -eq 1 ] || stop "More than one loader was found. Connect only the Craftbot 3."
info="$(bossac -p "${ports[0]}" -U -i 2>&1)" || stop "The chip did not answer: $info"
echo "$info"
grep -q "ATSAM3X8" <<<"$info" || stop "This is not an ATSAM3X8E. Nothing was written."
read -rp "The chip is right. Write Klipper now? Type YES: " a
[ "$a" = YES ] || stop "Nothing was written."
bossac -p "${ports[0]}" -U -e -w -v -b -R "$image"
echo "DONE. Switch the printer off, wait 10 seconds and switch it on again."
