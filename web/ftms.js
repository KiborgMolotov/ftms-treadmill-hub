const FTMS = {
  service: 0x1826,
  data: 0x2acd,
  status: 0x2ada,
  training: 0x2ad3,
  control: 0x2ad9,
  speedRange: 0x2ad4,
};

function parseTreadmill(dv) {
  const flags = dv.getUint16(0, true);
  let o = 2;
  const r = {};
  const u16 = () => { const v = dv.getUint16(o, true); o += 2; return v; };
  const s16 = () => { const v = dv.getInt16(o, true); o += 2; return v; };
  const u8 = () => dv.getUint8(o++);
  if (!(flags & 0x0001)) r.speed = u16() / 100;
  if (flags & 0x0002) r.avgSpeed = u16() / 100;
  if (flags & 0x0004) { r.distance = dv.getUint8(o) | (dv.getUint8(o + 1) << 8) | (dv.getUint8(o + 2) << 16); o += 3; }
  if (flags & 0x0008) { r.incline = s16() / 10; r.ramp = s16() / 10; }
  if (flags & 0x0010) { r.elevPos = u16() / 10; r.elevNeg = u16() / 10; }
  if (flags & 0x0020) r.pace = u8() / 10;
  if (flags & 0x0040) r.avgPace = u8() / 10;
  if (flags & 0x0080) { r.kcal = u16(); r.kcalHour = u16(); r.kcalMin = u8(); }
  if (flags & 0x0100) r.heart = u8();
  if (flags & 0x0200) r.met = u8() / 10;
  if (flags & 0x0400) r.time = u16();
  if (flags & 0x0800) r.remaining = u16();
  if (flags & 0x1000) { r.force = s16(); r.power = s16(); }
  return r;
}

const CP = {
  requestControl: () => Uint8Array.of(0x00),
  reset: () => Uint8Array.of(0x01),
  start: () => Uint8Array.of(0x07),
  stop: () => Uint8Array.of(0x08, 0x01),
  pause: () => Uint8Array.of(0x08, 0x02),
  speed: (kmh) => { const b = new Uint8Array(3); b[0] = 0x02; new DataView(b.buffer).setUint16(1, Math.round(kmh * 100), true); return b; },
};

if (typeof module !== 'undefined') module.exports = { parseTreadmill, CP, FTMS };
