#!/usr/bin/env python3
"""network-health — check this host's own network, no peer needed.

Measures the default route, the WLAN radio (WLAN hosts only), latency, loss
and jitter toward the gateway and the internet, DNS lookup time per resolver
and, on request, internet throughput. Unlike network-quality.sh, which tests
a path toward the iperf3 server on Mnemosyne, every target here exists for
any host: the gateway, a public anycast address, the resolvers.

  network-health                      print a report
  network-health --count 300          longer ping run (300 x 0.2 s = 1 min)
  network-health --throughput         add a download/upload test (Cloudflare)
  network-health --write-metrics      also write network_health.prom (root)

The systemd timer (shared/systemd/network-health.timer) runs it with
--write-metrics every 5 minutes. Throughput is never part of that run: it
loads the link it measures and depends on a third party.

Requires ping (iputils); iw is optional (WLAN BSSID, band, bitrate). The
grades in the report are a quick read, not alerts; the alert rules carry
their own thresholds.
"""

import argparse
import os
import random
import re
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

INTERNET_TARGET = "1.1.1.1"
# Pi-hole: Boreas in the home network and Zephyros in the remote network
# both sit at .78, so one address reaches the local Pi-hole at either site.
PIHOLE = "192.168.1.11"
EXTERNAL_DNS = "1.1.1.1"
DNS_NAME = "example.com"
DNS_QUERIES = 5
DNS_TIMEOUT = 2.0

PING_COUNT = 50          # 50 x 0.2 s = 10 s per target, both run in parallel
PING_INTERVAL = 0.2      # the lowest interval iputils allows without root

TEXTFILE_DIRS = (
    "/var/lib/node_exporter/textfile_collector",  # node-exporter containers
    "/var/lib/prometheus/node-exporter",          # Debian package (Eos)
)
TEXTFILE_NAME = "network_health.prom"

THROUGHPUT_DOWN_URL = "https://speed.cloudflare.com/__down?bytes={}"
THROUGHPUT_UP_URL = "https://speed.cloudflare.com/__up"
THROUGHPUT_DOWN_BYTES = 25_000_000
THROUGHPUT_UP_BYTES = 10_000_000
USER_AGENT = "network-health"

# Report grades: (warn, bad), higher is worse unless noted.
GRADE = {
    "gateway_loss": (0.005, 0.02),
    "gateway_rtt": (0.010, 0.050),
    "internet_loss": (0.01, 0.05),
    "internet_rtt": (0.040, 0.100),
    "jitter": (0.005, 0.020),
    "dns_time": (0.100, 0.500),
    "wlan_signal": (-67, -75),     # dBm, lower is worse
}

OK, WARN, BAD = "OK", "WARN", "BAD"


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
class Out:
    def __init__(self):
        tty = sys.stdout.isatty()
        self.c = {
            OK: "\033[0;32m" if tty else "",
            WARN: "\033[0;33m" if tty else "",
            BAD: "\033[0;31m" if tty else "",
            "dim": "\033[2m" if tty else "",
            "head": "\033[0;36m" if tty else "",
            "reset": "\033[0m" if tty else "",
        }
        self.findings = []  # (grade, text)

    def hr(self):
        print(f"{self.c['dim']}{'─' * 64}{self.c['reset']}")

    def line(self, label, text, grade=None, finding=None):
        mark = ""
        if grade:
            mark = f"  {self.c[grade]}{grade}{self.c['reset']}"
            if grade != OK and finding:
                self.findings.append((grade, finding))
        print(f" {label:<10} {text}{mark}")

    def note(self, text):
        print(f" {'':<10} {self.c['dim']}{text}{self.c['reset']}")


def grade(value, key):
    warn, bad = GRADE[key]
    if warn < bad:  # higher is worse
        return BAD if value >= bad else WARN if value >= warn else OK
    return BAD if value <= bad else WARN if value <= warn else OK


def ms(seconds):
    return f"{seconds * 1000:.1f} ms"


