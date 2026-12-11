const KMH = (v) => `${v.toFixed(1)} km/h`;

// Translates browser Bluetooth errors into { code, text }; text is meant for the user.
function explainError(e, ctx = {}) {
  const name = (e && e.name) || '';
  const msg = (e && e.message) || String(e);
  const adapter = "The computer's Bluetooth adapter is unavailable. Turn Bluetooth on; if it is already on, restart the computer.";
  if (ctx.noBluetooth) return { code: 'BT-UNSUPPORTED', text: 'This browser cannot use Bluetooth. Use Chrome or Edge on an https address.' };
  if (ctx.available === false) return { code: 'BT-ADAPTER', text: adapter };
  if (/cancell?ed the requestDevice/i.test(msg)) return { code: 'CHOOSER-CLOSED', text: 'The device chooser was closed without a selection. Select the treadmill, then Pair. If it is not listed: power-cycle the treadmill and disconnect it from your phone or other tab.' };
  if (/adapter (is )?(not available|off|powered off)|Bluetooth adapter not available/i.test(msg)) return { code: 'BT-ADAPTER', text: adapter };
  if (/GATT Server is disconnected|disconnected.*Cannot (retrieve|perform)/i.test(msg)) return { code: 'DEVICE-DROPPED', text: 'The treadmill disconnected while the connection was being set up. Press Connect again; if it keeps happening, power-cycle the treadmill.' };
  if (/no longer in range|out of range/i.test(msg)) return { code: 'OUT-OF-RANGE', text: 'The treadmill cannot be reached. Move closer and check that it is switched on.' };
  if (/Connection attempt failed|Connection failed|Failed to connect/i.test(msg)) return { code: 'CONNECT-FAILED', text: 'Could not connect to the treadmill. Another device (phone, other tab) may be holding the connection.' };
  if (/No Services matching|No Characteristics matching/i.test(msg)) return { code: 'NOT-FTMS', text: 'The selected device does not offer the treadmill service. Select the treadmill.' };
  if (/GATT operation (already in progress|failed)/i.test(msg)) return { code: 'GATT-OPERATION', text: 'The Bluetooth operation did not run. Try again; if it keeps happening, Disconnect and Connect.' };
  if (name === 'SecurityError') return { code: 'SECURITY', text: 'The browser blocked Bluetooth access for this page.' };
  if (name === 'NetworkError') return { code: 'BT-LINK', text: `Bluetooth link error: ${msg}` };
  return { code: name || 'ERROR', text: msg };
}

const CP_NAMES = { 0x00: 'request control', 0x01: 'reset', 0x02: 'speed', 0x07: 'start', 0x08: 'stop/pause' };
const CP_RESULTS = {
  0x01: 'accepted',
  0x02: 'not supported by the treadmill',
  0x03: 'invalid value',
  0x04: 'the treadmill could not carry it out',
  0x05: 'control not permitted (Disconnect, then Connect)',
};

function controlText(op, result) {
  const hex = (v) => `0x${v.toString(16).padStart(2, '0')}`;
  return {
    ok: result === 0x01,
    text: `Treadmill: ${CP_NAMES[op] || hex(op)} - ${CP_RESULTS[result] || hex(result)}`,
  };
}

// FTMS Machine Status (0x2ADA)
function machineStatusText(dv) {
  const op = dv.getUint8(0);
  if (op === 0x01) return 'Treadmill: reset';
  if (op === 0x02) return dv.byteLength > 1 && dv.getUint8(1) === 0x02 ? 'Treadmill: paused' : 'Treadmill: stopped';
  if (op === 0x03) return 'Treadmill: stopped by the safety key';
  if (op === 0x04) return 'Treadmill: started';
  if (op === 0x05 && dv.byteLength >= 3) return `Treadmill: target speed ${KMH(dv.getUint16(1, true) / 100)}`;
  if (op === 0xff) return 'Treadmill: control permission lost';
  return `Treadmill: status 0x${op.toString(16).padStart(2, '0')}`;
}

if (typeof module !== 'undefined') module.exports = { explainError, controlText, machineStatusText };
