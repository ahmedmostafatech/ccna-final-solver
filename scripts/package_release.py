"""Create a root-level Windows onedir ZIP and run an isolated extraction check."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GUI = "CCNA Final Exam Solver.exe"
SOLVER = Path("solver") / "solve_now.exe"
BANK = Path("_internal") / "data" / "answers.json"


def check_bundle(app: Path, cwd: Path) -> None:
    canonical = (ROOT / "data" / "answers.json").read_bytes()
    if (app / BANK).read_bytes() != canonical:
        raise RuntimeError("The packaged bank differs from the audited bank")
    count = len(json.loads(canonical)["questions"])
    environment = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "CCNA_SOLVER_RUNTIME", "CCNA_SOLVER_STOP_FILE"):
        environment.pop(name, None)
    environment["PATH"] = os.pathsep.join([os.environ["SystemRoot"], str(Path(os.environ["SystemRoot"]) / "System32")])
    opts = dict(cwd=cwd, env=environment, timeout=45, check=True,
                creationflags=subprocess.CREATE_NO_WINDOW)
    print(f"Checking startup and clean shutdown of {app / GUI}", flush=True)
    subprocess.run([app / GUI, "--smoke-test"], **opts)
    verified = subprocess.run([app / SOLVER, "--verify"], capture_output=True,
                              text=True, encoding="utf-8", **opts)
    print(verified.stdout, end="")
    if "RESULT: PASS" not in verified.stdout or f"{count}/{count} prompts re-matched (100.0%)" not in verified.stdout:
        raise RuntimeError("Frozen matcher self-check was incomplete")
    if (app / "runtime").exists():
        raise RuntimeError("Smoke checks should not create or include runtime files")


def create_release(app: Path, archive: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="Final Exam ZIP smoke ") as workspace:
        work = Path(workspace)
        check_bundle(app, work)
        members = sorted(f for f in app.rglob("*") if f.is_file())
        allowed = {GUI, "README.md", "_internal", "solver"}
        if not members or any(f.relative_to(app).parts[0] not in allowed for f in members):
            raise RuntimeError("Unexpected or missing top-level release files")
        print(f"Compressing {len(members)} files...", flush=True)
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for path in members:
                z.write(path, path.relative_to(app).as_posix())
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            if len(names) != len(set(names)) or GUI not in names or SOLVER.as_posix() not in names:
                raise RuntimeError("Invalid ZIP layout")
            extracted = work / "Fresh extraction"
            # Reading every member during extraction also verifies each CRC.
            z.extractall(extracted)
        check_bundle(extracted, work)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"ZIP verified. {archive.stat().st_size:,} bytes. SHA-256 {digest}")


if __name__ == "__main__":
    create_release(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
