# switch2-hub-patcher

Offline patcher that turns one specific USB-C hub, the **Cable Matters 201431-BLK**,
into a working **Nintendo Switch 2 and Switch 1 dock**: TV mode on both consoles, faster
docking, correct **HDR colours** on the HDMI and DisplayPort outputs, and 1440p60 on
high-refresh monitors.

It takes firmware dumps **you made from your own hub**, applies small hash-checked
patches and writes new images. It never talks to hardware and contains no vendor
firmware. Background and the full story: <https://blog.nozomi.space/posts/sw2_dock/>.

> **Warning.** Flashing modified firmware can brick the hub. This was tested on one
> hub, with one firmware version of each chip, and with a Switch 1 and a Switch 2
> both on system 23.0.1. You use it at your own risk.

## What it does

### VIA VL103 (USB-PD controller)

| Patch | Effect |
|---|---|
| Nintendo SVID, modes and vendor-message replies; the official Switch 2 dock's PD 3.0 identity; replies to Nintendo's version queries | Switch 2 enters **TV mode** and docks without the ~3 s pause |
| Switch 1 dock personality for PD 2.0 partners, modelled on the official dock's firmware: its identity (as power source only), SVIDs, DP pin assignments in the receptacle field, and its Nintendo command set including the firmware-version queries. With a charger, port A starts as power source, like the official dock | Switch 1 **TV mode** in HOS and under Linux on the Switch 1; the Switch 2 keeps working |
| The hub asks a PD 3.0 device for its identity first: only a Nintendo console (VID 057E) gets the Switch 2 dock identity; other PD 3.0 devices see the stock VIA identity (VID 2109, PID 0103). PD 2.0 devices are not asked: with a charger they get the Switch 1 dock identity (the Switch 1 can't be asked before it asks the hub); powered by a PD 2.0 device, the hub reports the stock identity | Phones, laptops and other docks see the hub as what it is |
| Power offer: the stock 7 W hub reserve stays on every charger PDO, except that 15 V never drops below min(charger current, 2.6 A); 5 V is the charger's current minus 7 W instead of a fixed 0.9 A | Switch 1 and Switch 2 dock in HOS with the **official Switch 1 power supply** (15 V / 2.6 A passes through) |
| When the Switch 1 toggles the dock's DP signal after waking (Nintendo command 0x1C, off then on), the hub reports HPD low and then high in DP Attention messages, as an official dock's hot-plug does | The Switch 1's **picture comes back after sleep** without replugging |
| When the Switch 2 goes to sleep (Nintendo command 0x23 with argument 1), the hub reports HPD low; on the 3rd 0x20 poll after it, HPD high again. Modelled on a third-party Switch 2 dock's firmware, which switches its video side off on that command | The Switch 2's picture comes back on **every other wake** (see the limits below) |

### Realtek RTD2142 (DisplayPort → HDMI/DP/VGA converter)

| Patch | Effect |
|---|---|
| HDMI output: AVI InfoFrame marked BT.2020 whenever PQ/HLG HDR metadata is present, refreshed on HDR on/off | **HDR colours correct on HDMI** |
| DP output: while PQ/HLG HDR metadata is present, the outgoing stream is labelled BT.2020 (the converter's colorimetry index reads as BT.2020 and its VSC SDP carries BT.2020) | **HDR colours correct on DP** |
| EDID passed to the console: DisplayPort-style EDIDs (digital, ≥ 10 bpc, no HDMI block) gain the HDMI deep-colour blocks (HDMI VSDB with DC_30bit, HDMI Forum VSDB at 600 MHz) | The Switch 2 **offers HDR on the DP output** |
| EDID passed to the console: when the monitor lists 2560×1440 only above 60 Hz, a 2560×1440 @ 60 Hz timing is added (the monitor maker's own, CVT reduced blanking) | The Switch 2 offers **1440p60** on high-refresh monitors |

Both EDID changes are rules, not a fixed EDID: monitors that already declare HDMI deep
colour or 1440p60 are left alone. A Linux PC on the DP output works normally with the
extra HDMI blocks (including its own HDR).

The replies to Nintendo's version queries are copied from the official docks; they are
not versions of anything in this hub, and no feature behind those commands is
implemented. Unknown commands still get the stock firmware's "Not supported" reply.

Tested on hardware: Switch 2 TV mode, HDR (HDMI and DP), 1440p60/120, wake from sleep
(every other wake); Switch 1 TV mode
in HOS and Linux, including wake from sleep, with a 15 V / 3 A charger and with the official Switch 1 power supply;
a Linux PC on the HDMI and DP outputs, including HDR on DP. The VGA output was not
tested with the patched firmware.

## Limits and findings

- **Switch 1: connect the hub's charger before the console.** Port A only starts as a
  power source (like the official dock) once the charger has finished negotiating;
  without a charger the console powers the hub and gets the generic DisplayPort path
  (no TV mode).
- **Power the consoles need at 15 V, as offered by the hub:** the Switch 1 needs at
  least **2.6 A** (2.5 A gives "use the official charger"); the Switch 2 docks even at
  1.8 A. Below 2.6 A the hub passes the charger's own 15 V current through unreduced.
- **The Nintendo identity is required.** With the stock VIA identity (VID 2109,
  PID 0103) neither console tries to dock, which is why the hub asks PD 3.0 devices for
  their identity first instead of reporting a Nintendo dock to everyone.
- **Switch 2: picture after sleep on every other wake.** Wakes alternate between no
  signal and a picture (black, picture, black, picture, ...); after a black wake,
  sleeping and waking again brings the picture back, no replug needed. Without the
  HPD-low report at sleep no wake recovers, and a HPD pulse at wake alone does nothing.
  What the console's quick wake path waits for is still unknown; it needs a record of
  the Nintendo messages around a failed and a working wake.
- **VRR does not work.** The Switch offers it because the hub looks like the official
  dock; **turn VRR off** in the Switch settings.
- **1440p120 HDR is 8-bit on HDMI and not offered on DP.** The cable's four high-speed
  pairs are fixed on the board: two DisplayPort lanes to the RTD2142, two USB 3 pairs to
  the VL817 (there is no lane switch). The console-to-converter link is therefore
  HBR3 × 2, 12.96 Gbit/s. 1440p120 at 10 bits per colour needs 14.5 Gbit/s (even the
  active pixels alone need 13.3), so only 8 bits fit. Over HDMI the console sends 8-bit
  HDR at 120 Hz; over DP it offers HDR only at 60 Hz (10-bit). The difference is most
  likely the downstream port type in the converter's DPCD (HDMI with a 600 MHz limit on
  the HDMI output, DisplayPort on the DP output): changing the EDID's declared bit depth
  made no difference, and the official dock's HDMI output also offers 120 Hz HDR. Use
  HDMI for 120 Hz HDR, or DP at 60 Hz for 10-bit HDR. Four-lane DisplayPort (USB-C pin
  assignment C) was tested: sources use it, but the converter still gets two lanes and
  USB 3 and Ethernet stop working, so the hub stays on pin assignment D.
- **The converter trims the EDID to 256 bytes.** A monitor's DisplayID extension (for
  example 1440p240 timings) never reaches the console. Nothing the hub's two lanes could
  carry is lost.
- **The hub's Ethernet doesn't work in HOS on either console.** It works under Linux,
  also on the Switch 1, and ASIX AX88179 USB adapters on the hub's USB ports work in HOS,
  so the hub's USB path is fine. Its RTL8153 is the original revision (8153A, USB
  bcdDevice 30.00, the `rtl8153a-4` patch under Linux), while the official Switch 2 dock
  uses an RTL8153B; most likely the consoles' driver only supports the 8153B. Not
  confirmed with an external RTL8153A adapter. The hub firmware has no say in this: the
  Ethernet chip carries its own identity and the VL817 hub can't configure it.

