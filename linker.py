"""Command line tool for FTMS treadmills (Bluetooth LE); tried on a LIKESPORTING-Linker."""
import argparse
import asyncio
import struct
import sys

from bleak import BleakClient, BleakScanner

DEFAULT_ADDRESS = ""
DEFAULT_NAME = "LIKESPORTING-Linker"

U = "0000{:04x}-0000-1000-8000-00805f9b34fb"
FEATURE = U.format(0x2ACC)
TREADMILL_DATA = U.format(0x2ACD)
TRAINING_STATUS = U.format(0x2AD3)
SPEED_RANGE = U.format(0x2AD4)
INCLINE_RANGE = U.format(0x2AD5)
CONTROL_POINT = U.format(0x2AD9)
MACHINE_STATUS = U.format(0x2ADA)
VENDOR_CHARS = [
    "a580d216-7087-5e6c-36b3-77c02f551c85",
    "c4208999-8d92-bee1-4456-2068528eccf6",
    "62b817cb-47db-c59e-b675-1a66e37a5196",
]
DIS = {
    0x2A29: "Manufacturer",
    0x2A24: "Model",
    0x2A25: "Serial",
    0x2A27: "Hardware",
    0x2A26: "Firmware",
    0x2A28: "Software",
}

RESULT = {1: "ok", 2: "not supported", 3: "invalid parameter", 4: "failed", 5: "control not permitted"}


def hexs(b):
    return " ".join(f"{x:02X}" for x in b)


def parse_treadmill(data: bytes) -> dict:
    flags = struct.unpack_from("<H", data, 0)[0]
    o = 2
    r = {}

    def take(fmt, name, scale=1.0):
        nonlocal o
        size = struct.calcsize(fmt)
        v = struct.unpack_from(fmt, data, o)[0]
        o += size
        r[name] = round(v * scale, 3) if scale != 1.0 else v

    if not flags & 0x0001:
        take("<H", "speed_kmh", 0.01)
    if flags & 0x0002:
        take("<H", "avg_speed_kmh", 0.01)
    if flags & 0x0004:
        r["distance_m"] = int.from_bytes(data[o:o + 3], "little")
        o += 3
    if flags & 0x0008:
        take("<h", "incline_percent", 0.1)
        take("<h", "ramp_angle", 0.1)
    if flags & 0x0010:
        take("<H", "elevation_gain_m", 0.1)
        take("<H", "elevation_loss_m", 0.1)
    if flags & 0x0020:
        take("<B", "pace_km_min", 0.1)
    if flags & 0x0040:
        take("<B", "avg_pace_km_min", 0.1)
    if flags & 0x0080:
        take("<H", "energy_kcal")
        take("<H", "energy_per_hour")
        take("<B", "energy_per_minute")
    if flags & 0x0100:
        take("<B", "heart_rate")
    if flags & 0x0200:
        take("<B", "met", 0.1)
    if flags & 0x0400:
        take("<H", "elapsed_s")
    if flags & 0x0800:
        take("<H", "remaining_s")
    if flags & 0x1000:
        take("<h", "belt_force")
        take("<h", "power_w")
    return r


async def find_device(address, name, timeout=10.0):
    if address:
        dev = await BleakScanner.find_device_by_address(address, timeout=timeout)
    else:
        dev = await BleakScanner.find_device_by_name(name, timeout=timeout)
    if dev is None:
        sys.exit("Treadmill not found. Switch it on and keep it close.")
    return dev


def client_for(args):
    return find_device(args.address, args.name)


async def cmd_scan(args):
    found = await BleakScanner.discover(timeout=args.seconds, return_adv=True)
    for addr, (dev, adv) in sorted(found.items(), key=lambda kv: -kv[1][1].rssi):
        print(f"{addr}  rssi={adv.rssi:4}  name={dev.name or adv.local_name or '-'}  uuids={','.join(adv.service_uuids) or '-'}")


async def read_safe(client, uuid):
    try:
        return bytes(await client.read_gatt_char(uuid))
    except Exception:
        return None


async def cmd_info(args):
    dev = await find_device(args.address, args.name)
    async with BleakClient(dev) as c:
        print(f"Connected: {dev.address} {dev.name}")
        for svc in c.services:
            print(f"SERVICE {svc.uuid}")
            for ch in svc.characteristics:
                line = f"  CHAR {ch.uuid} [{','.join(ch.properties)}]"
                if "read" in ch.properties:
                    v = await read_safe(c, ch.uuid)
                    if v is not None:
                        line += f"  hex={hexs(v)}"
                        short = int(ch.uuid[4:8], 16) if ch.uuid.endswith("-0000-1000-8000-00805f9b34fb") else None
                        if short in DIS:
                            line += f"  {DIS[short]}={v.decode(errors='replace')}"
                        elif short == 0x2AD4 and len(v) >= 6:
                            mn, mx, inc = struct.unpack_from("<HHH", v)
                            line += f"  speed {mn/100}-{mx/100} km/h, step {inc/100}"
                        elif short == 0x2AD5 and len(v) >= 6:
                            mn, mx, inc = struct.unpack_from("<hhH", v)
                            line += f"  incline {mn/10}-{mx/10} %, step {inc/10}"
                        elif short == 0x2ACC and len(v) >= 8:
                            f, t = struct.unpack_from("<II", v)
                            line += f"  fitness=0x{f:08X} target=0x{t:08X}"
                    else:
                        line += "  (read failed)"
                print(line)


