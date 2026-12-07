"""녹화본 + 나레이션 → 시연 영상 mp4 (docs/demo_narration.md).

scripts/record_demo.mjs 가 남긴 timeline.json(창별 녹화 파일, 컷마다 방송 구간)을 읽어
1. (--cards 일 때만) 장면이 바뀔 때 제목 화면(2초)을 넣고
2. 컷마다 녹화 구간을 잘라 이어 붙인 뒤
3. 컷 음성(deliverables/demo_audio/<컷>.mp3)을 그 컷이 시작하는 자리에 얹습니다.

    .venv\\Scripts\\python scripts\\make_demo_video.py --rec deliverables\\demo_rec --out deliverables\\InquAI_시연영상.mp4

ffmpeg 가 PATH 에 있어야 합니다. 화면이 거의 멈춰 있어 1440×900 · 5분대도 수십 MB 안팎 (제출 기준 100MB 이하).
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "deliverables" / "demo_audio"
W, H, FPS = 1440, 900, 25
FONT = "C\\:/Windows/Fonts/malgunbd.ttf"
FONT_REG = "C\\:/Windows/Fonts/malgun.ttf"
AUDIO_LEAD = 0.3   # 컷 화면이 시작되고 음성이 나오기까지 (초)

# 이 컷 앞에 제목 화면: (큰 글씨, 작은 글씨)
CARDS = {
    "s01_1": ("InquAI 시연", "쇼핑몰 고객 문의 자동 분석·처리 AI 에이전트"),
    "s02_1": ("장면 2 · AI 자동 답변", "FAQ로 답할 수 있는 문의는 바로 답한다"),
    "s03_1": ("장면 3 · 위험한 문의", "급하거나 AI를 조종하려는 글은 상담원에게"),
    "s04_1": ("장면 4 · 처리가 필요한 요청", "취소는 AI가 하지 않고 초안으로 넘긴다"),
    "s04_3": ("장면 4-2 · 파손 문의", "사진과 함께 접수"),
    "s05_1": ("장면 5 · 상담원 처리", "한 화면에서 확인하고 승인·발송"),
    "s06_1": ("장면 6 · 고객 확인", ""),
    "s07_1": ("장면 7 · AI 개선", "상담원의 수정이 AI를 좋게 만든다"),
    "s08_1": ("장면 8 · 관리자 대시보드", ""),
    "s09_1": ("마무리", ""),
}
CARD_SEC = {"s01_1": 3.0}


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"ffmpeg 실패: {' '.join(cmd[:6])} …\n{r.stderr[-1500:]}")


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out)


def esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%").replace(",", "\\,")


ENC = ["-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p", "-r", str(FPS), "-an"]


def zoom_filter(z: dict, pad: float = 40, ease: float = 0.6) -> str:
    """z = {at, x, y, w, h} (컷 시작부터 초, 화면 좌표): at 부터 ease 초 동안 그 영역으로 부드럽게 확대"""
    rw, rh = z["w"] + 2 * pad, z["h"] + 2 * pad
    zmax = max(1.0, min(2.2, W / rw, H / rh))
    cx, cy = z["x"] + z["w"] / 2, z["y"] + z["h"] / 2
    p = f"clip((in/{FPS}-{z['at']:.3f})/{ease},0,1)"
    zz = f"(1+{zmax - 1:.4f}*{p})"
    # zoompan: 프레임마다 확대 배율·위치를 바꿈 (배율 1이면 원래 화면). x·y는 확대된 영역의 왼쪽 위
    return (f"zoompan=z='{zz}':x='clip({cx:.1f}-iw/zoom/2,0,iw-iw/zoom)':y='clip({cy:.1f}-ih/zoom/2,0,ih-ih/zoom)'"
            f":d=1:s={W}x{H}:fps={FPS}")


def make_card(title: str, sub: str, sec: float, out: Path) -> None:
    draw = (f"drawtext=fontfile='{FONT}':text='{esc(title)}':fontsize=64:fontcolor=0x1e1b4b:"
            f"x=(w-text_w)/2:y=(h-text_h)/2-40")
    if sub:
        draw += (f",drawtext=fontfile='{FONT_REG}':text='{esc(sub)}':fontsize=34:fontcolor=0x4f46e5:"
                 f"x=(w-text_w)/2:y=(h-text_h)/2+50")
    draw += f",fade=t=in:st=0:d=0.3,fade=t=out:st={sec - 0.3}:d=0.3"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0xeef0fb:s={W}x{H}:r={FPS}:d={sec}", "-vf", draw, *ENC, str(out)])


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--rec", type=Path, required=True, help="record_demo.mjs 의 --out 폴더")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cards", action="store_true", help="장면이 바뀔 때 2초 제목 화면 넣기 (기본: 넣지 않음)")
    a = p.parse_args()
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg 가 없습니다")
    data = json.loads((a.rec / "timeline.json").read_text(encoding="utf-8"))
    videos = {k: Path(v) for k, v in data["videos"].items()}

    work = Path(tempfile.mkdtemp(prefix="demo_video_"))
    parts: list[Path] = []
    voice: list[tuple[Path, float]] = []   # (음성, 시작 초)
    t = 0.0
    for i, c in enumerate(data["timeline"]):
        if a.cards and c["id"] in CARDS:
            title, sub = CARDS[c["id"]]
            card = work / f"{i:02d}_card.mp4"
            make_card(title, sub, CARD_SEC.get(c["id"], 2.0), card)
            parts.append(card)
            t += duration(card)
        seg = work / f"{i:02d}_{c['id']}.mp4"
        length = c["end"] - c["start"]
        vf = f"scale={W}:{H},fps={FPS}"
        if c.get("zoom"):
            vf += "," + zoom_filter(c["zoom"])
        run(["ffmpeg", "-y", "-ss", f"{c['start']:.3f}", "-i", str(videos[c["win"]]), "-t", f"{length:.3f}",
             "-vf", vf, *ENC, str(seg)])
        mp3 = AUDIO / f"{c['id']}.mp3"
        if mp3.exists():
            voice.append((mp3, t + c.get("audio", 0) + AUDIO_LEAD))   # pre 동작이 있으면 그만큼 늦게
        else:
            print(f"[경고] 음성 없음: {mp3.name}")
        parts.append(seg)
        t += duration(seg)
        print(f"{c['id']:7s} {c['win']:8s} {length:5.1f}초  누적 {t:6.1f}초")

    lst = work / "list.txt"
    lst.write_text("".join(f"file '{x.as_posix()}'\n" for x in parts), encoding="utf-8")
    silent = work / "video.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(silent)])

    inputs, chains = [], []
    for k, (mp3, start) in enumerate(voice):
        inputs += ["-i", str(mp3)]
        ms = int(start * 1000)
        chains.append(f"[{k + 1}:a]aresample=48000,adelay={ms}|{ms}[a{k}]")
    mix = ";".join(chains) + ";" + "".join(f"[a{k}]" for k in range(len(voice))) + \
        f"amix=inputs={len(voice)}:normalize=0:dropout_transition=0,apad[aout]"
    a.out.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-i", str(silent), *inputs, "-filter_complex", mix, "-map", "0:v", "-map", "[aout]",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(a.out)])
    size = a.out.stat().st_size / 1e6
    print(f"[완성] {a.out} · {duration(a.out) / 60:.1f}분 · {size:.1f}MB")
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
