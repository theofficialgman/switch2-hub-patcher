#!/usr/bin/env python3
"""macOS libusb tool for VIA VL817 shared-SPI VL103 PD firmware (info, dump, write).

Implements the exact USB vendor control transfers from fwupd's plugins/vli/
(fu-vli-usbhub-device.c + fu-vli-device.c + fu-vli-usbhub-pd-device.c + vli.quirk).
"""
import argparse
import ctypes
import ctypes.util
import hashlib
import os
import sys
import time

VID_VIA = 0x2109
PID_VL817_USB3 = 0x0817
VL103_OFFSET = 0x20000
VL103_SIZE = 0x8000  # 32 KiB
SECTOR_SIZE = 0x1000
TXSIZE = 0x20        # 32 bytes per control transfer (matches FU_VLI_DEVICE_TXSIZE)
TIMEOUT_MS = 3000

STOCK_VL103_SHA256 = "3763c9f3ed64316dc2faeb94dfe14dfb18da4fb1589298740a27979f3737cff3"
PATCHED_VL103_SHA256 = "6f14d6976c77ba4ef0fb6e26862d8ce5e3e9a7a39b120a5fcb1f032103db0822"


def _load_libusb() -> ctypes.CDLL:
    candidates = [
        "/opt/homebrew/lib/libusb-1.0.dylib",
        "/usr/local/lib/libusb-1.0.dylib",
    ]
    found = ctypes.util.find_library("usb-1.0")
    if found:
        candidates.append(found)
    for path in candidates:
        if os.path.exists(path) or path == found:
            try:
                return ctypes.CDLL(path)
            except OSError:
                continue
    raise RuntimeError("Could not load libusb-1.0.dylib (install with: brew install libusb)")


class VliUsbHub:
    def __init__(self, vid=VID_VIA, pid=PID_VL817_USB3):
        self.lib = _load_libusb()
        self.lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        self.lib.libusb_init.restype = ctypes.c_int
        self.lib.libusb_open_device_with_vid_pid.argtypes = [
            ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16
        ]
        self.lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
        self.lib.libusb_control_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
            ctypes.c_uint16, ctypes.c_uint16, ctypes.c_void_p,
            ctypes.c_uint16, ctypes.c_uint,
        ]
        self.lib.libusb_control_transfer.restype = ctypes.c_int
        self.lib.libusb_close.argtypes = [ctypes.c_void_p]
        self.lib.libusb_exit.argtypes = [ctypes.c_void_p]
        self.lib.libusb_error_name.argtypes = [ctypes.c_int]
        self.lib.libusb_error_name.restype = ctypes.c_char_p

        self.ctx = ctypes.c_void_p()
        rc = self.lib.libusb_init(ctypes.byref(self.ctx))
        if rc != 0:
            raise RuntimeError(f"libusb_init failed: {rc}")
        self.handle = self.lib.libusb_open_device_with_vid_pid(self.ctx, vid, pid)
        if not self.handle:
            self.lib.libusb_exit(self.ctx)
            raise RuntimeError(f"Could not open USB device {vid:04x}:{pid:04x}")

    def close(self):
        if self.handle:
            self.lib.libusb_close(self.handle)
            self.handle = None
        if self.ctx:
            self.lib.libusb_exit(self.ctx)
            self.ctx = None

    def _ctrl_in(self, req, val, idx, length):
        buf = (ctypes.c_uint8 * length)()
        rc = self.lib.libusb_control_transfer(
            self.handle, 0xC0, req, val, idx, buf, length, TIMEOUT_MS
        )
        if rc < 0:
            err = self.lib.libusb_error_name(rc).decode()
            raise OSError(f"ctrl_in req=0x{req:02x} val=0x{val:04x} idx=0x{idx:04x}: {rc} ({err})")
        return bytes(buf[:rc])

    def _ctrl_out(self, req, val, idx, data=b""):
        length = len(data)
        buf = (ctypes.c_uint8 * length)(*data) if length else None
        rc = self.lib.libusb_control_transfer(
            self.handle, 0x40, req, val, idx, buf, length, TIMEOUT_MS
        )
        if rc < 0:
            err = self.lib.libusb_error_name(rc).decode()
            raise OSError(f"ctrl_out req=0x{req:02x} val=0x{val:04x} idx=0x{idx:04x}: {rc} ({err})")
        return rc

    def read_reg(self, addr):
        return self._ctrl_in(addr >> 8, addr & 0xFF, 0, 1)[0]

    def spi_read_status(self, cmd=0x05):
        return self._ctrl_in(0xC1, cmd, 0, 1)[0]

    def spi_write_enable(self, cmd=0x06):
        self._ctrl_out(0xD1, cmd, 0)

    def spi_write_status(self, status, cmd=0x01):
        self._ctrl_out(0xD1, cmd, 0, bytes([status]))
        time.sleep(0.1)  # Fix_For_GD_&_EN_SPI_Flash (matches fwupd)

    def spi_wait_finish(self, timeout_s=10.0):
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            sr = self.spi_read_status()
            if (sr & 0x01) == 0:
                return sr
            time.sleep(0.05)
        raise TimeoutError(f"SPI busy timeout (last SR=0x{sr:02x})")

    def spi_sector_erase(self, addr, cmd=0x20):
        val = ((addr >> 8) & 0xFF00) | cmd
        idx = ((addr << 8) & 0xFF00) | ((addr >> 8) & 0x00FF)
        self._ctrl_out(0xD4, val, idx)

    def spi_read_chunk(self, addr, length, cmd=0x03):
        val = ((addr >> 8) & 0xFF00) | cmd
        idx = ((addr << 8) & 0xFF00) | ((addr >> 8) & 0x00FF)
        data = self._ctrl_in(0xC4, val, idx, length)
        if len(data) != length:
            raise OSError(f"short SPI read @0x{addr:06x}: got {len(data)}, expected {length}")
        return data

    def spi_write_chunk(self, addr, data, cmd=0x02):
        val = ((addr >> 8) & 0xFF00) | cmd
        idx = ((addr << 8) & 0xFF00) | ((addr >> 8) & 0x00FF)
        self._ctrl_out(0xD4, val, idx, data)
        time.sleep(0.001)  # matches fwupd patch for PUYA flash

    def spi_read(self, addr, total_len):
        out = bytearray()
        off = 0
        while off < total_len:
            n = min(TXSIZE, total_len - off)
            out += self.spi_read_chunk(addr + off, n)
            off += n
        return bytes(out)

    def spi_erase_sector_verified(self, addr):
        self.spi_write_enable()
        self.spi_write_status(0x00)
        self.spi_write_enable()
        self.spi_sector_erase(addr)
        self.spi_wait_finish()
        blank = self.spi_read(addr, SECTOR_SIZE)
        if blank != b"\xff" * SECTOR_SIZE:
            bad_off = next(i for i, b in enumerate(blank) if b != 0xFF)
            raise OSError(f"sector erase verify failed @0x{addr + bad_off:06x} (got 0x{blank[bad_off]:02x})")

    def spi_write_block_verified(self, addr, chunk):
        assert len(chunk) <= TXSIZE
        self.spi_write_enable()
        self.spi_write_chunk(addr, chunk)
        self.spi_wait_finish()
        rb = self.spi_read_chunk(addr, len(chunk))
        if rb != chunk:
            raise OSError(f"write verify mismatch @0x{addr:06x}")

    def spi_write_image(self, offset, image: bytes):
        if len(image) % SECTOR_SIZE != 0:
            raise ValueError(f"image size 0x{len(image):x} is not sector-aligned")
        print(f"Erasing {len(image) // SECTOR_SIZE} sectors @0x{offset:x}..0x{offset + len(image):x}...", flush=True)
        for sec in range(offset, offset + len(image), SECTOR_SIZE):
            self.spi_erase_sector_verified(sec)
            print(f"  erased + blank-verified 0x{sec:06x}", flush=True)

        # Write chunks 1..N-1 first, then chunk 0 last (exact fwupd fu_vli_device_spi_write order)
        print(f"Writing {len(image)} bytes in {TXSIZE}-byte blocks (chunk 0 last)...", flush=True)
        chunks = [(off, image[off:off + TXSIZE]) for off in range(0, len(image), TXSIZE)]
        for off, data in chunks[1:]:
            self.spi_write_block_verified(offset + off, data)
        off0, data0 = chunks[0]
        self.spi_write_block_verified(offset + off0, data0)

        print("Full readback verification...", flush=True)
        rb = self.spi_read(offset, len(image))
        if rb != image:
            raise OSError("FULL READBACK MISMATCH!")
        return hashlib.sha256(rb).hexdigest()


