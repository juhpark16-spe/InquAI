"""시연 영상 나레이션을 컷마다 mp3로 만듭니다 (Microsoft Edge TTS, 무료).

대본: docs/demo_narration.md 의 표 (컷 | 장면 | 화면에서 할 일 | 나레이션)
결과: deliverables/demo_audio/s01_1.mp3 ... + durations.csv (컷별 길이)

사용법 (프로젝트 폴더에서, PowerShell):
    .venv\\Scripts\\python -m pip install edge-tts
    .venv\\Scripts\\python scripts\\make_demo_tts.py
    .venv\\Scripts\\python scripts\\make_demo_tts.py --voice ko-KR-InJoonNeural
    .venv\\Scripts\\python scripts\\make_demo_tts.py --rate +5% --only s05_3 s09_2
    .venv\\Scripts\\python scripts\\make_demo_tts.py --list-voices
    발표 자료: .venv\\Scripts\\python scripts\\make_demo_tts.py --script docs/ppt_narration.md --out deliverables/ppt_audio
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT_MD = ROOT / "docs" / "demo_narration.md"
OUT_DIR = ROOT / "deliverables" / "demo_audio"

# TTS가 영어 약어를 어색하게 읽지 않도록 읽는 소리로 바꿉니다 (긴 것부터).
PRONOUNCE = [
    ("InquAI", "인큐에이아이"),
    ("FAQ", "에프에이큐"),
    ("LLM", "엘엘엠"),
    ("AI", "에이아이"),
]

ROW = re.compile(r"^\|\s*([sp]\d\d(?:_\d)?)\s*\|(.*)\|\s*([^|]+?)\s*\|\s*$", re.M)
PRON_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$", re.M)


def load_cuts(path: Path) -> list[tuple[str, str, str]]:
    """(컷, 장면 칸, 나레이션) 목록. 장면 칸이 숫자뿐이면 앞 컷의 장면 이름을 씁니다."""
    cuts, scene = [], ""
    for m in ROW.finditer(path.read_text(encoding="utf-8")):
        cells = [c.strip() for c in m.group(2).split("|")]
        if cells and not re.fullmatch(r"\d+(-\d+)?", cells[0]):
            scene = cells[0]
        cuts.append((m.group(1), scene, m.group(3)))
    return cuts


def load_pronounce(path: Path) -> list[tuple[str, str]]:
    """대본 md의 '## 읽는 소리' 표 (표기 | 읽는 소리). 없으면 기본값만"""
    text = path.read_text(encoding="utf-8")
    if "## 읽는 소리" not in text:
        return PRONOUNCE
    part = text.split("## 읽는 소리", 1)[1].split("\n## ", 1)[0]
    pairs = [(a, b) for a, b in PRON_ROW.findall(part) if a not in ("표기", "---")]
    extra = sorted(pairs, key=lambda x: -len(x[0]))
    return extra + [p for p in PRONOUNCE if p[0] not in dict(extra)]


def to_speech(text: str) -> str:
    for src, dst in PRONOUNCE:
        text = text.replace(src, dst)
    return text


def mp3_seconds(path: Path) -> float:
    # Edge TTS 기본 출력은 48kbps 고정 비트레이트 mp3입니다.
    return path.stat().st_size * 8 / 48_000


async def make_one(edge_tts, cut: str, text: str, voice: str, rate: str, out: Path) -> None:
    for attempt in range(3):
        try:
            await edge_tts.Communicate(to_speech(text), voice, rate=rate).save(str(out))
            return
        except Exception as e:  # 네트워크가 잠깐 끊기면 다시 시도
            if attempt == 2:
                raise
            print(f"  {cut}: 다시 시도 ({e})")
            await asyncio.sleep(2)


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--voice", default="ko-KR-SunHiNeural", help="여성 SunHi(기본) / 남성 InJoon")
    ap.add_argument("--rate", default="+0%", help="말 빠르기, 예: +5%%, -5%%")
    ap.add_argument("--only", nargs="*", help="이 컷만 다시 만들기, 예: s05_3")
    ap.add_argument("--script", default=None, help="대본 md (기본 docs/demo_narration.md)")
    ap.add_argument("--out", default=None, help="mp3 폴더 (기본 deliverables/demo_audio)")
    ap.add_argument("--list-voices", action="store_true", help="한국어 음성 목록 보기")
    args = ap.parse_args()

    try:
        import edge_tts
    except ImportError:
        print("edge-tts가 없습니다. 먼저 실행: .venv\\Scripts\\python -m pip install edge-tts")
        return 1

    if args.list_voices:
        for v in await edge_tts.list_voices():
            if v["Locale"].startswith("ko-"):
                print(v["ShortName"], v["Gender"])
        return 0

    global SCRIPT_MD, OUT_DIR, PRONOUNCE
    if args.script:
        SCRIPT_MD = (ROOT / args.script).resolve()
    if args.out:
        OUT_DIR = (ROOT / args.out).resolve()
    PRONOUNCE = load_pronounce(SCRIPT_MD)
    cuts = load_cuts(SCRIPT_MD)
    if args.only:
        cuts = [c for c in cuts if c[0] in set(args.only)]
    if not cuts:
        print("만들 컷이 없습니다. 컷 이름을 확인해 주세요.")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"음성 {args.voice}, 빠르기 {args.rate}, {len(cuts)}개 컷 → {OUT_DIR}")
    for cut, _, text in cuts:
        out = OUT_DIR / f"{cut}.mp3"
        await make_one(edge_tts, cut, text, args.voice, args.rate, out)
        print(f"  {cut}  {mp3_seconds(out):5.1f}초")

    # 길이 표는 항상 전체 컷 기준으로 다시 씁니다.
    rows, by_scene = [], {}
    for cut, scene, text in load_cuts(SCRIPT_MD):
        f = OUT_DIR / f"{cut}.mp3"
        sec = round(mp3_seconds(f), 1) if f.exists() else 0.0
        rows.append((cut, scene, sec, text))
        by_scene[scene] = by_scene.get(scene, 0.0) + sec
    with open(OUT_DIR / "durations.csv", "w", newline="", encoding="utf-8-sig") as fp:
        w = csv.writer(fp)
        w.writerow(["컷", "장면", "길이(초)", "나레이션"])
        w.writerows(rows)

    print("\n장면별 음성 길이 (녹화는 이보다 길어도 됩니다)")
    for scene, sec in by_scene.items():
        print(f"  {scene:<24} {sec:5.1f}초")
    total = sum(by_scene.values())
    print(f"  {'합계':<24} {total:5.1f}초 ({int(total // 60)}분 {int(total % 60)}초)")
    print(f"\n완료: {OUT_DIR}\\durations.csv")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
