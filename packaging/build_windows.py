"""Build the standalone CrateMate Windows app with PyInstaller.

Produces:
    dist/CrateMate.exe                                     single-file console app
    dist/CrateMate-<version>-windows-x64.zip               exe + README + LICENSE + .env.example
    dist/CrateMate-<version>-windows-x64-with-ffmpeg.zip   same + ffmpeg.exe/ffprobe.exe
                                                           (only with --ffmpeg-dir)

Usage (on Windows, from the repo root):
    pip install -r requirements.txt pyinstaller
    python packaging/build_windows.py                 # build + package
    python packaging/build_windows.py build           # just the .exe (e.g. to sign it next)
    python packaging/build_windows.py package [--ffmpeg-dir DIR] [--models-dir DIR]
                                              [--fpcalc-path FILE]
    python packaging/build_windows.py engine          # dist/cratemate-engine.exe for
                                                      # the desktop app (desktop/)

API keys built into a release: if packaging/cratemate_defaults.env exists
(CI writes it from GitHub secrets; it is git-ignored), it is sealed inside
both executables and used whenever the user hasn't saved keys of their own.

DIR must contain bin/ffmpeg.exe and bin/ffprobe.exe from an LGPL FFmpeg build
(plus its LICENSE.txt), e.g. an unzipped BtbN "win64-lgpl" release.

The listening models (packaging/export_models.py makes them) and fpcalc.exe
(Chromaprint) go next to the programs, not inside: they are large, and a
single-file program unpacks everything it holds each time it starts. fpcalc is
found by itself when it is on the PATH.

It also runs on macOS/Linux (producing a native binary named CrateMate),
which is handy for checking the bundle before a release.
"""
import argparse
import os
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
    text = (ROOT / "cratemate" / "core.py").read_text(encoding="utf-8")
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


DEFAULTS_ENV = PACKAGING / "cratemate_defaults.env"


def _bundle_keys_args() -> list[str]:
    if not DEFAULTS_ENV.is_file():
        return []
    names = [line.split("=", 1)[0] for line in
             DEFAULTS_ENV.read_text(encoding="utf-8").splitlines() if "=" in line]
    print(f"Including built-in API keys: {', '.join(names) or '(none)'}")
    return ["--add-data", f"{DEFAULTS_ENV}{';' if sys.platform == 'win32' else ':'}."]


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
        "--collect-submodules", "cratemate", "--paths", str(ROOT),
        "--collect-all", "ytmusicapi",   # YouTube Music lookups (incl. locale data)
        # Song sections and fake-bitrate detection (librosa loads parts lazily)
        "--hidden-import", "numpy", "--hidden-import", "scipy.signal",
        "--hidden-import", "scipy.ndimage", "--collect-all", "librosa",
        "--hidden-import", "scipy.fft", "--collect-all", "soxr",
        "--collect-all", "onnxruntime",  # runs the listening models (neural.py)
        "--hidden-import", "tkinter.filedialog",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pytest",
    ] + _bundle_keys_args()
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


def build_engine(models_dir: Path | None = None) -> Path:
    """The desktop app's background engine (no window of its own: the app
    starts it hidden and talks to it over stdin/stdout)."""
    version = app_version()
    name = "cratemate-engine"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--console",
        "--name", name,
        "--icon", str(PACKAGING / "cratemate.ico"),
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "pyinstaller-engine"),
        "--specpath", str(BUILD),
        "--collect-submodules", "mutagen",
        "--collect-submodules", "cratemate", "--paths", str(ROOT),
        "--collect-all", "ytmusicapi",   # YouTube Music lookups (incl. locale data)
        # Song sections and fake-bitrate detection (librosa loads parts lazily)
        "--hidden-import", "numpy", "--hidden-import", "scipy.signal",
        "--hidden-import", "scipy.ndimage", "--collect-all", "librosa",
        "--hidden-import", "scipy.fft", "--collect-all", "soxr",
        "--collect-all", "onnxruntime",  # runs the listening models (neural.py)
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--exclude-module", "pytest",
    ] + _bundle_keys_args()
    if sys.platform == "win32":
        cmd += ["--version-file", str(write_version_file(version))]
    cmd.append(str(ROOT / "cratemate_engine.py"))
    subprocess.check_call(cmd, cwd=ROOT)
    exe = DIST / (name + (".exe" if sys.platform == "win32" else ""))
    out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=120)
    print(out.stdout.strip(), out.stderr.strip())
    if out.returncode != 0 or version not in out.stdout:
        sys.exit("engine smoke test failed")
    # Real protocol round-trip: the app depends on exactly this.
    reply = subprocess.run([str(exe), "--serve"], input='{"id":1,"method":"ping"}\n',
                           capture_output=True, text=True, timeout=120)
    if '"pong": true' not in reply.stdout:
        sys.exit(f"engine ping failed:\n{reply.stdout}\n{reply.stderr}")
    # librosa and scipy load parts on first use: run them for real.
    audio = subprocess.run([str(exe), "--check-audio"], capture_output=True, text=True, timeout=300)
    if "audio OK" not in audio.stdout:
        sys.exit(f"engine audio check failed:\n{audio.stdout}\n{audio.stderr}")
    check_models(exe, models_dir)
    shutil.rmtree(BUILD / "pyinstaller-engine", ignore_errors=True)
    return exe


