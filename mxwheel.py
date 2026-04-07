#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["hidapi"]
# ///
"""
mxwheel — Control Logitech MX Master scroll wheel ratchet/free-spin mode on macOS
via HID++ 2.0 protocol, no Logitech Options required.

Usage (recommended — auto-installs deps):
    uv run mxwheel.py status          # install uv: brew install uv

Usage (plain Python, hidapi must be installed):
    python3 mxwheel.py status

Commands:
    status                  Show current SmartShift state
    ratchet on|off          Force ratchet or free-spin
    toggle                  Toggle between ratchet and free-spin
    smartshift <N>          SmartShift mode, threshold 1-254
    up [N]                  Increase threshold by N (default 5) — more ratchet
    down [N]                Decrease threshold by N (default 5) — less ratchet
    enumerate               List all Logitech HID interfaces (debug)

Permissions (one-time):
    System Settings > Privacy & Security > Input Monitoring > enable your terminal

Supported devices:
    MX Master 3 (0xB023), MX Master 3S (0xB034), MX Master 4 (0xB042)
    Connects via Bluetooth or Bolt/Unifying USB receiver.
"""

import argparse
import sys

try:
    import hid
except ImportError:
    print("hidapi not installed. Run:  uv run mxwheel.py  OR  pip install hidapi", file=sys.stderr)
    sys.exit(1)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

LOGI_VID = 0x046D

KNOWN_PIDS = {
    0xB023: "MX Master 3",
    0xB034: "MX Master 3S",
    0xB042: "MX Master 4",
}

# HID++ 2.0 report IDs
LONG_REPORT_ID = 0x11
LONG_LEN = 20

# Device indices
BT_DEV_IDX = 0xFF      # Bluetooth direct
RCVR_DEV_IDX_START = 1  # Bolt/Unifying receiver first slot

# Feature IDs
FEAT_IROOT = 0x0000
FEAT_SMARTSHIFT = 0x2110
FEAT_SMARTSHIFT_ENH = 0x2111

# SmartShift mode bytes (feature 0x2110)
MODE_FREESPIN = 0x01
MODE_RATCHET = 0x02

# Software ID embedded in function byte (lower nibble, arbitrary)
SW_ID = 0x01

HIDPP_ERRORS = {
    0x00: "NO_ERROR",
    0x01: "UNKNOWN",
    0x02: "INVALID_ARGUMENT",
    0x03: "OUT_OF_RANGE",
    0x04: "HW_ERROR",
    0x05: "LOGITECH_INTERNAL",
    0x06: "INVALID_FEATURE_INDEX",
    0x07: "INVALID_FUNCTION_ID",
    0x08: "BUSY",
    0x09: "UNSUPPORTED",
}

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class DeviceNotFoundError(Exception):
    pass

class HIDPPError(Exception):
    def __init__(self, code, name):
        self.code = code
        self.name = name
        super().__init__(f"HID++ error 0x{code:02X}: {name}")

class UnsupportedError(Exception):
    pass

# ---------------------------------------------------------------------------
# Device discovery
# ---------------------------------------------------------------------------

def enumerate_logitech():
    """Return all Logitech HID interfaces."""
    return list(hid.enumerate(LOGI_VID, 0))