## Supported hardware

**Cable Matters 201431-BLK** USB-C multiport adapter with HDMI, DisplayPort and VGA
(VIA VL817 hub + VL103 PD controller, Realtek RTD2142, XTX XT25F16B flash, Realtek
RTL8153 Ethernet). Other models, even from Cable Matters, may use different chips or
firmware. The patcher only accepts these exact stock images and refuses anything else:

| Image | Size | Stock SHA-256 | Patched SHA-256 |
|---|---|---|---|
| VL103 PD firmware 10.48.3.22 | 32 KiB | `3763c9f3ed64316dc2faeb94dfe14dfb18da4fb1589298740a27979f3737cff3` | `6f14d6976c77ba4ef0fb6e26862d8ce5e3e9a7a39b120a5fcb1f032103db0822` |
| RTD2142 flash | 2 MiB | `17eea7286255892698066e0b46085dcb5a42855f9797f067041c2ee45104d802` | `b63076d3dde8e10653d29be1c7eefb2068a5b80d989c546843e41103c038f8b9` |

If your dump has a different hash, your hub has different firmware and these
patches don't apply. Please don't force them.

## Requirements

- Linux, Python ≥ 3.9
- [SDCC](https://sdcc.sourceforge.net/) (`sdas8051`, `sdld`) to assemble the patches
- [fwupd](https://github.com/fwupd/fwupd) with the `vli` plugin, plus the quirk in
  `contrib/via-vl817-vl103.quirk` (binds this hub's generic VIA USB IDs)
- For the RTD2142: an AMD/Intel GPU whose DisplayPort AUX shows up as `/dev/i2c-*`
  (connect the hub to the PC like a monitor hub) and read/write access to that
  device (`i2c` group or the desktop's seat ACL). `contrib/rtkisp.py` does the
  flashing, no flashrom needed (see the note below)

```sh
pip install .            # or run in place: python3 -m switch2_hub_patcher ...
```

## Usage

Keep every dump: they are your way back.

### 1. VL103 (TV mode, Switch 1, power)

```sh
sudo cp contrib/via-vl817-vl103.quirk /var/lib/fwupd/quirks.d/
sudo systemctl restart fwupd
fwupdtool get-devices --plugins vli          # note the VL103 device ID

sudo fwupdtool --plugins vli firmware-dump vl103-stock.bin <VL103-device-id>
switch2-hub-patcher vl103 vl103-stock.bin vl103-patched.bin
sudo fwupdtool --plugins vli --allow-reinstall --prepare --cleanup \
     install-blob vl103-patched.bin <VL103-device-id>
sudo fwupdtool --plugins vli firmware-dump vl103-readback.bin <VL103-device-id>
cmp vl103-patched.bin vl103-readback.bin
```

Unplug and replug the hub (power cycle) afterwards. The VL103's device ID changes
with the USB port; look it up again if fwupdtool can't find it.

fwupd reaches the VL103 through the VL817's USB 3 hub. If the hub's USB 3 side is
missing (for example after experimenting with DisplayPort pin assignment C), connect
the hub through a USB-A port with a USB-C-to-A adapter: USB-A never enters DisplayPort
mode, so USB 3 comes back and the VL103 can be flashed.

### 2. RTD2142 (HDR colours, 1440p60, DP output)

Connect the hub's USB-C cable to the PC, with a monitor on one of the hub's outputs.
Find the AUX I²C bus of the connector that shows the monitor, and make sure it's
the Realtek branch device:

```sh
for c in /sys/class/drm/card*-DP-*; do echo "$c $(cat $c/status) $(ls $c | grep -E '^(i2c|drm_dp_aux)' | tr '\n' ' ')"; done
sudo dd if=/dev/drm_dp_aux3 bs=1 skip=$((0x500)) count=3 status=none | xxd -p   # 00e04c (use that connector's aux)
```

Then, with that connector's I²C bus (here 17):

```sh
contrib/rtkisp.py 17 read rtd2142-stock.bin
contrib/rtkisp.py 17 read rtd2142-stock-2.bin && cmp rtd2142-stock.bin rtd2142-stock-2.bin
switch2-hub-patcher rtd2142 rtd2142-stock.bin rtd2142-patched.bin
contrib/rtkisp.py 17 write rtd2142-patched.bin
```

`rtkisp.py` puts the chip in its ISP (flashing) mode, which halts its firmware: the
monitor stays dark until you unplug and replug the hub. Do that after the reads and
after the write. The write rewrites only the 4 KiB sectors that differ and reads
each one back; it ends with "all sectors verified". If it reports failed sectors,
don't unplug the hub: the chip stays in ISP mode while it has power, so just run the
same command again.

**Why not flashrom.** flashrom's `realtek_mst_i2c_spi` programmer sends each 128-byte
page as one I²C write over DP AUX. On this hub some of those writes fail with
`EPROTO` depending on their data, flashrom aborts in the middle of a block, and the
chip's page buffer is left with a misaligned write pointer, so every later attempt
fails at the same place and the converter no longer boots. `rtkisp.py` uses the same
ISP protocol (and the same write-protect handling) but fills the buffer in 8-byte
writes, realigns the pointer before each sector and verifies everything. If you
still use flashrom (it needs `contrib/flashrom-xt25f16b.patch` for this flash chip),
pass `reset_mcu=0` so a failed write leaves the chip reachable.

**If the converter stops answering** after an interrupted write (the DP connector
stays disconnected): keep a monitor on the hub, start

```sh
until contrib/rtkisp.py 17 probe 2>/dev/null; do sleep 0.02; done
```

and replug the hub a few times. The chip usually answers briefly at power-up before
the broken firmware hangs, and `probe` then holds it in ISP mode. Then
write a known-good image (your stock dump or a patched one) with `rtkisp.py`. A
SOIC-8 clip and an SPI programmer are the last resort.

**Looking at the live state.** `contrib/rtkpeek.py 17` reads the converter's working
state through its firmware debug interface (I²C 0x35) without stopping it, by
default the DP output's colour and HDR registers. It only reads.

### Restoring

Write your own stock dumps back the same way (`install-blob vl103-stock.bin …`,
`contrib/rtkisp.py <bus> write rtd2142-stock.bin`).

### macOS (Apple Silicon)

Both chips can be dumped, patched, flashed, and verified natively on Apple Silicon macOS
without `fwupd` or Linux:

```sh
brew install sdcc libusb
```

- **VL103** (`contrib/vli_macos.py`, libusb vendor SPI via VL817):

```sh
contrib/vli_macos.py info
contrib/vli_macos.py dump vl103-stock.bin
python3 -m switch2_hub_patcher vl103 vl103-stock.bin vl103-patched.bin
contrib/vli_macos.py write vl103-patched.bin
```

- **RTD2142** (`contrib/rtkisp_macos.py`, `IOAVService` DP AUX I²C on `DCPAVServiceProxy`,
  with a monitor connected to the hub):

```sh
contrib/rtkisp_macos.py peek
contrib/rtkisp_macos.py read rtd2142-stock.bin
python3 -m switch2_hub_patcher rtd2142 rtd2142-stock.bin rtd2142-patched.bin
contrib/rtkisp_macos.py write rtd2142-patched.bin --diff-from rtd2142-stock.bin
```

Unplug and replug the hub after `read` and after `write`.

### Checking files

```sh
switch2-hub-patcher identify *.bin
```

## How it is built

Each patch is 8051 assembly (`switch2_hub_patcher/asm/`) plus a Python builder that
checks the exact input hash, the original bytes at every hook and that the patch
space is erased, then fixes the VL103 CRC-16. The VL103 patch is applied as twelve
consecutive steps and the RTD2142 patch as three, the same ones tested on hardware;
every intermediate and final image must match the recorded hash, so a different SDCC
output is caught. Later steps can refine earlier ones: VL103 step 2 lowered the hub's
15 V reserve to 3 W, and step 10 replaces that with the 2.6 A floor described above.

`reverse/` holds the 8051 emulator the tests run the patched code in. The RTD2142 register roles
come from the Realtek RTD2172 tool database, via the research notes of
[doublegate/switch2-hub-patcher](https://github.com/doublegate/switch2-hub-patcher),
checked against this firmware and live on the hardware.

```sh
python3 -m unittest discover -s tests
S2HUB_VL103_DUMP=vl103-stock.bin S2HUB_RTD2142_DUMP=rtd2142-stock.bin \
    python3 -m unittest discover -s tests
```

## License

MIT, see `LICENSE`. This covers the scripts and assembly in this repository only.
Firmware images remain the property of their vendors and are not included.
