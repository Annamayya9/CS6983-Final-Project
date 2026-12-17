"""Build a separate, source-verified reproduction workspace. No original runs are copied."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "runs" / "reproduction"
LOCK = Path("study_materials/phase6f-code.json")
PREFIX = "cs6983-reproduction-" + sha256(str(TARGET).encode()).hexdigest()[:12] + "-"
CASES = {"A": "resume-review", "B": "two-job-correction"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build(case):
    # Mount the verified cases read-only at runtime. Never send study results to Docker.
    tag = f"{PREFIX}{case}-study:latest"
    with TemporaryDirectory() as temp:
        for name in ("Dockerfile", "start.sh"):
            shutil.copyfile(ROOT / case / name, Path(temp) / name)
        subprocess.run(["docker", "build", "-t", tag, temp], check=True)
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True
    ).strip()


def portable_launcher():
    # Adapt only the staging copy. Fail on unexpected upstream launcher changes.
    source = (ROOT / "phase6_study.py").read_text(encoding="utf-8")
    edits = [
        ("'cs6983-'", repr(PREFIX), 2),
        ("revision='phase6f'", "revision='reproduction'", 1),
        ("if not human and args.condition != 'proposed':",
         "if args.phase == 'smoke' and args.condition != 'proposed':", 1),
        ("Use the submitted simulated baseline evidence.", "Smoke checks require proposed.", 1),
    ]
    for old, new, count in edits:
        if source.count(old) != count:
            raise RuntimeError(f"Review updated launcher before adapting {old}")
        source = source.replace(old, new)
    return source.encode("utf-8")


def main():
    if TARGET.exists():
        raise SystemExit(f"Preserving {TARGET}. Reuse it or start in a new clone.")
    lock = json.loads((ROOT / LOCK).read_bytes())
    files = {**lock["shared"], **lock["A"]["files"], **lock["B"]["files"]}
    for name, expected in files.items():
        if digest(ROOT / name) != expected:
            raise SystemExit(f"Frozen source mismatch: {name}")
    launcher = portable_launcher()
    for key, case in CASES.items():
        lock[key]["image_id"] = build(case)
    TARGET.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=TARGET.parent) as temp:
        stage = Path(temp)
        for name in [*files, "guided_simulation.py", "resume-review/site/resume.html"]:
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, dest)
        (stage / "phase6_study.py").write_bytes(launcher)
        lock["shared"]["phase6_study.py"] = digest(stage / "phase6_study.py")
        lock["reproduction"] = {"source_lock": digest(ROOT / LOCK),
                                "original_launcher": files["phase6_study.py"]}
        (stage / LOCK).write_text(json.dumps(lock, indent=2), encoding="utf-8")
        stage.rename(TARGET)
    print("Reproduction workspace ready:", TARGET)


if __name__ == "__main__":
    main()
