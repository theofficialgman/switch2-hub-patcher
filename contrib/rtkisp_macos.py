#!/usr/bin/env python3
"""macOS IOAVService (Apple Silicon DP AUX I2C) port of contrib/rtkisp.py (peek, probe, read, write).

Uses Apple's IOKit IOAVServiceReadI2C / IOAVServiceWriteI2C on the external
DCPAVServiceProxy whose RTD2142 answers at I2C 0x4A / 0x35.
"""
import argparse
import ctypes
import hashlib
import sys
import time

ADDR_ISP = 0x4A
ADDR_DBG = 0x35
MCU_MODE, DATA_PORT = 0x6F, 0x70
SECTOR = 0x1000
CHUNK = 128
FLASH_ID = bytes.fromhex("0b4015")  # XTX XT25F16B, 2 MiB
FLASH_SIZE = 0x200000
STOCK_RTD2142_SHA256 = "17eea7286255892698066e0b46085dcb5a42855f9797f067041c2ee45104d802"
PATCHED_RTD2142_SHA256 = "b63076d3dde8e10653d29be1c7eefb2068a5b80d989c546843e41103c038f8b9"


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


class IOAVServiceI2C:
    def __init__(self, target_reg_id=None):
        self.iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.iokit.IOServiceMatching.argtypes = [ctypes.c_char_p]
        self.iokit.IOServiceMatching.restype = ctypes.c_void_p
        self.iokit.IOServiceGetMatchingServices.argtypes = [
            ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)
        ]
        self.iokit.IOServiceGetMatchingServices.restype = ctypes.c_int32
        self.iokit.IOIteratorNext.argtypes = [ctypes.c_uint32]
        self.iokit.IOIteratorNext.restype = ctypes.c_uint32
        self.iokit.IORegistryEntryGetRegistryEntryID.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64)
        ]
        self.iokit.IORegistryEntryGetRegistryEntryID.restype = ctypes.c_int32
        self.iokit.IOAVServiceCreateWithService.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOAVServiceCreateWithService.restype = ctypes.c_void_p
        self.iokit.IOAVServiceReadI2C.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32
        ]
        self.iokit.IOAVServiceReadI2C.restype = ctypes.c_int32
        self.iokit.IOAVServiceWriteI2C.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32
        ]
        self.iokit.IOAVServiceWriteI2C.restype = ctypes.c_int32
        self.iokit.IOObjectRelease.argtypes = [ctypes.c_uint32]
        self.cf.CFRelease.argtypes = [ctypes.c_void_p]

        self.av = None
        self.reg_id = None
        it = ctypes.c_uint32(0)
        self.iokit.IOServiceGetMatchingServices(
            0, self.iokit.IOServiceMatching(b"DCPAVServiceProxy"), ctypes.byref(it)
        )
        try:
            while True:
                svc = self.iokit.IOIteratorNext(it)
                if not svc:
                    break
                rid = ctypes.c_uint64(0)
                self.iokit.IORegistryEntryGetRegistryEntryID(svc, ctypes.byref(rid))
                av = self.iokit.IOAVServiceCreateWithService(None, svc)
                self.iokit.IOObjectRelease(svc)
                if not av:
                    continue
                if target_reg_id is not None and rid.value != target_reg_id:
                    self.cf.CFRelease(av)
                    continue
                b = (ctypes.c_uint8 * 1)()
                kr = self.iokit.IOAVServiceReadI2C(av, ADDR_ISP, MCU_MODE, b, 1)
                if kr == 0:
                    self.av = av
                    self.reg_id = rid.value
                    break
                self.cf.CFRelease(av)
        finally:
            self.iokit.IOObjectRelease(it)

        if not self.av:
            raise RuntimeError("No DCPAVServiceProxy answered on I2C 0x4A reg 0x6F")

    def close(self):
        if self.av:
            self.cf.CFRelease(self.av)
            self.av = None

    def wr_reg(self, addr, reg, data: bytes):
        buf = (ctypes.c_uint8 * len(data))(*data)
        kr = self.iokit.IOAVServiceWriteI2C(self.av, addr, reg, buf, len(data))
        if kr != 0:
            raise OSError(f"IOAVServiceWriteI2C(0x{addr:02x}, 0x{reg:02x}, len={len(data)}) -> {kr & 0xffffffff:#x}")

    def rd_reg(self, addr, reg, length=1) -> bytes:
        buf = (ctypes.c_uint8 * length)()
        kr = self.iokit.IOAVServiceReadI2C(self.av, addr, reg, buf, length)
        if kr != 0:
            raise OSError(f"IOAVServiceReadI2C(0x{addr:02x}, 0x{reg:02x}, len={length}) -> {kr & 0xffffffff:#x}")
        return bytes(buf)


