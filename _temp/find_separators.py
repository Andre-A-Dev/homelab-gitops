#!/usr/bin/env python3
"""Find black and tape-noise separators in a digitized video.

Runs one ffmpeg pass (signalstats per frame) and prints the separators
plus the segments between them, ready to use as -ss/-to for ffmpeg.

Usage: find_separators.py VIDEO [MIN_SECONDS]
       MIN_SECONDS: shortest separator to report (default 0.5)
"""
import subprocess
import sys

# A frame counts as black when it is dark and has little contrast.
BLACK_MAX_YAVG = 25
BLACK_MAX_SPREAD = 20
# Tape noise ("snow") has no colour and changes completely every frame.
NOISE_MAX_SAT = 3
NOISE_MIN_YDIF = 25
# Separator frames closer than this are merged into one separator.
MERGE_GAP = 1.0


def fmt(t):
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def frames(path):
    """Yield (time, stats) per frame from ffmpeg's metadata output."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
        "-i", path, "-an",
        "-vf", "signalstats,metadata=mode=print:file=/dev/stdout",
        "-f", "null", "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
    t, stats = None, {}
    for line in proc.stdout:
        if line.startswith("frame:"):
            if t is not None:
                yield t, stats
            t, stats = float(line.split("pts_time:")[1]), {}
        elif line.startswith("lavfi.signalstats."):
            key, _, value = line[len("lavfi.signalstats."):].strip().partition("=")
            stats[key] = float(value)
    if t is not None:
        yield t, stats
    if proc.wait() != 0:
        sys.exit(f"ffmpeg failed with exit code {proc.returncode}")


def kind(s):
    if s["YAVG"] < BLACK_MAX_YAVG and s["YHIGH"] - s["YLOW"] < BLACK_MAX_SPREAD:
        return "black"
    if s["SATAVG"] < NOISE_MAX_SAT and s["YDIF"] > NOISE_MIN_YDIF:
        return "noise"
    return None


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    path = sys.argv[1]
    min_len = float(sys.argv[2]) if len(sys.argv) == 3 else 0.5

    runs, cur, end = [], None, 0.0
    for t, s in frames(path):
        end = t
        k = kind(s)
        if not k:
            continue
        if cur and t - cur["end"] <= MERGE_GAP:
            cur["end"] = t
            cur["kinds"].add(k)
        else:
            if cur:
                runs.append(cur)
            cur = {"start": t, "end": t, "kinds": {k}}
    if cur:
        runs.append(cur)
    runs = [r for r in runs if r["end"] - r["start"] >= min_len]

    print(f"Separators >= {min_len} s:")
    for r in runs:
        print(f"  {fmt(r['start'])} - {fmt(r['end'])}  "
              f"{r['end'] - r['start']:5.1f} s  {'+'.join(sorted(r['kinds']))}")

    print("\nSegments (use as -ss / -to):")
    bounds = [0.0] + [x for r in runs for x in (r["start"], r["end"])] + [end]
    n = 0
    for a, b in zip(bounds[0::2], bounds[1::2]):
        if b - a < 1.0:
            continue
        n += 1
        print(f"  #{n:<3} -ss {fmt(a)} -to {fmt(b)}  ({(b - a) / 60:5.1f} min)")


if __name__ == "__main__":
    main()
