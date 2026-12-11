# FTMS Treadmill Hub

Self-hosted web app for Bluetooth treadmills and walking pads that speak the standard Fitness Machine Service (FTMS).
It controls the machine from the browser over Web Bluetooth and keeps a per-person activity log on your own server.
No vendor app, no cloud account.

It was written for a treadmill advertising as `LIKESPORTING-Linker` whose companion app was discontinued.

## Features

- Connect, start, pause, stop and set speed; the slider follows speed changes made on the machine
- Live speed, distance, time and energy, with a speed chart
- Several profiles on one machine, with daily, weekly, monthly, yearly and all-time totals
- Two-way merge of two instances (`sync.py`)
- Optional notification when a profile has not moved for 24 hours (ntfy or any JSON webhook)
- Connection diagnostics: error codes with what to do, browser log forwarded to the server log, remote commands
- One small container: Python standard library and SQLite, no dependencies in the server
- Command line tool for exploring a device (`linker.py`)

## Requirements

- A treadmill with FTMS (`0x1826`) over Bluetooth LE
- Chrome or Edge on a computer or Android phone near the treadmill (Web Bluetooth; not available in Firefox or on iOS Safari)
- The page must be opened from `localhost` or over HTTPS

## Quick start

```sh
cp .env.example .env      # set AUTH_USER, AUTH_PASS and PROFILES
docker compose up -d --build
```

Open `http://localhost:8140/`. To use it from another device, put it behind a reverse proxy with HTTPS
(Caddy example):

```
treadmill.example.com {
    reverse_proxy 127.0.0.1:8140
}
```

Press **Connect**, pick the treadmill in the browser dialog and confirm. The belt starts at the
machine's lowest speed.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `AUTH_USER`, `AUTH_PASS` | empty | HTTP basic auth. With an empty user the app is open to anyone who can reach it |
| `PROFILES` | `user1:User 1,user2:User 2` | `id:Name` pairs; ids use `a-z 0-9 _ -` |
| `TZ` | `UTC` | Time zone used for day and week boundaries |
| `NOTIFY_URL` | empty | Webhook for the inactivity notification; empty disables it |
| `NOTIFY_TOPIC` | empty | Added to the payload as `topic` (ntfy) |
| `NOTIFY_TOKEN` | empty | Sent as a bearer token |
| `INACTIVITY_HOURS` | `24` | Hours without recorded movement before notifying |
| `FAIL_LIMIT`, `FAIL_WINDOW` | `8`, `600` | Failed logins per client before a temporary block (seconds) |

The notification is a `POST` with `{"title", "message", "topic", "key"}`.

## HTTP API

| Method and path | Purpose |
|---|---|
| `GET /api/profiles` | Configured profiles |
| `POST /api/log` | Add movement: `profile`, `dist_m`, `time_s`, `kcal`, `max_speed` |
| `GET /api/summary` | Totals per profile |
| `GET /api/stats?group=day\|week\|month\|year` | Grouped statistics |
| `GET /api/export`, `POST /api/import` | Raw rows, merged by `uid` |
| `GET /api/diag/log`, `POST /api/diag/log` | Diagnostic lines |
| `POST /api/diag/cmd` | Remote command: `status`, `connect`, `disconnect`, `info`, `stop`, `pause`, `reload` |

POST requests must be `application/json` and same-origin.

## Syncing two instances

```sh
python sync.py --local http://localhost:8140 --remote https://treadmill.example.com --dry-run
```

Credentials are read from `.env` (`AUTH_USER`, `AUTH_PASS`, optionally `REMOTE_AUTH_USER`, `REMOTE_AUTH_PASS`).

## Diagnostics

Every log line, JavaScript error and connection step is sent to the server and printed to the container log:

```sh
docker compose logs -f
```

Open the page with `?diag=1` to let it pick up remote commands. Starting the belt and changing speed are not
available remotely.

The browser chooser needs a click, so the first selection of a device cannot be triggered remotely.

| Code | Meaning |
|---|---|
| `BT-UNSUPPORTED` | The browser has no Web Bluetooth |
| `BT-ADAPTER` | The computer's Bluetooth adapter is unavailable |
| `CHOOSER-CLOSED` | The device dialog was closed without a selection |
| `DEVICE-DROPPED` | The treadmill disconnected while the connection was being set up (up to 5 attempts) |
| `CONNECTION-LOST` | The connection dropped during use |
| `CONNECT-FAILED` | Could not connect, often because another device holds the connection |
| `SAVE-FAILED` | Movement could not be saved; it is retried |

## Command line tool

```sh
pip install -r requirements.txt
python linker.py scan
python linker.py info
python linker.py monitor
python linker.py control
```

`--name` or `--address` selects the device (default name: `LIKESPORTING-Linker`).

## Protocol notes (LIKESPORTING-Linker)

| Item | Value |
|---|---|
| Speed range | 1.0 to 12.0 km/h in 0.5 km/h steps, no incline |
| Firmware / hardware / software | 2.6.4 / 1.0.1 / 1.1.4 |
| Machine Feature (`0x2ACC`) | `0x00001244` (distance, energy, elapsed time); target setting: speed |

- Treadmill Data `0x2ACD`: notified about once per second. Flag bit 13 adds a 3-byte vendor block of unknown meaning.
- Control Point `0x2AD9`: `00` request control, `07` start, `08 01` stop, `08 02` pause,
  `02 <uint16, 0.01 km/h>` target speed, `01` reset. Reply: `80 <opcode> <result>`.
- Vendor characteristics: `a580d216-7087-5e6c-36b3-77c02f551c85` (read, write),
  `c4208999-8d92-bee1-4456-2068528eccf6` (notify), `62b817cb-47db-c59e-b675-1a66e37a5196` (read).

## Tests

```sh
python -m unittest discover -s tests
node --test tests/test_errors.js
```

## Safety

This software moves a motorised belt. Keep the machine's safety key attached and within reach.

## License

MIT
