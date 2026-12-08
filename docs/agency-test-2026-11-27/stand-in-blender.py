#!/usr/bin/env python3
"""Stand-in Blender: accepts the exact arguments the product passes and writes
the two files it validates. Proves the orchestration path, not rendering quality."""
import sys, os, zlib, struct

args = sys.argv[1:]
expected = {"--factory-startup", "--disable-autoexec", "--background",
            "--python-exit-code", "1", "--python"}
if not expected.issubset(set(args)):
    sys.stderr.write("missing expected flags: " + str(expected - set(args)) + "\n")
    sys.exit(2)
if "--" not in args:
    sys.stderr.write("no scene arguments\n")
    sys.exit(3)
tail = args[args.index("--") + 1:]
if len(tail) != 2:
    sys.stderr.write(f"expected scene.json and outdir, got {tail}\n")
    sys.exit(4)
scene_path, outdir = tail
if not os.path.isfile(scene_path):
    sys.stderr.write("scene.json missing\n")
    sys.exit(5)
import json
scene = json.load(open(scene_path))
os.makedirs(outdir, exist_ok=True)
open(os.path.join(outdir, "scene.blend"), "wb").write(b"BLENDER-v300" + b"\x00" * 4000)
def chunk(t, d):
    c = t + d
    return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)
raw = b"".join(b"\x00" + b"\x1b\x2a\x4a" * 4 for _ in range(4))
png = (b"\x89PNG\r\n\x1a\n"
       + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(raw))
       + chunk(b"IEND", b""))
open(os.path.join(outdir, "render.png"), "wb").write(png)
print(f"rendered {len(scene.get('objects', []))} objects", flush=True)
sys.exit(0)