class RtdIspMac:
    def __init__(self, bus: IOAVServiceI2C):
        self.bus = bus

    def wr(self, reg, val):
        self.bus.wr_reg(ADDR_ISP, reg, bytes([val]))

    def rd(self, reg):
        return self.bus.rd_reg(ADDR_ISP, reg, 1)[0]

    def wait(self, reg, mask, target, tries=1000):
        v = None
        for _ in range(tries):
            v = self.rd(reg)
            if v & mask == target:
                return v
        raise TimeoutError(f"reg {reg:02x} & {mask:02x} != {target:02x} (last {v:02x})")

    def idx_wr(self, addr, val):
        self.wr(0xF4, 0x9F); self.wr(0xF5, addr >> 8); self.wr(0xF4, addr & 0xFF); self.wr(0xF5, val)

    def idx_rd(self, addr):
        self.wr(0xF4, 0x9F); self.wr(0xF5, addr >> 8); self.wr(0xF4, addr & 0xFF)
        return self.rd(0xF5)

    def enter_isp(self):
        self.wr(MCU_MODE, 0x80)
        self.wait(MCU_MODE, 0x80, 0x80)
        self.wr(0xF4, 0x9F); self.wr(0xF5, 0x06); self.wr(0xF4, 0xA0); self.wr(0xF5, 0x74)

    def wp_release(self):
        v = self.idx_rd(0x104F)
        self.idx_wr(0x104F, (v & 0xF0) | 0x01)
        v = self.idx_rd(0xFE3F)
        self.idx_wr(0xFE3F, (v & 0xFE) | 0x01)

    def spi(self, opcode, args=b"", readcnt=0, kind="read"):
        ctrl = (len(args) << 3) | (readcnt << 1)
        ctrl |= {"read": 2 << 5, "erase": (1 << 5) | (4 << 5)}[kind]
        self.wr(0x60, ctrl)
        self.wr(0x61, opcode)
        for i, b in enumerate(args):
            self.wr(0x64 + i, b)
        self.wr(0x60, ctrl | 1)
        self.wait(0x60, 0x01, 0)
        return bytes(self.rd(0x67 + i) for i in range(readcnt))

    def rdsr(self):
        return self.spi(0x05, readcnt=1)[0]

    def rdid(self):
        return self.spi(0x9F, readcnt=3)

    def erase_sector(self, addr):
        self.spi(0x20, bytes([addr >> 16 & 255, addr >> 8 & 255, addr & 255]), kind="erase")

    def map_page(self, addr):
        self.wr(0x64, addr >> 16 & 255); self.wr(0x65, addr >> 8 & 255); self.wr(0x66, addr & 255)

    def read(self, start, length, chunk=128):
        self.wr(0x60, 0x46); self.wr(0x61, 0x03)
        self.map_page((start - 1) & 0xFFFFFF)
        self.wr(0x6A, 0x03); self.wr(0x60, 0x47)
        self.wait(0x60, 0x01, 0)
        self.rd(DATA_PORT)  # leading dummy byte
        out = bytearray()
        while len(out) < length:
            n = min(chunk, length - len(out))
            out += self.bus.rd_reg(ADDR_ISP, DATA_PORT, n)
        return bytes(out)

    def write_chunk(self, addr, data):
        """Program up to 128 bytes at addr in 8-byte I2C transfers; returns None or failing step."""
        step = "opcode"
        try:
            self.wr(0x6D, 0x02); self.wr(0x71, len(data) - 1)
            step = "map page"; self.map_page(addr)
            step = "wait buffer empty"; self.wait(MCU_MODE, 0x10, 0x10)
            step = "data write"
            for off in range(0, len(data), 8):
                self.bus.wr_reg(ADDR_ISP, DATA_PORT, data[off:off + 8])
            step = "start write"; self.wr(MCU_MODE, 0xA0)
            step = "wait write done"; self.wait(MCU_MODE, 0x20, 0)
            return None
        except (OSError, TimeoutError) as e:
            log(f"    chunk {addr:06x}: {step} failed: {e}")
            return step


def rotation(have, want):
    for r in range(CHUNK):
        if all(have[i] == want[(i + r) % CHUNK] for i in range(CHUNK)):
            return r
    return None


def align(isp: RtdIspMac, sec, want):
    isp.erase_sector(sec)
    first = want[:CHUNK]
    if isp.write_chunk(sec, first):
        return False
    r = rotation(isp.read(sec, CHUNK), first)
    if r is None:
        log(f"    {sec:06x}: first chunk read back wrong")
        return False
    pointer = (-r) % CHUNK
    if pointer:
        pad = (CHUNK - pointer) % CHUNK
        log(f"    buffer write pointer was {pointer}, padding {pad} bytes")
        for off in range(0, pad, 8):
            isp.bus.wr_reg(ADDR_ISP, DATA_PORT, b"\xff" * min(8, pad - off))
    return True


