"""Write requirements-windows.txt again with the newest versions and their checksums.

    python packaging/pin_windows.py

Run it when a release should get newer packages, and look at the difference before committing."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# What PyInstaller needs on Windows only: pip leaves it out when this runs on another system.
EXTRA = ["pyinstaller", "pefile", "pywin32-ctypes", "colorama"]


def main() -> None:
    wanted = []
    for line in (HERE.parent / "requirements.txt").read_text(encoding="utf-8").splitlines():
        name, _, marker = line.partition(";")
        if name.strip() and not name.startswith("#") and "!=" not in marker:
            wanted.append(name.strip())
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        subprocess.run([sys.executable, "-m", "pip", "install", "--dry-run", "--quiet", "--ignore-installed",
                        "--report", str(report), "--platform", "win_amd64", "--python-version", "3.12",
                        "--only-binary=:all:", "--target", str(Path(tmp) / "x"), *wanted, *EXTRA], check=True)
        got = json.loads(report.read_text(encoding="utf-8"))["install"]
    out = HERE / "requirements-windows.txt"
    head = [x for x in out.read_text(encoding="utf-8").splitlines() if x.startswith("#")]
    rows = sorted(f"{p['metadata']['name'].lower().replace('_', '-')}=={p['metadata']['version']} "
                  f"--hash=sha256:{p['download_info']['archive_info']['hashes']['sha256']}" for p in got)
    out.write_text("\n".join([*head, *rows]) + "\n", encoding="utf-8")
    print(f"{len(rows)} packages in {out}")


if __name__ == "__main__":
    main()