def on_data(_, data: bytearray):
    try:
        print("DATA    ", parse_treadmill(bytes(data)), "|", hexs(data))
    except Exception:
        print("DATA    ", hexs(data))


def on_status(_, data: bytearray):
    print("STATUS  ", hexs(data))


def on_training(_, data: bytearray):
    print("TRAINING", hexs(data))


def on_cp(_, data: bytearray):
    d = bytes(data)
    if len(d) >= 3 and d[0] == 0x80:
        print(f"REPLY    op=0x{d[1]:02X} {RESULT.get(d[2], d[2])}")
    else:
        print("CONTROL ", hexs(d))


async def subscribe_all(c):
    for uuid, cb in ((TREADMILL_DATA, on_data), (MACHINE_STATUS, on_status), (TRAINING_STATUS, on_training), (CONTROL_POINT, on_cp)):
        try:
            await c.start_notify(uuid, cb)
        except Exception as e:
            print(f"Subscribe failed {uuid}: {e}")


async def cmd_monitor(args):
    dev = await find_device(args.address, args.name)
    async with BleakClient(dev) as c:
        await subscribe_all(c)
        print("Monitoring, press Ctrl+C to quit")
        try:
            if args.seconds:
                await asyncio.sleep(args.seconds)
            else:
                while True:
                    await asyncio.sleep(3600)
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass


async def cp_write(c, payload: bytes):
    await c.write_gatt_char(CONTROL_POINT, payload, response=False)


async def cmd_control(args):
    dev = await find_device(args.address, args.name)
    async with BleakClient(dev) as c:
        await subscribe_all(c)
        await cp_write(c, b"\x00")
        await asyncio.sleep(0.5)
        print("Commands: start | stop | pause | speed <km/h> | incline <%> | reset | raw <hex> | quit")
        while True:
            line = await asyncio.to_thread(input, "> ")
            parts = line.strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()
            try:
                if cmd in ("quit", "q", "exit"):
                    break
                elif cmd == "start":
                    await cp_write(c, b"\x07")
                elif cmd == "stop":
                    await cp_write(c, b"\x08\x01")
                elif cmd == "pause":
                    await cp_write(c, b"\x08\x02")
                elif cmd == "reset":
                    await cp_write(c, b"\x01")
                elif cmd == "speed":
                    await cp_write(c, b"\x02" + struct.pack("<H", round(float(parts[1]) * 100)))
                elif cmd == "incline":
                    await cp_write(c, b"\x03" + struct.pack("<h", round(float(parts[1]) * 10)))
                elif cmd == "raw":
                    await cp_write(c, bytes.fromhex("".join(parts[1:])))
                else:
                    print("Unknown command")
            except Exception as e:
                print(f"Error: {e}")
            await asyncio.sleep(0.3)


async def cmd_probe(args):
    dev = await find_device(args.address, args.name)
    async with BleakClient(dev) as c:
        def mk(u):
            return lambda _, d: print(f"VENDOR {u[:8]} {hexs(d)}")
        for u in VENDOR_CHARS:
            ch = c.services.get_characteristic(u)
            if ch is None:
                continue
            print(f"{u} [{','.join(ch.properties)}]")
            if "read" in ch.properties:
                v = await read_safe(c, u)
                print("  read:", hexs(v) if v is not None else "failed")
            if "notify" in ch.properties:
                await c.start_notify(u, mk(u))
        await subscribe_all(c)
        print(f"Monitoring for {args.seconds} s")
        await asyncio.sleep(args.seconds)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--address", default=DEFAULT_ADDRESS)
    p.add_argument("--name", default=DEFAULT_NAME)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--seconds", type=float, default=8)
    s.set_defaults(fn=cmd_scan)
    sub.add_parser("info").set_defaults(fn=cmd_info)
    s = sub.add_parser("monitor")
    s.add_argument("--seconds", type=float, default=0)
    s.set_defaults(fn=cmd_monitor)
    sub.add_parser("control").set_defaults(fn=cmd_control)
    s = sub.add_parser("probe")
    s.add_argument("--seconds", type=float, default=15)
    s.set_defaults(fn=cmd_probe)
    args = p.parse_args()
    try:
        asyncio.run(args.fn(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