def main():
    ap = argparse.ArgumentParser(description="macOS libusb VIA VL817/VL103 SPI tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    d = sub.add_parser("dump")
    d.add_argument("out", help="Output .bin path")
    d.add_argument("--offset", type=lambda x: int(x, 0), default=VL103_OFFSET)
    d.add_argument("--size", type=lambda x: int(x, 0), default=VL103_SIZE)
    w = sub.add_parser("write")
    w.add_argument("image", help="Input 32 KiB .bin path")
    w.add_argument("--offset", type=lambda x: int(x, 0), default=VL103_OFFSET)
    args = ap.parse_args()

    dev = VliUsbHub()
    try:
        chipid1 = dev.read_reg(0xF88E)
        chipid2 = dev.read_reg(0xF88F)
        chipver = dev.read_reg(0xF88C)
        spi_sr = dev.spi_read_status()
        print(f"VL817 regs: chipid={chipid2:02x}{chipid1:02x} (expect 3538=VL817), chipver=0x{chipver:02x}, SPI_SR=0x{spi_sr:02x}")
        if (chipid2, chipid1) != (0x35, 0x38):
            sys.exit(f"Refusing to operate on non-VL817 chipid {chipid2:02x}{chipid1:02x}")

        if args.cmd == "info":
            hdr_new = dev.spi_read(0x20000 + 0x1003, 16)
            print(f"PD header @0x21003: {hdr_new.hex()}")
        elif args.cmd == "dump":
            data1 = dev.spi_read(args.offset, args.size)
            data2 = dev.spi_read(args.offset, args.size)
            if data1 != data2:
                sys.exit("ERROR: Two consecutive SPI reads differed! Aborting.")
            sha = hashlib.sha256(data1).hexdigest()
            with open(args.out, "wb") as f:
                f.write(data1)
            print(f"Wrote {len(data1)} bytes to {args.out}, SHA-256: {sha}")
        elif args.cmd == "write":
            image = open(args.image, "rb").read()
            if len(image) != VL103_SIZE:
                sys.exit(f"Refusing to write {len(image)} bytes (expected {VL103_SIZE})")
            want_sha = hashlib.sha256(image).hexdigest()
            got_sha = dev.spi_write_image(args.offset, image)
            print(f"VERIFIED OK! Written & read back SHA-256: {got_sha}")
            assert got_sha == want_sha
            if got_sha == PATCHED_VL103_SHA256:
                print("Matches README patched VL103 hash.")
            elif got_sha == STOCK_VL103_SHA256:
                print("Matches README stock VL103 hash.")
            print("Unplug and replug the hub to boot the new VL103 firmware.")
    finally:
        dev.close()


if __name__ == "__main__":
    main()