def write_image(isp: RtdIspMac, image: bytes, sectors=None):
    bad, rewritten = [], 0
    sector_list = sectors if sectors is not None else range(0, len(image), SECTOR)
    for sec in sector_list:
        want = image[sec:sec + SECTOR]
        for attempt in range(1, 6):
            try:
                have = isp.read(sec, SECTOR)
            except (OSError, TimeoutError) as e:
                log(f"  {sec:06x}: read failed ({e}), retrying")
                time.sleep(0.2)
                continue
            if have == want:
                log(f"  {sec:06x}: verified OK")
                break
            log(f"  {sec:06x}: differs ({sum(a != b for a, b in zip(have, want))} bytes), "
                f"erase + write, attempt {attempt}")
            rewritten += (attempt == 1)
            try:
                if not align(isp, sec, want):
                    time.sleep(0.2)
                    continue
                isp.erase_sector(sec)
            except (OSError, TimeoutError) as e:
                log(f"    erase failed: {e}")
                time.sleep(0.2)
                continue
            for off in range(0, SECTOR, CHUNK):
                chunk = want[off:off + CHUNK]
                if chunk == b"\xff" * CHUNK:
                    continue
                for t in range(5):
                    if isp.write_chunk(sec + off, chunk) is None:
                        break
                    time.sleep(0.05 * (t + 1))
        else:
            log(f"  {sec:06x}: STILL DIFFERENT after 5 attempts")
            bad.append(sec)
    return bad, rewritten


def do_peek(bus: IOAVServiceI2C):
    def send(cmd, val):
        bus.wr_reg(ADDR_DBG, cmd, bytes([val]))
        time.sleep(0.005)

    def read1(addr):
        send(0x01, addr >> 8)
        send(0x3A, addr & 0xFF)
        return bus.rd_reg(ADDR_DBG, 0x3A, 1)[0]

    def read(addr):
        prev = read1(addr)
        for _ in range(5):
            v = read1(addr)
            if v == prev:
                return v
            prev = v
        raise RuntimeError(f"{addr:04X}: reads did not settle")

    send(0x55, 0)
    try:
        chk = read(0xFF23)
        print(f"RTD2142 debug self-check @0x35 on proxy {bus.reg_id:#x}: FF23 = 0x{chk:02x} (expect 0x6a)")
    finally:
        send(0x2F, 0)


def main():
    ap = argparse.ArgumentParser(description="macOS IOAVService RTD2142 ISP tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("peek", help="non-disruptive debug check at 0x35 (screen stays on)")
    sub.add_parser("probe", help="enter ISP mode (blanks hub display until replug) and check flash ID")
    r = sub.add_parser("read", help="dump full 2 MiB flash")
    r.add_argument("out")
    w = sub.add_parser("write", help="write 2 MiB image (only differing sectors)")
    w.add_argument("image")
    w.add_argument("--diff-from", help="optional verified stock dump to skip scanning identical sectors")
    args = ap.parse_args()

    bus = IOAVServiceI2C()
    try:
        if args.cmd == "peek":
            do_peek(bus)
            return
        isp = RtdIspMac(bus)
        mode = isp.rd(MCU_MODE)
        if not (mode & 0x80):
            isp.enter_isp()
        isp.wp_release()
        flash_id, status = isp.rdid(), isp.rdsr()
        log(f"ISP mode (MCU_MODE 0x{isp.rd(MCU_MODE):02x}), flash ID {flash_id.hex()}, status 0x{status:02x}")
        if flash_id != FLASH_ID:
            sys.exit(f"unexpected flash ID {flash_id.hex()} (expected {FLASH_ID.hex()}, XT25F16B)")
        if status & 0x9C:
            sys.exit(f"flash status 0x{status:02x}: block protection set, not writing")

        if args.cmd == "probe":
            log("first 16 bytes:", isp.read(0, 16).hex(" "))
        elif args.cmd == "read":
            data = bytearray()
            for sec in range(0, FLASH_SIZE, SECTOR):
                data += isp.read(sec, SECTOR)
                if sec % 0x40000 == 0:
                    log(f"  0x{sec:06x} / 0x{FLASH_SIZE:06x}")
            sha = hashlib.sha256(data).hexdigest()
            with open(args.out, "wb") as f:
                f.write(data)
            log(f"wrote {len(data)} bytes to {args.out}, SHA-256: {sha}")
        elif args.cmd == "write":
            image = open(args.image, "rb").read()
            if len(image) != FLASH_SIZE:
                sys.exit(f"{args.image}: {len(image)} bytes, expected {FLASH_SIZE}")
            sectors = None
            if args.diff_from:
                base = open(args.diff_from, "rb").read()
                if len(base) != FLASH_SIZE:
                    sys.exit(f"{args.diff_from}: {len(base)} bytes, expected {FLASH_SIZE}")
                sectors = [s for s in range(0, FLASH_SIZE, SECTOR) if base[s:s + SECTOR] != image[s:s + SECTOR]]
                log(f"Targeting {len(sectors)} differing sectors vs {args.diff_from}: {[hex(s) for s in sectors]}")
            bad, rewritten = write_image(isp, image, sectors=sectors)
            if bad:
                sys.exit(f"FAILED sectors: {[hex(b) for b in bad]} (chip still in ISP mode: run again, do not unplug)")
            log(f"ALL SECTORS VERIFIED ({rewritten} rewritten)")
        log("chip is in ISP mode: unplug and replug the hub to run the firmware")
    finally:
        bus.close()


if __name__ == "__main__":
    main()
