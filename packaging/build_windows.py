"""Build the standalone CrateMate Windows app with PyInstaller.

Produces:
    dist/CrateMate.exe                                     single-file console app
    dist/CrateMate-<version>-windows-x64.zip               exe + README + LICENSE + .env.example
    dist/CrateMate-<version>-windows-x64-with-ffmpeg.zip   same + ffmpeg.exe/ffprobe.exe
                                                           (only with --ffmpeg-dir)

Usage (on Windows, from the repo root):
    pip install -r requirements.txt numpy pyinstaller
    python packaging/build_windows.py                 # build + package
    python packaging/build_windows.py build           # just the .exe (e.g. to sign it next)
    python packaging/build_windows.py package [--ffmpeg-dir DIR]

DIR must contain bin/ffmpeg.exe and bin/ffprobe.exe from an LGPL FFmpeg build
(plus its LICENSE.txt), e.g. an unzipped BtbN "win64-lgpl" release.

It also runs on macOS/Linux (producing a native binary named CrateMate),
which is handy for checking the bundle before a release.
"""
import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def app_version() -> str:
    text = (ROOT / "cratemate.py").read_text(encoding="utf-8")
    return re.search(r'^VERSION = "v?([^"]+)"', text, re.M).group(1)


def write_version_file(version: str) -> Path:
    """Windows file properties (Explorer → Properties → Details)."""
    nums = [int(n) for n in re.findall(r"\d+", version)][:4]
    nums += [0] * (4 - len(nums))
    tup = ", ".join(map(str, nums))
    path = BUILD / "version_info.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tup}), prodvers=({tup}), mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'CrateMate'),
      StringStruct('FileDescription', 'CrateMate - music library organizer for DJs'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'CrateMate'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', 'CrateMate.exe'),
      StringStruct('ProductName', 'CrateMate'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")
    return path


def exe_path() -> Path:
    return DIST / ("CrateMate.exe" if sys.platform == "win32" else "CrateMate")


def build() -> None:
    version = app_version()
    is_windows = sys.platform == "win32"
    print(f"Building CrateMate {version} for {sys.platform}")

    icon = PACKAGING / "cratemate.ico"
    if not icon.exists():
        subprocess.check_call([sys.executable, str(PACKAGING / "make_icon.py")])

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", "CrateMate",
        "--icon", str(icon),
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD),
        # mediafile loads format handlers from mutagen dynamically
        "--collect-submodules", "mutagen",
        "--hidden-import", "numpy",          # optional dep: fake-bitrate detection
        "--hidden-import", "tkinter.filedialog",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pytest",
    ]
    if is_windows:
        cmd += ["--version-file", str(write_version_file(version))]
    cmd.append(str(ROOT / "cratemate.py"))
    subprocess.check_call(cmd, cwd=ROOT)

    exe = exe_path()
    if not exe.exists():
        sys.exit(f"build failed: {exe} not found")

    # Smoke test the frozen binary.
    out = subprocess.run([str(exe), "--version"], capture_output=True, text=True,
                         timeout=120)
    print(out.stdout.strip(), out.stderr.strip())
    if out.returncode != 0 or version not in out.stdout:
        sys.exit("smoke test failed: --version did not report the expected version")
    shutil.rmtree(BUILD / "pyinstaller", ignore_errors=True)


def _write_common(z: zipfile.ZipFile, exe: Path) -> None:
    z.write(exe, exe.name)
    z.write(ROOT / "LICENSE", "LICENSE.txt")
    z.write(ROOT / ".env.example", ".env.example")
    z.write(PACKAGING / "WINDOWS_README.txt", "README.txt")
    z.write(ROOT / "CHANGELOG.md", "CHANGELOG.md")


def package(ffmpeg_dir: Path | None = None) -> None:
    version = app_version()
    exe = exe_path()
    if not exe.exists():
        sys.exit(f"{exe} not found — run the build step first")
    platform_tag = "windows-x64" if sys.platform == "win32" else sys.platform
    base = DIST / f"CrateMate-{version}-{platform_tag}"

    zip_path = base.with_name(base.name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        _write_common(z, exe)
    print(f"Wrote {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")

    if ffmpeg_dir:
        ffmpeg_dir = Path(ffmpeg_dir)
        suffix = ".exe" if sys.platform == "win32" else ""
        tools = [ffmpeg_dir / "bin" / f"ffmpeg{suffix}", ffmpeg_dir / "bin" / f"ffprobe{suffix}"]
        for t in tools:
            if not t.exists():
                sys.exit(f"missing {t}")
        lic = ffmpeg_dir / "LICENSE.txt"
        zip_ff = base.with_name(base.name + "-with-ffmpeg.zip")
        with zipfile.ZipFile(zip_ff, "w", zipfile.ZIP_DEFLATED) as z:
            _write_common(z, exe)
            for t in tools:
                z.write(t, t.name)
            if lic.exists():
                z.write(lic, "FFMPEG_LICENSE.txt")
            z.write(PACKAGING / "FFMPEG_NOTICE.txt", "FFMPEG_NOTICE.txt")
        print(f"Wrote {zip_ff} ({zip_ff.stat().st_size / 1e6:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", nargs="?", choices=["all", "build", "package"], default="all")
    parser.add_argument("--ffmpeg-dir", type=Path,
                        help="unzipped LGPL FFmpeg build to bundle into a second zip")
    args = parser.parse_args()
    if args.step in ("all", "build"):
        build()
    if args.step in ("all", "package"):
        package(args.ffmpeg_dir)


if __name__ == "__main__":
    main()