# --------------------------------------------------------------------------
# Route and interface
# --------------------------------------------------------------------------
def default_route():
    """(interface, gateway) of the main table's default route, or None."""
    best = None
    with open("/proc/net/route") as f:
        next(f)
        for row in f:
            iface, dest, gw, flags, _, _, metric = row.split()[:7]
            # RTF_UP | RTF_GATEWAY
            if dest != "00000000" or int(flags, 16) & 0x3 != 0x3:
                continue
            if best is None or int(metric) < best[2]:
                best = (iface, socket.inet_ntoa(struct.pack("<L", int(gw, 16))), int(metric))
    return best[:2] if best else None


def link_speed(iface):
    """Negotiated speed in Mbit/s for wired links, None where unknown."""
    try:
        with open(f"/sys/class/net/{iface}/speed") as f:
            speed = int(f.read().strip())
    except (OSError, ValueError):  # WLAN and down links reject the read
        return None
    return speed if speed > 0 else None


def is_wireless(iface):
    return os.path.isdir(f"/sys/class/net/{iface}/wireless")


# --------------------------------------------------------------------------
# WLAN
# --------------------------------------------------------------------------
def wlan_proc_signal(iface):
    """Signal level in dBm from /proc/net/wireless (no iw needed)."""
    try:
        with open("/proc/net/wireless") as f:
            for row in f.readlines()[2:]:
                name, _, rest = row.partition(":")
                if name.strip() == iface:
                    return float(rest.split()[2].rstrip("."))
    except (OSError, IndexError, ValueError):
        pass
    return None


def wlan_iw(iface):
    """Parse `iw dev <iface> link`; {} when iw is missing or not connected."""
    iw = shutil.which("iw", path=os.environ.get("PATH", "") + ":/usr/sbin:/sbin")
    if not iw:
        return {}
    res = subprocess.run([iw, "dev", iface, "link"], capture_output=True, text=True,
                         timeout=5, env={**os.environ, "LC_ALL": "C"})
    info = {}
    patterns = {
        "bssid": r"Connected to ([0-9a-f:]{17})",
        "ssid": r"SSID: (.+)",
        "freq": r"freq: ([\d.]+)",
        "signal": r"signal: (-?\d+) dBm",
        "rx_bitrate": r"rx bitrate: ([\d.]+) MBit/s",
        "tx_bitrate": r"tx bitrate: ([\d.]+) MBit/s",
    }
    for key, pattern in patterns.items():
        m = re.search(pattern, res.stdout)
        if m:
            info[key] = m.group(1).strip()
    if info:
        res = subprocess.run([iw, "dev", iface, "get", "power_save"], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C"})
        m = re.search(r"Power save: (on|off)", res.stdout)
        if m:
            info["power_save"] = m.group(1)
    return info


def band(freq_mhz):
    if freq_mhz < 3000:
        return "2.4 GHz"
    return "5 GHz" if freq_mhz < 5925 else "6 GHz"


# --------------------------------------------------------------------------
# Ping
# --------------------------------------------------------------------------
def start_ping(addr, count):
    deadline = int(count * PING_INTERVAL) + 5
    return subprocess.Popen(
        ["ping", "-n", "-q", "-c", str(count), "-i", str(PING_INTERVAL),
         "-W", "1", "-w", str(deadline), addr],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**os.environ, "LC_ALL": "C"})


def finish_ping(proc):
    """Summary dict; exit code ignored, ping exits 1 when a reply is missing."""
    out, _ = proc.communicate()
    sent = re.search(r"(\d+) packets transmitted, (\d+) received", out)
    if not sent or int(sent.group(1)) == 0:
        return {"error": out.strip().splitlines()[-1] if out.strip() else "no output"}
    tx, rx = int(sent.group(1)), int(sent.group(2))
    result = {"sent": tx, "received": rx, "loss": (tx - rx) / tx}
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
    if rtt:
        _, avg, mx, mdev = (float(v) / 1000 for v in rtt.groups())
        result.update(avg=avg, max=mx, mdev=mdev)
    return result


# --------------------------------------------------------------------------
# DNS — a plain A query over UDP, so every host measures the same way
# (Eos has no dig) and each resolver is asked directly, not via the stub.
# --------------------------------------------------------------------------
def resolv_conf_servers():
    servers = []
    try:
        with open("/etc/resolv.conf") as f:
            for row in f:
                parts = row.split()
                if len(parts) >= 2 and parts[0] == "nameserver" and ":" not in parts[1]:
                    servers.append(parts[1])
    except OSError:
        pass
    return servers


