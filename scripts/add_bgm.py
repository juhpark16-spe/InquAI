"""시연 영상에 배경음악 깔기 (나레이션이 나올 때 음악이 저절로 작아짐).

    .venv\\Scripts\\python scripts\\add_bgm.py --bgm deliverables/bgm/곡.mp3
        → deliverables/InquAI_시연영상_BGM.mp4 (원본 영상은 그대로)

- 곡이 영상보다 짧으면 3초씩 겹쳐(crossfade) 이어 붙입니다.
- 음악은 먼저 --level(LUFS)로 맞추고, 나레이션이 나오면 sidechain 압축으로 더 작아집니다.
- 처음 2초는 서서히 커지고, 마지막 5초는 서서히 작아집니다.
- 영상은 다시 인코딩하지 않고 그대로 복사합니다 (몇 초 걸림).
"""
from __future__ import annotations

import argparse
import math
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def duration(p: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def loudness(p: Path) -> float:
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-vn", "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", default=str(ROOT / "deliverables" / "InquAI_시연영상.mp4"))
    ap.add_argument("--bgm", required=True, help="배경음악 파일 (mp3 등)")
    ap.add_argument("--out", default=str(ROOT / "deliverables" / "InquAI_시연영상_BGM.mp4"))
    ap.add_argument("--level", type=float, default=-31.0, help="음악 기본 크기 LUFS (나레이션 약 -17). 작을수록 조용")
    ap.add_argument("--duck", type=float, default=4.0, help="나레이션 때 줄이는 정도 (sidechain ratio)")
    ap.add_argument("--xfade", type=float, default=3.0, help="곡을 이어 붙일 때 겹치는 초")
    a = ap.parse_args()

    video, bgm, out = Path(a.video), Path(a.bgm), Path(a.out)
    vdur, bdur = duration(video), duration(bgm)
    gain = a.level - loudness(bgm)
    n = max(1, math.ceil((vdur + 1) / (bdur - a.xfade)))

    # 곡 n번을 crossfade로 잇기 → 영상 길이로 자르기 → 크기 맞춤 → 페이드
    parts = [f"[{i + 1}:a]aformat=sample_rates=48000:channel_layouts=stereo[b{i}]" for i in range(n)]
    chain, last = [], "b0"
    for i in range(1, n):
        chain.append(f"[{last}][b{i}]acrossfade=d={a.xfade}:c1=tri:c2=tri[x{i}]")
        last = f"x{i}"
    fo = max(0.0, vdur - 5)
    music = (f"[{last}]atrim=0:{vdur:.3f},asetpts=N/SR/TB,volume={gain:.2f}dB,"
             f"afade=t=in:d=2,afade=t=out:st={fo:.3f}:d=5[m]")
    voice = "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[v1][key]"
    duck = f"[m][key]sidechaincompress=threshold=0.02:ratio={a.duck}:attack=30:release=600[md]"
    mix = "[v1][md]amix=inputs=2:duration=first:normalize=0[aout]"
    fc = ";".join(parts + chain + [music, voice, duck, mix])

    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video)]
    for _ in range(n):
        cmd += ["-i", str(bgm)]
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    print(f"[완성] {out} · 곡 {bgm.name} {n}번 이음 · 음악 {gain:+.1f}dB · {out.stat().st_size / 1e6:.1f}MB")


if __name__ == "__main__":
    main()
