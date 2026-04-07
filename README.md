# mxwheel

Control the Logitech MX Master scroll wheel ratchet/free-spin mode on macOS — without Logitech Options.

Sends HID++ 2.0 commands directly to the mouse firmware over Bluetooth or USB receiver. Settings persist in the mouse until you change them.

**Supported devices:** MX Master 3 · MX Master 3S · MX Master 4

---

## Quick start

```sh
# Install uv if you don't have it
brew install uv

# Run directly — uv handles dependencies automatically
uv run mxwheel.py status
```

**One-time permission required:**
System Settings → Privacy & Security → Input Monitoring → enable your terminal app.

---

## Commands

```sh
uv run mxwheel.py status              # show current mode and threshold
uv run mxwheel.py ratchet on          # force ratchet (always clicks)
uv run mxwheel.py ratchet off         # force free-spin (always smooth)
uv run mxwheel.py toggle              # toggle between ratchet and free-spin
uv run mxwheel.py smartshift 10       # SmartShift: ratchet at low speed, free-spin at high speed
uv run mxwheel.py up                  # increase SmartShift threshold by 5 (more ratchet)
uv run mxwheel.py down                # decrease SmartShift threshold by 5 (less ratchet)
uv run mxwheel.py up 2                # increase by a custom amount
uv run mxwheel.py enumerate           # list Logitech HID interfaces (debug)
```

### SmartShift threshold

`smartshift <N>` sets how easily the wheel escapes from ratchet into free-spin:

- **Low (1–5):** barely touch it and it flies — feels almost like free-spin
- **Medium (10–30):** classic MagSpeed feel, clicks slowly, flies fast
- **High (100+):** heavy ratchet, rarely releases
- **`ratchet on`:** always-ratchet, never releases (threshold ignored)

---

## How it works

The MX Master series uses Logitech's HID++ 2.0 protocol over a vendor-specific HID interface (usage page `0xFF43`). This script:

1. Enumerates Logitech HID interfaces and opens the vendor-specific one
2. Uses the IRoot feature to discover the SmartShift feature index at runtime
3. Sends `getStatus` / `setStatus` commands to feature `0x2110`

Settings are written to the mouse's onboard memory and persist across reconnections. Logitech Options/Options+ will overwrite them if it is running — keep it uninstalled.

---

## Requirements

- macOS (tested on macOS 15 with MX Master 3S over Bluetooth)
- [uv](https://docs.astral.sh/uv/) — `brew install uv`
- Input Monitoring permission for your terminal

No kernel extensions, no SIP changes, no Logitech software.

### Without uv

```sh
pip install hidapi
python3 mxwheel.py status
```

---

## Findings

The MX Master 3/3S exposes three HID interfaces on macOS over Bluetooth:

| Usage Page | Usage  | Purpose              |
|------------|--------|----------------------|
| `0x0001`   | `0x02` | Standard mouse       |
| `0x0001`   | `0x01` | Keyboard (media keys)|
| `0xFF43`   | `0x02` | HID++ (vendor)       |

The vendor-specific interface accepts HID++ 2.0 long reports (20 bytes, report ID `0x11`). SmartShift is feature ID `0x2110`. Feature indices are discovered at runtime via IRoot (feature `0x0000`) — they vary by device and firmware.

The MX Master 3S (tested) reports `0x2110` (SmartShift basic), not `0x2111` (SmartShift Enhanced). Basic SmartShift has two parameters: wheel mode and auto-disengage threshold. There is no torque/resistance parameter in this feature.
