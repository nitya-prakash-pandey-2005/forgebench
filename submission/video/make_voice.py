"""Narration for the demo video: one mp3 per scene (edge-tts, en-IN neural voice) plus durations.json.

usage: .venv/Scripts/python.exe submission/video/make_voice.py
"""
import asyncio
import json
import re
import subprocess
from pathlib import Path

import edge_tts
import imageio_ffmpeg

HERE = Path(__file__).parent
OUT = HERE.parent.parent / "out" / "video"
VOICE, RATE = "en-IN-PrabhatNeural", "+2%"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def duration(mp3: Path) -> float:
    err = subprocess.run([FFMPEG, "-i", str(mp3)], capture_output=True, text=True).stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err).groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    durs = {}
    for sc in json.loads((HERE / "scenes.json").read_text(encoding="utf-8")):
        mp3 = OUT / f"{sc['id']}.mp3"
        await edge_tts.Communicate(sc["say"], VOICE, rate=RATE).save(str(mp3))
        durs[sc["id"]] = round(duration(mp3), 3)
        print(sc["id"], durs[sc["id"]])
    (OUT / "durations.json").write_text(json.dumps(durs, indent=1))
    print("total", round(sum(durs.values()), 1))


asyncio.run(main())