def find_device(pid_override=None, dev_idx_override=None, verbose=False):
    """
    Open the Logitech vendor-specific HID++ interface.
    Returns (dev, dev_idx, info_dict).
    """
    all_ifaces = enumerate_logitech()
    if not all_ifaces:
        raise DeviceNotFoundError(
            "No Logitech HID device found.\n"
            "  - Is the mouse connected (Bluetooth paired or receiver plugged in)?\n"
            "  - Check: System Settings > Privacy & Security > Input Monitoring"
        )

    # Filter to vendor-specific HID++ interfaces (usage_page >= 0xFF00)
    candidates = [d for d in all_ifaces if d.get("usage_page", 0) >= 0xFF00]
    if not candidates:
        raise DeviceNotFoundError(
            "Found Logitech devices but no vendor-specific HID++ interface.\n"
            "  - Try: System Settings > Privacy & Security > Input Monitoring"
        )

    # Filter by PID if requested
    if pid_override:
        candidates = [d for d in candidates if d["product_id"] == pid_override]
        if not candidates:
            raise DeviceNotFoundError(f"No Logitech device with PID 0x{pid_override:04X}")

    # Prefer known MX Master PIDs
    candidates.sort(key=lambda d: d["product_id"] not in KNOWN_PIDS)

    for info in candidates:
        pid = info["product_id"]
        name = KNOWN_PIDS.get(pid, f"PID 0x{pid:04X}")
        if verbose:
            print(f"Trying {name} (UsagePage=0x{info['usage_page']:04X})")

        dev = hid.device()
        try:
            dev.open_path(info["path"])
        except OSError as e:
            if verbose:
                print(f"  open_path failed: {e}")
            continue

        dev.set_nonblocking(False)

        # Probe device indices: Bluetooth (0xFF) first, then receiver slots
        probe_indices = [BT_DEV_IDX] + list(range(RCVR_DEV_IDX_START, 7))
        if dev_idx_override is not None:
            probe_indices = [dev_idx_override]

        for dev_idx in probe_indices:
            try:
                _iroot_query(dev, dev_idx, FEAT_IROOT)  # sanity ping
                if verbose:
                    print(f"  Confirmed HID++ at dev_idx=0x{dev_idx:02X}")
                return dev, dev_idx, info
            except (HIDPPError, TimeoutError, OSError):
                continue

        dev.close()

    raise DeviceNotFoundError(
        "Found Logitech HID++ interface(s) but could not establish communication.\n"
        "  - Is the mouse awake and in range?\n"
        "  - Try: System Settings > Privacy & Security > Input Monitoring"
    )

# ---------------------------------------------------------------------------
# HID++ 2.0 protocol
# ---------------------------------------------------------------------------

def _build_long_report(dev_idx, feat_idx, func_id, params=None):
    buf = [0] * LONG_LEN
    buf[0] = LONG_REPORT_ID
    buf[1] = dev_idx
    buf[2] = feat_idx
    buf[3] = ((func_id & 0x0F) << 4) | (SW_ID & 0x0F)
    if params:
        for i, b in enumerate(params):
            if 4 + i < LONG_LEN:
                buf[4 + i] = b & 0xFF
    return buf

def hidpp_request(dev, dev_idx, feat_idx, func_id, params=None, verbose=False):
    """Send a HID++ 2.0 request and return response params (bytes 4+)."""
    buf = _build_long_report(dev_idx, feat_idx, func_id, params)
    if verbose:
        print(f"  TX: {' '.join(f'{b:02X}' for b in buf)}")

    dev.write(buf)
    data = dev.read(64)

    if verbose:
        print(f"  RX: {' '.join(f'{b:02X}' for b in data)}")

    if not data:
        raise TimeoutError("No response from device")

    # Check for HID++ error: byte[2] == 0xFF indicates error
    r_feat = data[2] if data[0] == LONG_REPORT_ID else data[1]
    if r_feat == 0xFF:
        err_code = data[5] if len(data) > 5 else 0
        raise HIDPPError(err_code, HIDPP_ERRORS.get(err_code, "UNKNOWN"))

    return list(data[4:])

# ---------------------------------------------------------------------------
# Feature discovery
# ---------------------------------------------------------------------------

def _iroot_query(dev, dev_idx, feature_id):
    """Query IRoot for the runtime index of a feature ID. Returns index byte."""
    hi = (feature_id >> 8) & 0xFF
    lo = feature_id & 0xFF
    resp = hidpp_request(dev, dev_idx, 0x00, 0, [hi, lo, 0x00])
    return resp[0] if resp else 0