def check_models(exe: Path, models_dir: Path | None) -> None:
    """Listen to a made-up track with the finished program."""
    if not models_dir:
        print("No --models-dir: the listening models were not checked")
        return
    env = {**os.environ, "CRATEMATE_MODELS": str(Path(models_dir).resolve())}
    out = subprocess.run([str(exe), "--check-models"], capture_output=True, text=True,
                         timeout=900, env=env)
    print(out.stdout.strip())
    if "models OK" not in out.stdout:
        sys.exit(f"the listening models don't run:\n{out.stdout}\n{out.stderr}")


def model_files(models_dir: Path) -> list[Path]:
    files = sorted(p for p in Path(models_dir).iterdir() if p.suffix in (".onnx", ".npz"))
    names = {p.name for p in files}
    if not {"htdemucs.onnx", "beat_this.onnx", "filters.npz"} <= names or \
            not any(n.startswith("sections-") for n in names):
        sys.exit(f"{models_dir} doesn't hold all listening models")
    return files


def find_fpcalc(given: Path | None) -> Path | None:
    """Chromaprint's fpcalc: the file given, else one on the PATH."""
    path = Path(given) if given else Path(shutil.which("fpcalc") or "")
    if path.is_file():
        out = subprocess.run([str(path), "-version"], capture_output=True, text=True, timeout=30)
        if "fpcalc" not in out.stdout:
            sys.exit(f"{path} is not fpcalc: {out.stdout} {out.stderr}")
        return path
    if given:
        sys.exit(f"missing {given}")
    print("fpcalc not found: the package can't identify songs by their sound")
    return None


def _write_common(z: zipfile.ZipFile, exe: Path, models: list[Path], fpcalc: Path | None) -> None:
    for m in models:  # already dense numbers: compressing gains little
        z.write(m, f"models/{m.name}", zipfile.ZIP_STORED)
    if fpcalc:
        z.write(fpcalc, fpcalc.name)
        z.write(PACKAGING / "FPCALC_NOTICE.txt", "FPCALC_NOTICE.txt")
    z.write(exe, exe.name)
    z.write(ROOT / "LICENSE", "LICENSE.txt")
    z.write(ROOT / ".env.example", ".env.example")
    z.write(PACKAGING / "WINDOWS_README.txt", "README.txt")
    z.write(ROOT / "CHANGELOG.md", "CHANGELOG.md")


def package(ffmpeg_dir: Path | None = None, models_dir: Path | None = None,
            fpcalc_path: Path | None = None) -> None:
    version = app_version()
    exe = exe_path()
    if not exe.exists():
        sys.exit(f"{exe} not found — run the build step first")
    models = model_files(models_dir) if models_dir else []
    fpcalc = find_fpcalc(fpcalc_path)
    platform_tag = "windows-x64" if sys.platform == "win32" else sys.platform
    base = DIST / f"CrateMate-{version}-{platform_tag}"

    zip_path = base.with_name(base.name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        _write_common(z, exe, models, fpcalc)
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
            _write_common(z, exe, models, fpcalc)
            for t in tools:
                z.write(t, t.name)
            if lic.exists():
                z.write(lic, "FFMPEG_LICENSE.txt")
            z.write(PACKAGING / "FFMPEG_NOTICE.txt", "FFMPEG_NOTICE.txt")
        print(f"Wrote {zip_ff} ({zip_ff.stat().st_size / 1e6:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", nargs="?", choices=["all", "build", "package", "engine"], default="all")
    parser.add_argument("--ffmpeg-dir", type=Path,
                        help="unzipped LGPL FFmpeg build to bundle into a second zip")
    parser.add_argument("--models-dir", type=Path,
                        help="folder with the listening models (packaging/export_models.py)")
    parser.add_argument("--fpcalc-path", type=Path,
                        help="Chromaprint's fpcalc to bundle (default: the one on the PATH)")
    args = parser.parse_args()
    if args.step in ("all", "build"):
        build()
    if args.step in ("all", "package"):
        package(args.ffmpeg_dir, args.models_dir, args.fpcalc_path)
    if args.step == "engine":
        build_engine(args.models_dir)


if __name__ == "__main__":
    main()
