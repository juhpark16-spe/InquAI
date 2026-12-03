"""부하 테스트를 사용자 수 단계별로 실행하고 결과를 표로 모음 (docs/load_test.md).

동시 사용자 수를 늘려 가며(기본 5 → 10 → 20 → 40 → 80) 단계마다 Locust를 정해진 시간 돌리고,
그동안 서버 프로세스의 CPU·메모리를 2초마다 잽니다. 결과: reports/load_test_<이름>.json · .md

실행 (Locust를 설치한 파이썬으로, 부하 테스트 서버가 켜진 뒤)
    python loadtest/run_steps.py --host http://127.0.0.1:8002 --pid <서버 PID> --label cpu
"""

import argparse
import csv
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports"


def sample(pid: int, stop: threading.Event, rows: list):
    p = psutil.Process(pid)
    procs = [p] + p.children(recursive=True)
    for q in procs:
        q.cpu_percent(None)
    while not stop.wait(2):
        try:
            cpu = sum(q.cpu_percent(None) for q in procs)
            mem = sum(q.memory_info().rss for q in procs) / 2**20
            rows.append((cpu, mem))
        except psutil.Error:
            break


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="http://127.0.0.1:8002")
    ap.add_argument("--pid", type=int, required=True, help="부하 테스트 서버의 프로세스 번호")
    ap.add_argument("--users", default="5,10,20,40,80")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--label", default="cpu")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    locust = Path(sys.executable).with_name("locust.exe" if sys.platform == "win32" else "locust")
    results = []
    for n in [int(x) for x in args.users.split(",")]:
        prefix = OUT / f"load_{args.label}_{n}"
        stop, rows = threading.Event(), []
        t = threading.Thread(target=sample, args=(args.pid, stop, rows), daemon=True)
        t.start()
        subprocess.run([str(locust), "-f", str(ROOT / "loadtest" / "locustfile.py"), "--host", args.host, "--headless",
                        "-u", str(n), "-r", str(max(1, n // 5)), "-t", f"{args.seconds}s", "--csv", str(prefix),
                        "--only-summary", "--loglevel", "WARNING"], check=False)
        stop.set(); t.join()
        step = {"users": n, "cpu_avg": round(sum(r[0] for r in rows) / max(1, len(rows))),
                "cpu_max": round(max((r[0] for r in rows), default=0)), "mem_max_mb": round(max((r[1] for r in rows), default=0)),
                "requests": {}}
        raw = Path(f"{prefix}_stats.csv").read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp949")   # Windows에서 Locust가 시스템 인코딩으로 씀
        if True:
            for r in csv.DictReader(text.splitlines()):
                step["requests"][r["Name"]] = {k: r[k] for k in ("Request Count", "Failure Count", "Median Response Time",
                                                                 "95%", "Max Response Time", "Requests/s")}
        results.append(step)
        print(json.dumps(step, ensure_ascii=False), flush=True)
        time.sleep(10)   # 초안(응답 뒤 8초)이 끝나도록 잠깐 쉼
    (OUT / f"load_test_{args.label}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# 부하 테스트 ({args.label}) — 단계마다 {args.seconds}초", "",
             "| 동시 사용자 | 문의 등록 중앙값 / 95% (ms) | 문의 등록 건수 (실패) | FAQ 추천 중앙값 / 95% (ms) | 전체 초당 요청 | 서버 CPU 평균 / 최대 | 메모리 최대 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for s in results:
        q = s["requests"]; c = q.get("문의 등록", {}); f = q.get("FAQ 추천", {}); a = q.get("Aggregated", {})
        lines.append(f"| {s['users']} | {c.get('Median Response Time')} / {c.get('95%')} | {c.get('Request Count')} ({c.get('Failure Count')}) | "
                     f"{f.get('Median Response Time')} / {f.get('95%')} | {float(a.get('Requests/s', 0)):.1f} | {s['cpu_avg']}% / {s['cpu_max']}% | {s['mem_max_mb']} MB |")
    (OUT / f"load_test_{args.label}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