def discover_smartshift(dev, dev_idx, verbose=False):
    """
    Discover the runtime feature index for SmartShift.
    Returns (feature_index, is_enhanced).
    Tries 0x2111 (Enhanced) first, falls back to 0x2110 (Basic).
    """
    idx = _iroot_query(dev, dev_idx, FEAT_SMARTSHIFT_ENH)
    if idx != 0:
        if verbose:
            print(f"  SmartShift Enhanced (0x2111) at index 0x{idx:02X}")
        return idx, True

    idx = _iroot_query(dev, dev_idx, FEAT_SMARTSHIFT)
    if idx != 0:
        if verbose:
            print(f"  SmartShift Basic (0x2110) at index 0x{idx:02X}")
        return idx, False

    raise UnsupportedError("Device does not support SmartShift (0x2110 or 0x2111)")

# ---------------------------------------------------------------------------
# SmartShift commands
# ---------------------------------------------------------------------------

def get_status(dev, dev_idx, ss_idx, is_enhanced, verbose=False):
    """
    Read current SmartShift status.
    Returns dict with keys: mode_byte, mode, threshold, default_threshold.
    """
    func = 1 if is_enhanced else 0
    resp = hidpp_request(dev, dev_idx, ss_idx, func, verbose=verbose)
    mode_byte = resp[0]
    threshold = resp[1]
    default_threshold = resp[2] if len(resp) > 2 else 0
    return {
        "mode_byte": mode_byte,
        "mode": "freespin" if mode_byte == MODE_FREESPIN else "ratchet" if mode_byte == MODE_RATCHET else f"unknown(0x{mode_byte:02X})",
        "threshold": threshold,
        "default_threshold": default_threshold,
    }

def set_mode(dev, dev_idx, ss_idx, is_enhanced, mode_byte, threshold, verbose=False):
    """Send SmartShift setStatus."""
    func = 2 if is_enhanced else 1
    hidpp_request(dev, dev_idx, ss_idx, func, [mode_byte, threshold, 0x00], verbose=verbose)

def cmd_status(dev, dev_idx, ss_idx, is_enhanced, verbose=False):
    s = get_status(dev, dev_idx, ss_idx, is_enhanced, verbose=verbose)
    print(f"Mode:      {s['mode']} (0x{s['mode_byte']:02X})")
    print(f"Threshold: {s['threshold']} (auto-disengage speed; 0xFF = never)")
    print(f"Default:   {s['default_threshold']}")

def cmd_ratchet_on(dev, dev_idx, ss_idx, is_enhanced, verbose=False):
    set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_RATCHET, 0xFF, verbose=verbose)
    print("Ratchet mode ON (free-spin disabled)")

def cmd_ratchet_off(dev, dev_idx, ss_idx, is_enhanced, verbose=False):
    set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_FREESPIN, 0x00, verbose=verbose)
    print("Ratchet mode OFF (free-spin enabled)")

def cmd_toggle(dev, dev_idx, ss_idx, is_enhanced, verbose=False):
    s = get_status(dev, dev_idx, ss_idx, is_enhanced, verbose=verbose)
    if s["mode_byte"] == MODE_RATCHET:
        set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_FREESPIN, 0x00, verbose=verbose)
        print("Toggled -> free-spin")
    else:
        set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_RATCHET, 0xFF, verbose=verbose)
        print("Toggled -> ratchet")

def cmd_smartshift(dev, dev_idx, ss_idx, is_enhanced, threshold, verbose=False):
    threshold = max(1, min(254, threshold))
    set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_RATCHET, threshold, verbose=verbose)
    print(f"SmartShift enabled: ratchet until scroll speed exceeds threshold {threshold}")

def cmd_nudge(dev, dev_idx, ss_idx, is_enhanced, delta, verbose=False):
    s = get_status(dev, dev_idx, ss_idx, is_enhanced, verbose=verbose)
    current = s["threshold"] if s["mode_byte"] == MODE_RATCHET else 10
    new_threshold = max(1, min(254, current + delta))
    set_mode(dev, dev_idx, ss_idx, is_enhanced, MODE_RATCHET, new_threshold, verbose=verbose)
    arrow = "+" if delta > 0 else ""
    print(f"SmartShift threshold: {current} -> {new_threshold} ({arrow}{delta})")

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_enumerate():
    ifaces = enumerate_logitech()
    if not ifaces:
        print("No Logitech HID devices found.")
        return
    print(f"{'PID':<8} {'UsagePage':<12} {'Usage':<8} {'Product'}")
    print("-" * 60)
    for d in ifaces:
        pid = d["product_id"]
        up = d.get("usage_page", 0)
        usage = d.get("usage", 0)
        name = d.get("product_string") or KNOWN_PIDS.get(pid, "")
        marker = " <-- HID++" if up >= 0xFF00 else ""
        print(f"0x{pid:04X}   0x{up:04X}       0x{usage:04X}   {name}{marker}")


