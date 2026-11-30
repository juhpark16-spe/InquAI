"""저장소 설정 파일끼리 어긋나지 않는지 (2026-11-30 전문가 점검)"""

import re
from pathlib import Path

from backend.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def _packages(name: str) -> dict[str, str]:
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return dict(line.split("==", 1) for line in lines if "==" in line and not line.startswith("#"))


def test_cpu_requirements_match_gpu_except_torch_build():
    """requirements-cpu.txt 는 requirements.txt 와 같은 버전 (torch 빌드만 다름)"""
    gpu, cpu = _packages("requirements.txt"), _packages("requirements-cpu.txt")
    assert gpu.keys() == cpu.keys()
    assert {k: v for k, v in gpu.items() if k != "torch"} == {k: v for k, v in cpu.items() if k != "torch"}
    assert gpu["torch"].split("+")[0] == cpu["torch"]


def test_env_example_lists_every_setting():
    """.env.example 에 서버 설정이 모두 있음 (주석으로라도)"""
    listed = set(re.findall(r"^#?\s*([A-Z_]+)=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M))
    assert {k.upper() for k in Settings.model_fields} <= listed
