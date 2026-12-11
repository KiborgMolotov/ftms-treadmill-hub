const assert = require('node:assert');
const test = require('node:test');
const { explainError, controlText, machineStatusText } = require('../web/errors.js');

const err = (name, message) => Object.assign(new Error(message), { name });
const dv = (...b) => new DataView(Uint8Array.of(...b).buffer);

test('browser errors', () => {
  assert.strictEqual(explainError(err('NotFoundError', 'User cancelled the requestDevice() chooser.')).code, 'CHOOSER-CLOSED');
  assert.strictEqual(explainError(err('NetworkError', 'GATT Server is disconnected. Cannot retrieve services. (Re)connect first with `device.gatt.connect`.')).code, 'DEVICE-DROPPED');
  assert.strictEqual(explainError(err('NotFoundError', 'Bluetooth adapter not available.')).code, 'BT-ADAPTER');
  assert.strictEqual(explainError(err('Error', 'x'), { available: false }).code, 'BT-ADAPTER');
  assert.strictEqual(explainError(err('NetworkError', 'Connection attempt failed.')).code, 'CONNECT-FAILED');
  assert.strictEqual(explainError(err('TypeError', 'something')).text, 'something');
});

test('treadmill replies', () => {
  assert.deepStrictEqual(controlText(0x07, 0x01), { ok: true, text: 'Treadmill: start - accepted' });
  assert.strictEqual(controlText(0x02, 0x05).ok, false);
  assert.strictEqual(machineStatusText(dv(0x02, 0x02)), 'Treadmill: paused');
  assert.strictEqual(machineStatusText(dv(0x03)), 'Treadmill: stopped by the safety key');
  assert.strictEqual(machineStatusText(dv(0x05, 0x96, 0x00)), 'Treadmill: target speed 1.5 km/h');
});