def main():
    parser = argparse.ArgumentParser(
        prog="mxwheel",
        description="Control Logitech MX Master scroll wheel ratchet/free-spin via HID++",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Show raw HID bytes")
    parser.add_argument("--pid", type=lambda x: int(x, 0), help="Override PID (e.g. 0xB034)")
    parser.add_argument("--dev-idx", type=lambda x: int(x, 0), help="Override device index (e.g. 0xFF)")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status",    help="Show current SmartShift state")
    sub.add_parser("toggle",    help="Toggle ratchet / free-spin")
    sub.add_parser("enumerate", help="List all Logitech HID interfaces")

    r = sub.add_parser("ratchet", help="Set ratchet mode on or off")
    r.add_argument("state", choices=["on", "off"])

    ss = sub.add_parser("smartshift", help="Enable SmartShift with custom threshold")
    ss.add_argument("threshold", type=int, metavar="N", help="1-254 (lower = easier to trigger free-spin)")

    up = sub.add_parser("up",   help="Increase SmartShift threshold (more ratchet)")
    up.add_argument("step", type=int, nargs="?", default=5, metavar="N", help="Amount to increase (default: 5)")

    dn = sub.add_parser("down", help="Decrease SmartShift threshold (less ratchet)")
    dn.add_argument("step", type=int, nargs="?", default=5, metavar="N", help="Amount to decrease (default: 5)")

    args = parser.parse_args()

    if args.command == "enumerate":
        cmd_enumerate()
        return

    # All other commands need a connected device
    try:
        dev, dev_idx, info = find_device(
            pid_override=args.pid,
            dev_idx_override=args.dev_idx,
            verbose=args.verbose,
        )
    except DeviceNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        print(
            f"Error opening device: {e}\n"
            "  Check: System Settings > Privacy & Security > Input Monitoring",
            file=sys.stderr,
        )
        sys.exit(1)

    pid = info["product_id"]
    name = KNOWN_PIDS.get(pid, f"PID 0x{pid:04X}")
    if args.verbose:
        print(f"Connected: {name} via dev_idx=0x{dev_idx:02X}")

    try:
        ss_idx, is_enhanced = discover_smartshift(dev, dev_idx, verbose=args.verbose)

        if args.command == "status":
            cmd_status(dev, dev_idx, ss_idx, is_enhanced, verbose=args.verbose)
        elif args.command == "ratchet":
            if args.state == "on":
                cmd_ratchet_on(dev, dev_idx, ss_idx, is_enhanced, verbose=args.verbose)
            else:
                cmd_ratchet_off(dev, dev_idx, ss_idx, is_enhanced, verbose=args.verbose)
        elif args.command == "toggle":
            cmd_toggle(dev, dev_idx, ss_idx, is_enhanced, verbose=args.verbose)
        elif args.command == "smartshift":
            cmd_smartshift(dev, dev_idx, ss_idx, is_enhanced, args.threshold, verbose=args.verbose)
        elif args.command == "up":
            cmd_nudge(dev, dev_idx, ss_idx, is_enhanced, +args.step, verbose=args.verbose)
        elif args.command == "down":
            cmd_nudge(dev, dev_idx, ss_idx, is_enhanced, -args.step, verbose=args.verbose)

    except HIDPPError as e:
        print(f"HID++ error: {e}", file=sys.stderr)
        sys.exit(1)
    except UnsupportedError as e:
        print(f"Unsupported: {e}", file=sys.stderr)
        sys.exit(1)
    except TimeoutError as e:
        print(f"Timeout: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        dev.close()


if __name__ == "__main__":
    main()