def dns_servers():
    """[(address, role)], first role wins when an address repeats."""
    candidates = [(s, "system") for s in resolv_conf_servers()]
    candidates += [(PIHOLE, "pihole"), (EXTERNAL_DNS, "external")]
    seen, servers = set(), []
    for addr, role in candidates:
        if addr not in seen:
            seen.add(addr)
            servers.append((addr, role))
    return servers


def dns_query(server, name):
    """Seconds until a NOERROR answer with records, None on failure."""
    qid = random.randrange(65536)
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.rstrip(".").split("."))
    packet = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + qname + b"\0" + struct.pack(">HH", 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(DNS_TIMEOUT)
        try:
            s.connect((server, 53))
            start = time.monotonic()
            s.send(packet)
            while True:
                data = s.recv(4096)
                if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == qid:
                    break
            elapsed = time.monotonic() - start
        except OSError:  # timeout, unreachable, refused
            return None
    rcode = data[3] & 0x0F
    answers = struct.unpack(">H", data[6:8])[0]
    return elapsed if rcode == 0 and answers > 0 else None


def measure_dns(server):
    times = [dns_query(server, DNS_NAME) for _ in range(DNS_QUERIES)]
    ok = [t for t in times if t is not None]
    return {"success": len(ok) / len(times), "median": statistics.median(ok) if ok else None}


# --------------------------------------------------------------------------
# Throughput (manual only)
# --------------------------------------------------------------------------
def throughput_down():
    req = urllib.request.Request(THROUGHPUT_DOWN_URL.format(THROUGHPUT_DOWN_BYTES),
                                 headers={"User-Agent": USER_AGENT})
    start, got = time.monotonic(), 0
    with urllib.request.urlopen(req, timeout=60) as resp:
        while chunk := resp.read(65536):
            got += len(chunk)
    return got * 8 / (time.monotonic() - start)


def throughput_up():
    body = os.urandom(THROUGHPUT_UP_BYTES)
    req = urllib.request.Request(THROUGHPUT_UP_URL, data=body, method="POST",
                                 headers={"User-Agent": USER_AGENT,
                                          "Content-Type": "application/octet-stream"})
    start = time.monotonic()
    with urllib.request.urlopen(req, timeout=120) as resp:
        resp.read()
    return len(body) * 8 / (time.monotonic() - start)


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------
class Metrics:
    def __init__(self):
        self.families = {}  # name -> (help, [(labels, value)])

    def add(self, name, help_text, value, **labels):
        self.families.setdefault(name, (help_text, []))[1].append((labels, value))

    def render(self):
        lines = []
        for name, (help_text, samples) in self.families.items():
            lines.append(f"# HELP {name} {help_text}")
            lines.append(f"# TYPE {name} gauge")
            for labels, value in samples:
                lbl = ",".join(f'{k}="{v}"' for k, v in labels.items())
                lines.append(f"{name}{{{lbl}}} {value}" if lbl else f"{name} {value}")
        return "\n".join(lines) + "\n"


def textfile_dir():
    for d in TEXTFILE_DIRS:
        if os.path.isdir(d):
            return d
    return None


def write_metrics(metrics, directory):
    """Atomic write: temp file in the same directory, then rename."""
    fd, tmp = tempfile.mkstemp(prefix=".network_health.", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(metrics.render())
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(directory, TEXTFILE_NAME))
    except BaseException:
        os.unlink(tmp)
        raise


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def report_ping(out, metrics, label, target, addr, res):
    if "error" in res:
        # No statistics at all ("Network is unreachable"): count it as full
        # loss, so an alert sees the outage instead of a missing series.
        metrics.add("network_health_ping_loss_ratio", "Share of ping replies lost (0-1)",
                    1, target=target, address=addr)
        out.line(label, f"{addr:<16} ping failed: {res['error']}", BAD, f"{label} ping failed")
        return
    loss = res["loss"]
    metrics.add("network_health_ping_loss_ratio", "Share of ping replies lost (0-1)",
                round(loss, 4), target=target, address=addr)
    if "avg" not in res:
        out.line(label, f"{addr:<16} loss {loss * 100:.0f} %, no replies", BAD, f"{label}: no replies")
        return
    for stat, help_text in (("avg", "Mean ping round-trip time"),
                            ("max", "Highest ping round-trip time"),
                            ("mdev", "Ping round-trip deviation (jitter)")):
        metrics.add(f"network_health_ping_rtt_{stat}_seconds", help_text,
                    res[stat], target=target, address=addr)
    grades = [grade(loss, f"{target}_loss"), grade(res["avg"], f"{target}_rtt"),
              grade(res["mdev"], "jitter")]
    worst = BAD if BAD in grades else WARN if WARN in grades else OK
    out.line(label,
             f"{addr:<16} loss {loss * 100:.1f} %  avg {ms(res['avg'])}  "
             f"max {ms(res['max'])}  jitter {ms(res['mdev'])}",
             worst,
             f"{label}: loss {loss * 100:.1f} %, avg {ms(res['avg'])}, jitter {ms(res['mdev'])}")


def main():
    parser = argparse.ArgumentParser(
        description="Check this host's network: route, WLAN, gateway and "
                    "internet latency/loss/jitter, DNS, optional throughput.")
    parser.add_argument("--count", type=int, default=PING_COUNT,
                        help=f"pings per target, {PING_INTERVAL} s apart (default {PING_COUNT})")
    parser.add_argument("--throughput", action="store_true",
                        help="add a download/upload test against speed.cloudflare.com "
                             f"({THROUGHPUT_DOWN_BYTES // 1_000_000} MB down, "
                             f"{THROUGHPUT_UP_BYTES // 1_000_000} MB up)")
    parser.add_argument("--write-metrics", action="store_true",
                        help=f"write {TEXTFILE_NAME} to the node_exporter textfile directory "
                             "(needs root)")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be at least 1")

    metrics_dir = None
    if args.write_metrics:
        metrics_dir = textfile_dir()
        if not metrics_dir:
            sys.exit(f"network-health: no textfile directory found ({', '.join(TEXTFILE_DIRS)})")
        if not os.access(metrics_dir, os.W_OK):
            sys.exit(f"network-health: {metrics_dir} is not writable (run as root)")

    started = time.time()
    out, metrics = Out(), Metrics()
    out.hr()
    print(f" {out.c['head']}network-health{out.c['reset']}  {socket.gethostname()}  "
          f"{time.strftime('%Y-%m-%d %H:%M:%S')}")
    out.hr()

    route = default_route()
    pings = {}
    if route:
        iface, gateway = route
        pings["gateway"] = (gateway, start_ping(gateway, args.count))
    pings["internet"] = (INTERNET_TARGET, start_ping(INTERNET_TARGET, args.count))

    # Route
    if route:
        wireless = is_wireless(iface)
        speed = link_speed(iface)
        kind = "WLAN" if wireless else f"wired, {speed} Mbit/s" if speed else "wired"
        out.line("Route", f"{iface} ({kind}) via {gateway}")
        metrics.add("network_health_route_info", "Default route of this host (1 = present)", 1,
                    interface=iface, gateway=gateway, wireless=str(wireless).lower())
    else:
        wireless = False
        out.line("Route", "no default route", BAD, "no default route")

    # WLAN
    if route and wireless:
        info = wlan_iw(iface)
        signal = float(info["signal"]) if "signal" in info else wlan_proc_signal(iface)
        if signal is None:
            out.line("WLAN", "not connected", BAD, "WLAN not connected")
        else:
            metrics.add("network_health_wlan_signal_dbm", "WLAN signal level", signal, interface=iface)
            parts = [f"{signal:.0f} dBm"]
            if "freq" in info:
                freq = float(info["freq"])
                parts.append(f"{band(freq)} ({freq:.0f} MHz)")
                metrics.add("network_health_wlan_info",
                            "Access point this host is associated with (1)", 1,
                            interface=iface, bssid=info.get("bssid", ""),
                            frequency_mhz=f"{freq:.0f}")
            for direction in ("rx", "tx"):
                if f"{direction}_bitrate" in info:
                    rate = float(info[f"{direction}_bitrate"])
                    metrics.add("network_health_wlan_bitrate_bits_per_second",
                                "WLAN link bitrate negotiated with the access point",
                                rate * 1e6, interface=iface, direction=direction)
            if "rx_bitrate" in info and "tx_bitrate" in info:
                parts.append(f"rx {float(info['rx_bitrate']):g} / tx {float(info['tx_bitrate']):g} Mbit/s")
            out.line("WLAN", "  ".join(parts), grade(signal, "wlan_signal"),
                     f"WLAN signal {signal:.0f} dBm")
            if "bssid" in info:
                out.note(f"SSID {info.get('ssid', '?')}  BSSID {info['bssid']}")
            if "power_save" in info:
                metrics.add("network_health_wlan_power_save",
                            "WLAN power save of the interface (1 = on)",
                            int(info["power_save"] == "on"), interface=iface)
                if info["power_save"] == "on":
                    out.note("power save on: sparse traffic, pings included, "
                             "waits for the radio to wake up")
            if not info:
                out.note("no link details from iw: signal from /proc/net/wireless")

    # DNS runs while the pings are in flight
    dns_results = [(addr, role, measure_dns(addr)) for addr, role in dns_servers()]

    # Ping
    for target, label in (("gateway", "Gateway"), ("internet", "Internet")):
        if target in pings:
            addr, proc = pings[target]
            report_ping(out, metrics, label, target, addr, finish_ping(proc))

    # DNS report
    for i, (addr, role, res) in enumerate(dns_results):
        label = "DNS" if i == 0 else ""
        metrics.add("network_health_dns_success_ratio",
                    f"Share of {DNS_QUERIES} A queries for {DNS_NAME} answered", res["success"],
                    server=addr, role=role)
        name = f"{addr} ({role})"
        if res["median"] is None:
            out.line(label, f"{name:<26} no answer", BAD, f"DNS {name}: no answer")
            continue
        metrics.add("network_health_dns_lookup_seconds",
                    "Median lookup time of the answered queries", res["median"],
                    server=addr, role=role)
        g = grade(res["median"], "dns_time")
        if res["success"] < 1 and g == OK:
            g = WARN
        ok_count = round(res["success"] * DNS_QUERIES)
        out.line(label, f"{name:<26} median {ms(res['median'])}  {ok_count}/{DNS_QUERIES} answered",
                 g, f"DNS {name}: median {ms(res['median'])}, {ok_count}/{DNS_QUERIES} answered")

    # Throughput, after the pings so it does not skew them
    if args.throughput:
        for direction, func in (("down", throughput_down), ("up", throughput_up)):
            try:
                bps = func()
            except OSError as e:  # URLError, timeouts, resets
                out.line("Throughput" if direction == "down" else "",
                         f"{direction}: failed ({e})", BAD, f"throughput {direction} failed")
                continue
            metrics.add("network_health_throughput_bits_per_second",
                        "Internet throughput against speed.cloudflare.com (manual runs only)",
                        round(bps), direction=direction)
            out.line("Throughput" if direction == "down" else "",
                     f"{direction:<4} {bps / 1e6:.1f} Mbit/s")
        if route and not wireless and link_speed(iface) == 100:
            out.note("100 Mbit/s link: the NIC caps the result")

    duration = time.time() - started
    metrics.add("network_health_run_duration_seconds", "Duration of the last run", round(duration, 2))
    metrics.add("network_health_last_run_timestamp_seconds", "Unix time of the last run", int(started))

    out.hr()
    bad = [t for g, t in out.findings if g == BAD]
    warn = [t for g, t in out.findings if g == WARN]
    if not out.findings:
        print(f" {out.c[OK]}All checks OK{out.c['reset']}  ({duration:.0f} s)")
    else:
        print(f" {len(bad)} bad, {len(warn)} warning(s)  ({duration:.0f} s)")
        for g, text in out.findings:
            print(f"   {out.c[g]}{g:<4}{out.c['reset']} {text}")

    if metrics_dir:
        write_metrics(metrics, metrics_dir)
        print(f" metrics written: {os.path.join(metrics_dir, TEXTFILE_NAME)}")


if __name__ == "__main__":
    main()
