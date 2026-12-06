"""Joins recorded frames (out/video/frames/list.ffconcat) and the per-scene narration into submission/ForgeBench_Demo.mp4.

usage: .venv/Scripts/python.exe submission/video/mux.py
"""
import json
import subprocess
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parents[2]
V = ROOT / "out" / "video"
OUT = ROOT / "submission" / "ForgeBench_Demo.mp4"
ff = imageio_ffmpeg.get_ffmpeg_exe()
m = json.loads((V / "marks.json").read_text())

cmd = [ff, "-y", "-f", "concat", "-safe", "0", "-i", str(V / "frames" / "list.ffconcat")]
for mk in m["marks"]:
    cmd += ["-i", str(V / f"{mk['id']}.mp3")]
parts, labels = [], []
for i, mk in enumerate(m["marks"], start=1):
    ms = int(round(mk["audio"] * 1000))
    parts.append(f"[{i}:a]aresample=48000,adelay={ms}|{ms}[a{i}]")
    labels.append(f"[a{i}]")
fade_out = max(0.0, m["total"] - 1.2)
parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0,apad,atrim=0:{m['total']:.3f},loudnorm=I=-16:TP=-1.5[aout]")
parts.append(f"[0:v]fps=30,scale=1920:1080:flags=lanczos,format=yuv420p,fade=t=in:st=0:d=0.8,fade=t=out:st={fade_out:.2f}:d=1.2[vout]")
cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", "-t", f"{m['total']:.3f}", str(OUT)]
subprocess.run(cmd, check=True, capture_output=True)
print(OUT, round(OUT.stat().st_size / 1e6, 1), "MB")
