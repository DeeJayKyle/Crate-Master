"""The terminal app: menus, settings and command line options."""

import argparse
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import core
from .core import (
    _many,
    BUILTIN_KEYS, CONFIG_DIR, CONFIG_FILE, C_BLUE, C_BOLD, C_CYAN, C_DIM, C_GREEN, C_MAGENTA,
    C_PEACH, C_RED, C_RESET, C_WHITE, C_YELLOW, DEFAULT_LIBRARY_DIR,
    GEMINI_API_KEY, IS_FROZEN,
    IS_WINDOWS, VERSION, _LOGO_CRATE, _LOGO_MATE, _OLD_CONFIG_FILE, _WAVE_BLOCKS,
    _WAVE_COLORS, _abort_active_progress, _clean_path_input, _colors_supported, _disable_colors,
    _get_term_height, _preview_progress, _prompt, _save_api_keys, _share, _setup_console, _static_waveform,
    check_ffmpeg, ffmpeg_install_hint, get_library_dir, get_term_width,
    library_path, set_library_dir,
)
from .undo import _load_history, empty_trash, undo_last_operation
from .db import _music_files, library_health, scan_library
from .taggers import ai_genre_tag, check_gemini_key, detect_moods
from .genres import get_genre_rules, set_genre_rules
from .waterfall import get_search_settings, set_search_settings
from .audio_quality import _check_numpy, analyze_bitrate_quality, analyze_sound, similar_tracks
from .importer import (
    batch_convert_flac, batch_convert_videos, batch_rename_library, clean_source_folder,
    process_folder, remove_duplicates,
)
from .dj_export import (
    flush_serato_queue, list_serato_backups, list_serato_crates, restore_serato_backup,
    serato_queue_size,
)
from .safety import gig_backup, run_serato_jobs
from .crates import (
    CRATE_ORDERS, build_template, create_smart_rule_crate, manage_crate, refresh_smart_crates,
)
from .crate_command import EXAMPLES, reorganize_crates_by_command
from .crate_manager import (
    crate_tree, crates_to_folders, find_crates, folders_to_crates, organize_library_crates,
    repair_missing_crate_tracks,
)
from .serato_db import sync_all_databases
from .tracksense import CUE_PRESETS, auto_cue, custom_cue_presets, learn_magic_cue_preset, quick_listening
from .playlists import compare_song_list, import_playlist
from .loudness import tag_loudness
from .djay import link_djay
from .exports import export_dj_software
from .healing import fix_all_tags, link_countries, retry_failed
from .pipeline import clean_names, import_watched, refresh_own_crates, run_autopilot


def _splash_animation(hold: bool = False):
    """Play startup splash: waveform bars rise, logo reveals, then clear."""
    w = get_term_width()
    h = _get_term_height()

    # Skip splash if terminal is too small
    if h < 20 or w < 50:
        return

    raw = sys.stdout
    raw.write("\033[?25l")  # hide cursor
    raw.write("\033[2J\033[H")  # clear screen
    raw.flush()

    num_bars = min(w - 4, 60)
    pad_bars = (w - num_bars) // 2

    # Logo positioning — center the whole group (logo + subtitle + gap + waveform)
    logo_lines = _LOGO_CRATE + [""] + _LOGO_MATE
    total_block = len(logo_lines) + 4  # logo + 1 subtitle + 3 gap to waveform
    logo_start = h // 2 - total_block // 2
    sub_row = logo_start + len(logo_lines) + 1
    wave_row = sub_row + 3  # well below subtitle — no overlap

    def _render_wave(t: float, reveal: float = 1.0) -> str:
        """Build one waveform frame as a string (no cursor moves)."""
        bars = []
        for i in range(num_bars):
            x = i / num_bars
            r = max(0.0, min(1.0, (reveal * 1.8 - x * 0.6) * 2.5)) if reveal < 1.0 else 1.0
            v = (
                math.sin(t + x * 8.0) * 0.35 +
                math.sin(t * 1.7 + x * 12.0) * 0.25 +
                math.sin(t * 0.6 + x * 4.0) * 0.25 +
                math.sin(t * 2.3 + x * 16.0) * 0.15
            )
            level = max(0, min(7, int((v + 1.0) * 3.5 * r)))
            bars.append(f"{_WAVE_COLORS[level]}{_WAVE_BLOCKS[level]}")
        return " " * pad_bars + "".join(bars) + C_RESET

    try:
        # ── Phase 1: Waveform bars rise from left to right (~0.8s) ──
        for frame in range(20):
            t = frame * 0.25
            progress = frame / 20
            line = _render_wave(t, reveal=progress)
            # Single write: move cursor, overwrite in-place (no erase-line flicker)
            raw.write(f"\033[{wave_row};1H{line}\033[K")
            raw.flush()
            time.sleep(0.04)

        # ── Phase 2: Logo appears line by line (~0.3s) ──
        for i, line in enumerate(logo_lines):
            row = logo_start + i
            if 1 <= row <= h:
                pad = (w - len(line)) // 2
                raw.write(f"\033[{row};1H" + " " * max(pad, 0) + f"{C_BLUE}{line}{C_RESET}")
            raw.flush()
            time.sleep(0.025)

        # ── Phase 3: Subtitle ──
        time.sleep(0.1)
        subtitle = "clean beats, clean tags"
        if 1 <= sub_row <= h:
            pad = (w - len(subtitle)) // 2
            raw.write(f"\033[{sub_row};1H" + " " * max(pad, 0) + f"{C_DIM}{subtitle}{C_RESET}")
            raw.flush()

        # ── Phase 4: Hold with living waveform (~0.9s) ──
        for frame in range(20, 50):
            t = frame * 0.25
            line = _render_wave(t)
            raw.write(f"\033[{wave_row};1H{line}\033[K")
            raw.flush()
            time.sleep(0.03)

        # ── Phase 5: Fade out (~0.4s) ──
        for frame in range(10):
            fade = 1.0 - frame / 10
            t = (50 + frame) * 0.25

            # Redraw waveform with decreasing amplitude
            bars = []
            for i in range(num_bars):
                x = i / num_bars
                v = (
                    math.sin(t + x * 8.0) * 0.35 +
                    math.sin(t * 1.7 + x * 12.0) * 0.25 +
                    math.sin(t * 0.6 + x * 4.0) * 0.25 +
                    math.sin(t * 2.3 + x * 16.0) * 0.15
                )
                level = max(0, min(7, int((v + 1.0) * 3.5 * fade)))
                bars.append(f"{_WAVE_COLORS[level]}{_WAVE_BLOCKS[level]}")
            raw.write(f"\033[{wave_row};1H" + " " * pad_bars + "".join(bars) + C_RESET + "\033[K")
            raw.flush()
            time.sleep(0.04)

    except KeyboardInterrupt:
        pass
    finally:
        if hold:
            # Keep the final frame on screen (for recording)
            raw.write("\033[?25h")
            raw.flush()
        else:
            # Clear and restore cursor
            raw.write("\033[2J\033[H")
            raw.write("\033[?25h")
            raw.flush()


def show_header(library_dir, lib_count):
    """Show compact startup header with waveform and library info."""
    w = get_term_width()
    label = f"CrateMate {VERSION} "
    print(f"{C_DIM}──{C_RESET} {C_PEACH}{C_BOLD}CrateMate{C_RESET} {C_DIM}{VERSION} {'─' * max(w - len(label) - 4, 0)}{C_RESET}")
    wave = _static_waveform(24)
    print(f"  {wave}   {C_YELLOW}Library:{C_RESET} {C_WHITE}{lib_count}{C_RESET} {C_DIM}tracks{C_RESET}")
    print(f"  {'  ' * 12}   {C_DIM}{library_dir}{C_RESET}")


def _ask_yes_no(question: str, default: bool = False) -> bool:
    """Ask a y/n question. Enter (or end-of-input) picks the default."""
    hint = "Y/n" if default else "y/N"
    answer = _prompt(f"  {C_YELLOW}{question} ({hint}): {C_RESET}").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def pick_folder(prompt="Enter folder path"):
    """Ask user for a folder path, with native dialog or manual input.

    Returns a Path, or None if the user cancelled."""
    # On macOS, use osascript for a native Finder folder picker.
    # Tkinter file dialogs on macOS corrupt terminal stdin, crashing
    # subsequent input() calls — no cleanup workaround is reliable.
    if sys.platform == "darwin":
        try:
            print(f"  {C_DIM}Opening folder picker...{C_RESET}")
            default_dir = str(Path.home() / "Downloads")
            safe_prompt = prompt.replace('\\', '\\\\').replace('"', '\\"')
            safe_dir = default_dir.replace('\\', '\\\\').replace('"', '\\"')
            script = (
                f'POSIX path of (choose folder with prompt "{safe_prompt}"'
                f' default location (POSIX file "{safe_dir}"))'
            )
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, text=True, timeout=120,
            )
            if result.returncode == 0 and result.stdout.strip():
                return Path(result.stdout.strip())
            # User cancelled the dialog
            return None
        except Exception:
            pass
    elif IS_WINDOWS or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        # Windows / Linux desktop: tkinter's dialog is native and safe here.
        root = None
        try:
            import tkinter as tk
            from tkinter import filedialog
            print(f"  {C_DIM}Opening folder picker...{C_RESET}")
            root = tk.Tk()
            root.withdraw()
            # Without this the dialog often opens *behind* the console window.
            root.attributes("-topmost", True)
            initial = Path.home() / "Downloads"
            folder = filedialog.askdirectory(
                parent=root,
                title=prompt,
                initialdir=str(initial if initial.is_dir() else Path.home()),
                mustexist=True,
            )
            if folder:
                return Path(folder)
            return None  # dialog opened and the user cancelled
        except Exception:
            pass  # no Tk available — fall back to typing a path
        finally:
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

    # Manual input fallback
    path = _clean_path_input(_prompt(f"  {C_CYAN}{prompt}: {C_RESET}"))
    if not path:
        return None
    return Path(os.path.expanduser(path))


def ask_dry_run():
    """Ask user if they want a dry run first."""
    return _ask_yes_no("Dry run first?")


def open_folder(path: Path) -> None:
    """Open a folder in Explorer / Finder / the desktop file manager."""
    path = Path(path)
    if not path.exists():
        print(f"  {C_RED}Folder doesn't exist yet: {path}{C_RESET}")
        return
    try:
        if IS_WINDOWS:
            os.startfile(str(path))  # noqa: S606 — opens Explorer
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"  {C_DIM}Opened {path}{C_RESET}")
    except Exception as e:
        print(f"  {C_RED}Couldn't open folder: {e}{C_RESET}")


def _mask_key(key: str) -> str:
    """Mask an API key for display, showing only the first 6 and last 4 chars."""
    if not key:
        return f"{C_RED}not set{C_RESET}"
    if key in BUILTIN_KEYS.values():
        return "built in"
    if len(key) <= 12:
        return key[:3] + "..."
    return f"{key[:6]}...{key[-4:]}"


def _update_api_key(env_key: str, label: str) -> None:
    """Prompt user to update an API key, save to .env, and reload the global."""
    current = vars(core).get(env_key, "")
    print(f"    {C_DIM}Current: {_mask_key(current)}{C_RESET}")
    new_val = _prompt(f"    {C_CYAN}New {label} (enter to keep, - to clear): {C_RESET}").strip()
    if not new_val:
        print(f"    {C_DIM}Unchanged.{C_RESET}")
        return
    if new_val == "-":
        _save_api_keys({env_key: ""})
        print(f"    {C_GREEN}Cleared.{C_RESET}")
        return
    try:
        checked = check_gemini_key(new_val)
    except ValueError as e:
        print(f"    {C_RED}{e} Not saved.{C_RESET}")
        return
    _save_api_keys({env_key: new_val})
    print(f"    {C_GREEN}Saved!{C_RESET}" + ("" if checked else " Google couldn't be reached to check it."))


def _search_menu() -> None:
    """How sure a tag must be before Google is searched for it."""
    now = get_search_settings()
    names = {"ultra_fast": "Rarely", "balanced": "Sometimes", "strict": "Often"}
    print("\n    How hard should CrateMate look? A song is searched on Google below this:")
    for i, (mode, limit) in enumerate(now["modes"].items(), 1):
        mark = f" {C_GREEN}(now){C_RESET}" if mode == now["mode"] else ""
        print(f"    {C_GREEN}{i}{C_RESET}  {names[mode]} ({limit:.2f}){mark}")
    if now["locked"]:
        print(f"    {C_YELLOW}CRATEMATE_SEARCH_THRESHOLD in .env decides: {now['threshold']:.2f}{C_RESET}")
        return
    pick = _prompt(f"    {C_CYAN}1-3, or a number from 0 to 1 (enter to keep {now['threshold']:.2f}): {C_RESET}").strip()
    if not pick:
        return
    try:
        mode = list(now["modes"])[int(pick) - 1] if pick in ("1", "2", "3") else ""
        now = set_search_settings(mode, None if mode else pick)
        print(f"    {C_GREEN}Saved: {now['threshold']:.2f}{C_RESET}")
    except ValueError as e:
        print(f"    {C_RED}{e}{C_RESET}")


def _rules_menu() -> None:
    """The words and artists that tell each genre."""
    while True:
        rules = get_genre_rules()
        print(f"\n    {C_BOLD}Genre rules{C_RESET}  {C_DIM}{', '.join(rules)}{C_RESET}")
        name = _prompt(f"    {C_CYAN}Genre to change or add (-Name removes, reset, enter to go back): {C_RESET}").strip()
        if not name:
            return
        try:
            if name.lower() == "reset":
                set_genre_rules(reset=True)
                print(f"    {C_GREEN}The built-in rules are back.{C_RESET}")
                continue
            if name.startswith("-"):
                name = next((g for g in rules if g.lower() == name[1:].strip().lower()), "")
                if name:
                    set_genre_rules(remove=name)
                print(f"    {C_GREEN}Removed: {name}{C_RESET}" if name else "    No such rule.")
                continue
            name = next((g for g in rules if g.lower() == name.lower()), name)
            rule = dict(rules.get(name) or {"country": "", "keywords": [], "seed_artists": []})
            for key, label in (("country", "Country"), ("keywords", "Keywords, comma-separated"),
                               ("seed_artists", "Typical artists, comma-separated")):
                old = rule[key] if key == "country" else ", ".join(rule[key])
                new = _prompt(f"    {label} {C_DIM}[{old}]{C_RESET} (enter to keep, - to clear): ").strip()
                if new:
                    rule[key] = "" if new == "-" else new
            set_genre_rules({name: rule})
            print(f"    {C_GREEN}Saved: {name}{C_RESET}")
        except ValueError as e:
            print(f"    {C_RED}{e}{C_RESET}")


def settings_menu(library_dir: Path) -> Path:
    """Settings submenu. Returns the (possibly changed) library_dir."""
    while True:
        print()
        print(f"  {C_BOLD}Settings{C_RESET}")
        print(f"  {C_DIM}{'─' * 40}{C_RESET}")
        print(f"  {C_GREEN}1{C_RESET}  Library path     {C_DIM}{library_dir}{C_RESET}")
        print(f"  {C_GREEN}2{C_RESET}  Google key       {C_DIM}{_mask_key(GEMINI_API_KEY)}{C_RESET}")
        print(f"  {C_DIM}{'─' * 40}{C_RESET}")
        print(f"  {C_GREEN}3{C_RESET}  Genre rules      {C_DIM}keywords and artists that tell a genre{C_RESET}")
        print(f"  {C_GREEN}4{C_RESET}  Google search    {C_DIM}searched for tags below {get_search_settings()['threshold']:.2f}{C_RESET}")
        print(f"  {C_DIM}{'─' * 40}{C_RESET}")
        print(f"  {C_GREEN}5{C_RESET}  Preview progress bar")
        print(f"  {C_GREEN}6{C_RESET}  Open config folder  {C_DIM}{CONFIG_DIR}{C_RESET}")
        print(f"  {C_DIM}b{C_RESET}  Back")
        print()

        choice = _prompt(f"  {C_CYAN}settings>{C_RESET} ").strip().lower()

        if choice in ("b", "back", "q", ""):
            break
        elif choice == "1":
            print(f"    {C_DIM}Current: {library_dir}{C_RESET}")
            new_path = _clean_path_input(
                _prompt(f"    {C_CYAN}New library path (enter to keep): {C_RESET}"))
            if new_path and not library_path(new_path).is_dir() and _prompt(
                    f"    {C_YELLOW}There is no folder {library_path(new_path)}. Make it? (y/n): {C_RESET}"
                    ).strip().lower() not in ("y", "yes"):
                print(f"    {C_DIM}Unchanged.{C_RESET}")
            elif new_path:
                library_dir = set_library_dir(new_path)
                library_dir.mkdir(parents=True, exist_ok=True)
                print(f"    {C_GREEN}Library set to: {library_dir} (saved){C_RESET}")
            else:
                print(f"    {C_DIM}Unchanged.{C_RESET}")
        elif choice == "2":
            _update_api_key("GEMINI_API_KEY", "Google key")
        elif choice == "3":
            _rules_menu()
        elif choice == "4":
            _search_menu()
        elif choice == "5":
            print()
            _preview_progress()
        elif choice == "6":
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            open_folder(CONFIG_DIR)
        else:
            print(f"  {C_DIM}Choose 1-6 or b{C_RESET}")

    return library_dir


def show_history() -> list[dict]:
    """List what can be undone, newest first."""
    steps = _load_history()[::-1]
    for n, e in enumerate(steps, 1):
        print(f"  {C_GREEN}{n:>2}{C_RESET}  {e.get('operation')}  {C_DIM}{e.get('timestamp', '')} · "
              f"{_many(len(e.get('actions', [])), 'change')}{C_RESET}")
        stages = list(dict.fromkeys(p["stage"] for p in e.get("checkpoints") or ()))
        if len(stages) > 1:
            print(f"      {C_DIM}stages: {', '.join(stages)}{C_RESET}")
    if not steps:
        print(f"  {C_DIM}Nothing to undo.{C_RESET}")
    return steps


def undo_step(number: int, stage: str = "") -> None:
    """Undo the ``number``-th newest step alone, or one stage of it."""
    steps = _load_history()[::-1]
    if not steps:
        print(f"  {C_DIM}Nothing to undo.{C_RESET}")
        return
    if not 1 <= number <= len(steps):
        raise ValueError(f"There are {len(steps)} steps to undo. See --history.")
    names = {p["stage"].lower(): p["stage"] for p in steps[number - 1].get("checkpoints") or ()}
    undo_last_operation(step=steps[number - 1]["id"], stage=names.get(stage.lower(), stage))


def _menu_undo() -> None:
    steps = show_history()
    if not steps:
        return
    pick = input("  Which one? Enter for the newest: ").strip() or "1"
    if not pick.isdigit() or not 1 <= int(pick) <= len(steps):
        print(f"  {C_DIM}Cancelled.{C_RESET}")
        return
    stages, stage = list(dict.fromkeys(p["stage"] for p in steps[int(pick) - 1].get("checkpoints") or ())), ""
    if len(stages) > 1:
        print("  " + "   ".join(f"{C_GREEN}{n}{C_RESET} {s}" for n, s in enumerate(stages, 1)))
        only = input("  Only one stage? Its number, or Enter for all: ").strip()
        if only.isdigit() and 1 <= int(only) <= len(stages):
            stage = stages[int(only) - 1]
    undo_step(int(pick), stage)


def show_menu():
    """Print the menu options."""
    print(f"  {C_DIM}Import{C_RESET}")
    print(f"  {C_GREEN}1{C_RESET}  Import folder")
    print(f"  {C_GREEN}2{C_RESET}  Clean up downloads")
    print()
    print(f"  {C_DIM}Library{C_RESET}")
    print(f"  {C_GREEN}3{C_RESET}  Fix tags: genre, year and mood")
    print(f"  {C_GREEN}4{C_RESET}  Remove duplicates")
    print(f"  {C_GREEN}5{C_RESET}  Convert FLACs to MP3")
    print(f"  {C_GREEN}6{C_RESET}  Fix messy file names {C_MAGENTA}(needs a Google key){C_RESET}")
    print()
    print(f"  {C_DIM}Analysis{C_RESET}")
    print(f"  {C_GREEN}7{C_RESET}  Tag genres {C_MAGENTA}(needs a Google key){C_RESET}")
    print(f"  {C_GREEN}8{C_RESET}  Detect fake bitrates {C_RED}(experimental){C_RESET}")
    print(f"  {C_GREEN}9{C_RESET}  Auto-detect song parts, energy tags & Serato crates")
    print(f" {C_GREEN}10{C_RESET}  Library health")
    print(f" {C_GREEN}11{C_RESET}  Serato Crate Studio")
    print()
    print(f"  {C_YELLOW}o{C_RESET}  Open library   {C_YELLOW}u{C_RESET}  Undo   "
          f"{C_YELLOW}t{C_RESET}  Empty trash   {C_YELLOW}s{C_RESET}  Settings   {C_RED}q{C_RESET}  Quit")
    print()


def _menu_separator() -> None:
    """Print a thin separator before the redrawn menu."""
    width = get_term_width()
    print(f"\n  {C_DIM}{'─' * min(width - 4, 48)}{C_RESET}\n")


def _count_library(library_dir: Path) -> int:
    try:
        return len(_music_files(library_dir)) if library_dir.exists() else 0
    except OSError:
        return 0


def _run_action(action) -> None:
    """Run one menu action; Ctrl+C cancels it and returns to the menu
    instead of killing the whole program."""
    try:
        action()
    except KeyboardInterrupt:
        _abort_active_progress()
        print(f"\n  {C_YELLOW}Cancelled.{C_RESET}")
    except ValueError as e:  # a readable reason (missing tool, Serato open...)
        _abort_active_progress()
        print(f"\n  {C_RED}{e}{C_RESET}")


def _menu_import(library_dir: Path) -> None:
    folder = pick_folder("Select folder to import")
    if not folder or not folder.is_dir():
        print(f"  {C_RED}Not a valid directory.{C_RESET}")
        return
    gemini = False
    if GEMINI_API_KEY:
        gemini = _ask_yes_no("Have Google sort out messy file names first?")
    conv = False
    if check_ffmpeg():
        conv = _ask_yes_no("Convert FLACs to 320kbps MP3?")
    dry = ask_dry_run()
    print()
    process_folder(folder, library_dir, dry_run=dry, use_gemini=gemini, convert_flac=conv)


def _menu_clean_source(library_dir: Path) -> None:
    folder = pick_folder("Select source folder to clean up")
    if not folder or not folder.is_dir():
        print(f"  {C_RED}Not a valid directory.{C_RESET}")
        return
    dry = ask_dry_run()
    print()
    clean_source_folder(folder, library_dir, dry_run=dry)


def _menu_convert(library_dir: Path) -> None:
    if not check_ffmpeg():
        print(f"  {C_RED}FFmpeg not found. {ffmpeg_install_hint()}{C_RESET}")
        return
    dry = ask_dry_run()
    keep = _ask_yes_no("Keep original FLAC files after conversion?")
    print()
    batch_convert_flac(library_dir, dry_run=dry, keep_original=keep)


def _menu_needs_gemini() -> bool:
    if GEMINI_API_KEY:
        return True
    print(f"  {C_RED}This needs a Google key. Add it in Settings (s).{C_RESET}")
    return False


def _menu_ai_genres(library_dir: Path) -> None:
    if not _menu_needs_gemini():
        return
    dry = ask_dry_run()
    org = _ask_yes_no("Organize files into genre folders?")
    print()
    ai_genre_tag(library_dir, dry_run=dry, organize=org)


def _menu_detect_fakes(library_dir: Path) -> None:
    if not check_ffmpeg():
        print(f"  {C_RED}FFmpeg not found. {ffmpeg_install_hint()}{C_RESET}")
        return
    if _check_numpy() is None:
        print(f"  {C_RED}numpy is required. Install with: pip install numpy{C_RESET}")
        return
    scope = _prompt(f"  {C_YELLOW}Scan entire library or specific files/folder? "
                    f"(L)ibrary / (f)iles: {C_RESET}").strip().lower()
    targets = None
    if scope in ("f", "files"):
        path_input = _prompt(f"  {C_YELLOW}Enter file or folder (more than one: put commas between): {C_RESET}").strip()
        if not path_input:
            print(f"  {C_DIM}No path entered.{C_RESET}")
            return
        targets = [Path(os.path.expanduser(_clean_path_input(p)))
                   for p in path_input.split(",") if p.strip()]
        invalid = [p for p in targets if not p.exists()]
        if invalid:
            for p in invalid:
                print(f"  {C_RED}Not found: {p}{C_RESET}")
            return
    lossless = _ask_yes_no("Also scan lossless files (FLAC/WAV/AIFF) for transcode artifacts?")
    print()
    analyze_bitrate_quality(library_dir, include_lossless=lossless, target_paths=targets)


def _menu_tracksense(library_dir: Path) -> None:
    target = _prompt(f"  {C_YELLOW}Folder, track, Serato crate or \"all-crates\" (enter "
                     f"for the whole library): {C_RESET}").strip()
    names = {**CUE_PRESETS, **{n: n for n in custom_cue_presets()}}
    for i, label in enumerate(names.values(), 1):
        print(f"    {i}  {label}")
    choice = _prompt(f"  {C_YELLOW}Cue preset (enter for 1): {C_RESET}").strip()
    preset = (list(names)[int(choice) - 1]
              if choice.isdigit() and 1 <= int(choice) <= len(names) else "automatic")
    overwrite = _ask_yes_no("Replace cues tracks already have?")
    crates = _ask_yes_no("Sort into Serato energy & intro crates?")
    dry = ask_dry_run()
    auto_cue(library_dir, dry, [target] if target else None, preset,
               overwrite_cues=overwrite, serato_crates=crates)


def interactive_menu():
    """Interactive CLI menu."""
    library_dir = get_library_dir()

    # Play splash animation on startup (only on a real terminal)
    if sys.stdout.isatty() and not os.environ.get("CRATEMATE_NO_SPLASH"):
        _splash_animation()

    show_header(library_dir, _count_library(library_dir))
    print()
    show_menu()

    actions = {
        "1": lambda: _menu_import(library_dir),
        "2": lambda: _menu_clean_source(library_dir),
        "3": lambda: fix_all_tags(library_dir, dry_run=ask_dry_run()),
        "4": lambda: remove_duplicates(library_dir, dry_run=ask_dry_run()),
        "5": lambda: _menu_convert(library_dir),
        "6": lambda: _menu_needs_gemini() and batch_rename_library(library_dir, dry_run=ask_dry_run()),
        "7": lambda: _menu_ai_genres(library_dir),
        "8": lambda: _menu_detect_fakes(library_dir),
        "9": lambda: _menu_tracksense(library_dir),
        "10": lambda: _library_action(build_parser().parse_args(["--health"])),
        "11": _menu_studio,
        "u": _menu_undo,
        "t": lambda: empty_trash(library_dir),
    }

    while True:
        try:
            choice = input(f"  {C_CYAN}>{C_RESET} ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            choice = "q"
            print()

        if choice in ("q", "quit", "exit"):
            print(f"\n  {C_DIM}See you next session ♪{C_RESET}\n")
            break

        elif choice in actions:
            _run_action(actions[choice])
            _menu_separator()
            show_header(library_dir, _count_library(library_dir))
            print()
            show_menu()

        elif choice == "o":
            open_folder(library_dir)

        elif choice == "s":
            try:
                new_dir = settings_menu(library_dir)
            except KeyboardInterrupt:
                new_dir = library_dir
                print()
            if new_dir != library_dir:
                library_dir = new_dir
            _menu_separator()
            show_header(library_dir, _count_library(library_dir))
            print()
            show_menu()

        elif choice in ("?", "help", "h", "m", "menu"):
            show_menu()

        elif choice:
            print(f"  {C_DIM}Unknown option '{choice}' — ? for menu{C_RESET}")


def _check_api_keys() -> None:
    """Explain which optional lookups are unavailable because keys are missing."""
    if not GEMINI_API_KEY:
        print(f"  {C_DIM}No Google key yet: tags come from YouTube only, and the "
              f"tools that need Google are skipped.{C_RESET}")
        print(f"  {C_DIM}      Add one in Settings (s) or {CONFIG_DIR / '.env'}{C_RESET}")
        print()


def _first_run_setup() -> None:
    """One-time setup wizard shown on first launch when no config exists."""
    print(f"\n  {C_BOLD}Welcome to CrateMate!{C_RESET} Let's get you set up.\n")
    print(f"  {C_DIM}You can change any of these later in Settings (s). "
          f"Press Enter to skip any step.{C_RESET}\n")

    # 1. Library path
    print(f"  {C_BOLD}1. Library path{C_RESET} (where imported music goes)")
    print(f"     Default: {DEFAULT_LIBRARY_DIR}")
    raw = _clean_path_input(_prompt(f"     {C_CYAN}> (enter to accept): {C_RESET}"))
    library_path = set_library_dir(raw if raw else DEFAULT_LIBRARY_DIR)
    print(f"     {C_GREEN}✓ {library_path}{C_RESET}\n")

    # 2. Gemini
    print(f"  {C_BOLD}2. Google key{C_RESET} (optional: more genres and years, "
          f"and fixing messy file names)")
    print(f"     {C_DIM}Get a free Gemini API key at https://aistudio.google.com/apikey{C_RESET}")
    gemini = _prompt(f"     {C_CYAN}Key (enter to skip): {C_RESET}").strip()

    updates = {"GEMINI_API_KEY": gemini} if gemini else {}
    if updates:
        _save_api_keys(updates)

    print(f"\n  {C_GREEN}✓ Config saved to {CONFIG_DIR}{C_RESET}")
    print(f"  {C_DIM}Update anytime in Settings (s).{C_RESET}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cratemate",
        description="CrateMate — clean up music files and organize your library. "
                    "Run with no arguments for the interactive menu.",
    )
    parser.add_argument("targets", nargs="*", metavar="target",
                        help="Folder, song, playlist or Serato crate: Autopilot cleans names, finds "
                             "genre, mood and year, and sets cue points. Nothing else")
    parser.add_argument("--import-only", action="store_true",
                        help="Only copy a folder into the library with clean names and tags")
    parser.add_argument("--rekordbox", action="store_true",
                        help="Write rekordbox.xml with cues, grids and playlists")
    parser.add_argument("--traktor", action="store_true", help="The same as a Traktor .nml file")
    parser.add_argument("--loudness", nargs="*", metavar="PATH",
                        help="Measure loudness and write LUFS and ReplayGain tags")
    parser.add_argument("--djay", action="store_true",
                        help="Copy the cues djay Pro set into your files, for Serato (with --overwrite-cues: "
                             "also over cues of your own)")
    parser.add_argument("--retry-tags", action="store_true",
                        help="Search again for tracks whose tags couldn't be found")
    parser.add_argument("--version", action="version", version=f"CrateMate {VERSION}")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview what would happen without changing any files")
    parser.add_argument("--library", default=None,
                        help=f"Library directory (default: {get_library_dir()})")
    parser.add_argument("-y", "--yes", action="store_true",
                        help="Don't ask for confirmation before deleting/renaming (for scripts)")
    parser.add_argument("--gemini", action="store_true",
                        help="Have Google sort out messy file names first (sends the names)")
    parser.add_argument("--fix-tags", action="store_true",
                        help="Update genre and year from YouTube Music, YouTube and "
                             "Google Search: two of them must agree")
    parser.add_argument("--everything", action="store_true",
                        help="With --fix-tags: also songs CrateMate has tagged before")
    parser.add_argument("--remove-dupes", action="store_true",
                        help="Find and remove duplicate tracks, keeping highest quality format")
    parser.add_argument("--clean-source", metavar="FOLDER",
                        help="Delete source files that already have a copy in the library")
    parser.add_argument("--convert-flac", action="store_true",
                        help="Batch-convert all FLAC files in the library to 320kbps MP3")
    parser.add_argument("--convert-videos", action="store_true",
                        help="Turn MKV and WebM videos of the library into MP4s, which Serato can open")
    parser.add_argument("--keep-videos", action="store_true",
                        help="Keep the original videos after --convert-videos")
    parser.add_argument("--keep-flac", action="store_true",
                        help="Keep the original FLACs after --convert-flac")
    parser.add_argument("--mp3", action="store_true",
                        help="Convert FLAC files to MP3 during import (use with a folder argument)")
    parser.add_argument("--ai-genres", action="store_true",
                        help="Look up the genre of your songs online and write it to their tags")
    parser.add_argument("--organize", action="store_true",
                        help="Move files into genre subfolders (use with --ai-genres)")
    parser.add_argument("--clean-names", action="store_true",
                        help="Name the library's files \"Artist - Title (Mix)\", as Autopilot does")
    parser.add_argument("--batch-rename", action="store_true",
                        help="Have Google sort out messy file names, then rename the files (sends the names)")
    parser.add_argument("--detect-fakes", nargs="*", metavar="PATH",
                        help="Detect fake bitrates via spectral analysis. Pass file/folder paths, "
                             "or omit to scan entire library")
    parser.add_argument("--lossless", action="store_true",
                        help="Also scan lossless files for transcode artifacts (use with --detect-fakes)")
    parser.add_argument("--tracksense", "--auto-cues", nargs="*", metavar="TARGET",
                        help="Find song sections and write Serato hot cues and [E1-10] energy "
                             "comments. Pass folders, tracks, Serato crates (name or .crate "
                             "file) or all-crates, or omit for the entire library")
    parser.add_argument("--cue-preset", default=None, metavar="PRESET",
                        help="automatic (default), mix_points, vocal_sections, custom (the one "
                             "saved last) or the name of a saved preset (use with --tracksense)")
    parser.add_argument("--overwrite-cues", action="store_true",
                        help="Replace hot cues tracks already have (use with --tracksense)")
    parser.add_argument("--serato-crates", action="store_true",
                        help="Also sort the tracks into Serato energy and intro-length crates "
                             "(use with --tracksense)")
    parser.add_argument("--learn-cues", metavar="FOLDER_OR_CRATE",
                        help="Learn a custom cue preset from tracks you have cued in Serato")
    parser.add_argument("--convert-cued", action="store_true",
                        help="With --convert-flac: also convert FLACs that have Serato cues "
                             "(the MP3s won't have them)")
    parser.add_argument("--scan", action="store_true",
                        help="Update the library list used for searching, crates and song lists")
    parser.add_argument("--health", action="store_true",
                        help="Show what is missing or wrong in the library")
    parser.add_argument("--serato-sync", action="store_true",
                        help="Send waiting file changes to Serato now (close Serato DJ first)")
    parser.add_argument("--serato-backups", action="store_true", help="List Serato backups")
    parser.add_argument("--restore-serato", metavar="BACKUP", help="Restore a Serato backup")
    parser.add_argument("--sort-crate", metavar="CRATE",
                        help="Sort a Serato crate (see --by); default is a harmonic mix order")
    parser.add_argument("--by", choices=list(CRATE_ORDERS), default=None,
                        help="Order for --sort-crate")
    parser.add_argument("--smart-crates", action="store_true",
                        help="Refresh your smart crates in Serato")
    parser.add_argument("--crate-template", metavar="LEVELS",
                        help="Make crates by levels, e.g. genre,decade,energy")
    g = parser.add_argument_group("Serato Crate Studio (every drive; add --dry-run to preview)")
    g.add_argument("--crate-list", action="store_true", help="Every crate, with missing songs")
    g.add_argument("--crate-create", metavar="NAME", help="New crate; \"House/Deep\" puts it in House")
    g.add_argument("--crate-rename", nargs=2, metavar=("OLD", "NEW"), help="Rename or move a crate")
    g.add_argument("--crate-delete", metavar="NAME", help="Delete a crate (the music stays)")
    g.add_argument("--cascade", action="store_true",
                   help="With --crate-delete: the crates inside it too")
    g.add_argument("--crate-repair", nargs="?", const="*", metavar="CRATE",
                   help="Find missing songs on every drive and copy them to where Serato looks")
    g.add_argument("--search-dir", action="append", metavar="DIR",
                   help="With --crate-repair: look here (repeat for more folders)")
    g.add_argument("--relink-only", action="store_true",
                   help="With --crate-repair: point Serato at the songs, copy nothing")
    g.add_argument("--folders-to-crates", metavar="FOLDER", help="A crate for every folder")
    g.add_argument("--parent-crate", metavar="NAME", help="With --folders-to-crates: put them in here")
    g.add_argument("--copy-to-library", action="store_true",
                   help="With --folders-to-crates: copy the music to the library first")
    g.add_argument("--crates-to-folders", metavar="CRATE", help="Copy a crate's music to folders")
    g.add_argument("--out", metavar="FOLDER", help="With --crates-to-folders: where to")
    g.add_argument("--numbered", action="store_true",
                   help="With --crates-to-folders: 01 - Artist - Title")
    g.add_argument("--crate-command", metavar="TEXT",
                   help=f"Reorganize crates in your own words, e.g. \"{EXAMPLES[0]}\"")
    g.add_argument("--crate-sync", action="store_true",
                   help="Put every crate track in Serato's library and clear wrong missing marks")
    g.add_argument("--organize-crates", action="store_true",
                   help="Crates by country and genre, decade, energy, BPM and mood")
    g.add_argument("--smart-crate", nargs=2, metavar=("NAME", "RULES"),
                   help="A crate that fills itself, e.g. \"Island\" \"90s & 2000s Ugandan Reggae, "
                        "95-112 BPM, energy 6-9\"")
    g.add_argument("--gig-backup", nargs="?", const="*", metavar="FOLDER",
                   help="Gig Snapshot: every crate, Serato library and CrateMate database in one ZIP")
    parser.add_argument("--link-countries", action="store_true",
                        help="Genres of artists whose country is known say it: Reggae → Ugandan Reggae")
    parser.add_argument("--compare", metavar="FILE",
                        help="Which songs of a text or CSV list are in the library")
    parser.add_argument("--playlist", metavar="LINK",
                        help="Put a Spotify or YouTube playlist's songs in a Serato crate")
    parser.add_argument("--import-new", action="store_true",
                        help="Run Autopilot on new songs in the watch folders")
    parser.add_argument("--moods", action="store_true",
                        help="Look up each song's mood online (names and tags are sent, never sound)")
    parser.add_argument("--similar", metavar="TRACK", help="Tracks that sound like this one")
    parser.add_argument("--undo", nargs="?", type=int, const=1, metavar="N",
                        help="Undo the most recent operation, or only the N-th of --history")
    parser.add_argument("--stage", default="", metavar="NAME",
                        help="With --undo: only this stage of an Autopilot run, such as Auto-cue")
    parser.add_argument("--history", action="store_true", help="List what can be undone")
    parser.add_argument("--exact-cues", choices=("on", "off"),
                        help="Find sections with the large models too: a minute or more a song without a "
                             "good graphics card. It stays set; off to begin with")
    parser.add_argument("--empty-trash", action="store_true",
                        help="Permanently delete files CrateMate moved to its trash "
                             "(duplicates, cleaned-up sources, converted FLACs)")
    parser.add_argument("--splash", action="store_true",
                        help="Play the splash animation and exit (for recording)")
    return parser


_STUDIO_ACTIONS = ("crate_list", "crate_create", "crate_rename", "crate_delete", "crate_repair",
                   "folders_to_crates", "crates_to_folders", "crate_command", "crate_sync",
                   "organize_crates", "smart_crate", "gig_backup")
_LIBRARY_ACTIONS = ("scan", "health", "serato_sync", "serato_backups", "restore_serato",
                    "sort_crate", "smart_crates", "crate_template", "compare", "playlist",
                    "import_new", "moods", "similar", "link_countries", *_STUDIO_ACTIONS)


def _find_crate(name: str) -> str:
    want = re.sub(r"\s*(?:%%|›|/)\s*", " › ", name).strip().lower()
    for c in list_serato_crates(get_library_dir()):
        if c["name"].lower() == want or c["file"] == name:
            return c["file"]
    raise ValueError(f"No Serato crate called {name}")


def _print_crates() -> None:
    tree = crate_tree()
    for d in tree["drives"]:
        db = d["db"]
        print(f"  {C_BOLD}{d['drive']}{C_RESET}  "
              f"{_many(d['tracks'], 'song')}, {d['missing']} missing, "
              f"{'in step' if db['exists'] and not db['unlisted'] and not db['stale'] else 'library file needs an update'}")
        for c in (c for c in tree["crates"] if c["serato"] == d["serato"]):
            depth = c["name"].count(" › ")
            gone = f"  {C_RED}{c['missing']} missing{C_RESET}" if c["missing"] else ""
            print(f"    {'  ' * depth}{c['name'].split(' › ')[-1]}  {C_DIM}{c['tracks']}{C_RESET}{gone}")
    if not tree["drives"]:
        print("  No Serato library found on any drive")


def _studio_action(args) -> None:
    dry = args.dry_run
    if args.crate_list:
        _print_crates()
    elif args.crate_create:
        manage_crate("create", name=args.crate_create, dry_run=dry)
    elif args.crate_rename:
        for f in find_crates(args.crate_rename[0]):
            manage_crate("rename", str(f), name=args.crate_rename[1], dry_run=dry)
    elif args.crate_delete:
        for f in find_crates(args.crate_delete):
            manage_crate("delete", str(f), dry_run=dry, cascade=args.cascade)
    elif args.crate_repair:
        names = None if args.crate_repair == "*" else [args.crate_repair]
        repair_missing_crate_tracks(names, args.search_dir, args.relink_only, dry)
    elif args.folders_to_crates:
        folders_to_crates(args.folders_to_crates, args.parent_crate or "", args.copy_to_library, dry_run=dry)
    elif args.crates_to_folders:
        if not args.out:
            raise ValueError("Say where to with --out FOLDER.")
        crates_to_folders(args.crates_to_folders, args.out, numbered=args.numbered, dry_run=dry)
    elif args.crate_sync:
        sync_all_databases(dry)
    else:  # these read the library list
        scan_library(quiet=True)
        if args.crate_command:
            reorganize_crates_by_command(args.crate_command, dry_run=dry)
        elif args.organize_crates:
            organize_library_crates(dry_run=dry)
        elif args.smart_crate:
            create_smart_rule_crate(*args.smart_crate, dry_run=dry)


def _menu_studio() -> None:
    """Serato Crate Studio: the same commands as the options, asked one by one."""
    def ask(text):
        return _clean_path_input(_prompt(f"  {C_YELLOW}{text}: {C_RESET}"))

    def run(*argv):
        _studio_action(build_parser().parse_args([*argv, *(["--dry-run"] if ask_dry_run() else [])]))
    while True:
        print(f"\n  {C_BOLD}Serato Crate Studio{C_RESET}")
        for i, text in enumerate(("Show crates and missing songs", "New crate", "Rename or move a crate",
                                  "Delete a crate", "Find missing songs", "Folder to crates", "Crate to folder",
                                  "Reorganize in your own words", "Update Serato's library file",
                                  "Organize the library: country, decade, energy, BPM, mood",
                                  "Smart crate by rules", "Gig Snapshot"), 1):
            print(f" {C_GREEN}{i:>2}{C_RESET}  {text}")
        print(f"  {C_DIM}b{C_RESET}  Back")
        choice = _prompt(f"  {C_CYAN}crates>{C_RESET} ").strip().lower()
        try:
            if choice in ("b", "back", "q", ""):
                return
            if choice == "1":
                _print_crates()
            elif choice == "2":
                run("--crate-create", ask("Name (House/Deep: inside House)"))
            elif choice == "3":
                run("--crate-rename", ask("Crate"), ask("New name"))
            elif choice == "4":
                name = ask("Crate")
                run("--crate-delete", name, *(["--cascade"] if _ask_yes_no("The crates inside it too?") else []))
            elif choice == "5":
                name, folder = ask("Crate (enter for all)"), ask("Folder to look in (enter for every drive)")
                run("--crate-repair", *([name] if name else []), *(["--search-dir", folder] if folder else []),
                    *(["--relink-only"] if _ask_yes_no("Only relink, copy nothing?") else []))
            elif choice == "6":
                folder, parent = ask("Folder"), ask("Put them in crate (enter for none)")
                run("--folders-to-crates", folder, *(["--parent-crate", parent] if parent else []))
            elif choice == "7":
                run("--crates-to-folders", ask("Crate"), "--out", ask("Folder"),
                    *(["--numbered"] if _ask_yes_no("Number the files?") else []))
            elif choice == "8":
                print(f"  {C_DIM}For example: {'; '.join(EXAMPLES[:3])}{C_RESET}")
                run("--crate-command", ask("What to do"))
            elif choice == "9":
                run("--crate-sync")
            elif choice == "10":
                run("--organize-crates")
            elif choice == "11":
                run("--smart-crate", ask("Name"), ask("Rules, e.g. 90s Ugandan Reggae, 95-112 BPM, energy 6-9"))
            elif choice == "12":
                gig_backup(ask("Folder (enter for CrateMate's own)"))
        except ValueError as e:
            _abort_active_progress()
            print(f"  {C_RED}{e}{C_RESET}")
        except SystemExit:  # an empty answer
            pass


def _library_action(args) -> None:
    """The library, crate and new-music commands."""
    if args.serato_backups:
        for b in list_serato_backups():
            print(f"  {b['file']}  {_many(b['crates'], 'crate')}  {C_DIM}{b['reason']}{C_RESET}")
        return
    if args.restore_serato:
        restore_serato_backup(args.restore_serato)
        return
    if args.serato_sync:
        if not serato_queue_size():
            print("  Nothing is waiting for Serato")
        flush_serato_queue()
        run_serato_jobs()
        return
    if args.import_new:
        import_watched(args.dry_run, wait=True)
        return
    if args.gig_backup:
        gig_backup("" if args.gig_backup == "*" else os.path.expanduser(_clean_path_input(args.gig_backup)))
        return
    if any(getattr(args, n) for n in _STUDIO_ACTIONS):
        _studio_action(args)
        return
    scan_library(quiet=not args.scan)
    if args.health:
        h = library_health()
        print(f"  {_many(h['total'], 'song')}, score {h['score']}/100")
        for i in h["issues"]:
            print(f"    {i['count']:>6}  {i['title']}")
        for c in h["crates"]:
            print(f"    {c['missing']:>6}  missing in crate {c['name']}")
    elif args.sort_crate:
        manage_crate("sort", _find_crate(args.sort_crate), order=args.by or "harmonic",
                     dry_run=args.dry_run)
    elif args.smart_crates:
        refresh_smart_crates(dry_run=args.dry_run)
    elif args.crate_template:
        build_template([x.strip() for x in args.crate_template.split(",")], dry_run=args.dry_run)
    elif args.compare or args.playlist:
        if args.compare:
            items = compare_song_list(file=args.compare, use_gemini=True)
            for x in items:
                if x["status"] != "have":
                    print(f"    {x['status']:<8} {x['artist']} - {x['title']}"
                          + (f"  (maybe {x['match']})" if x["match"] else ""))
        else:
            import_playlist(args.playlist, args.dry_run, use_gemini=True)
    elif args.link_countries:
        link_countries(dry_run=args.dry_run)
    elif args.moods:
        detect_moods()
    elif args.similar:
        p = os.path.abspath(os.path.expanduser(_clean_path_input(args.similar)))
        analyze_sound()
        for t in similar_tracks(p)["tracks"][:20]:
            print(f"    {t['score']:>3}%  {t['name']}  {C_DIM}{', '.join(t['why'])}{C_RESET}")


def main(argv: list[str] | None = None):
    _setup_console()
    if not _colors_supported():
        _disable_colors()

    parser = build_parser()
    args = parser.parse_args(argv)

    if args.splash:
        _splash_animation(hold=True)
        # Clear the splash before printing the menu
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
        library_dir = get_library_dir()
        show_header(library_dir, _count_library(library_dir))
        print()
        show_menu()
        print(f"  {C_CYAN}>{C_RESET} ", end="", flush=True)
        time.sleep(5)
        return

    actions = [name for name, on in (
        ("folder", bool(args.targets)), ("--retry-tags", args.retry_tags),
        ("--loudness", args.loudness is not None), ("--djay", args.djay),
        ("--rekordbox/--traktor", (args.rekordbox or args.traktor) and not args.targets),
        ("--fix-tags", args.fix_tags), ("--remove-dupes", args.remove_dupes),
        ("--clean-source", bool(args.clean_source)),
        ("--convert-flac", args.convert_flac), ("--convert-videos", args.convert_videos), ("--ai-genres", args.ai_genres),
        ("--batch-rename", args.batch_rename), ("--clean-names", args.clean_names), ("--undo", args.undo is not None), ("--history", args.history),
        ("--empty-trash", args.empty_trash),
        ("--tracksense", args.tracksense is not None),
        ("--learn-cues", bool(args.learn_cues)),
        ("--detect-fakes", args.detect_fakes is not None),
        *((f"--{n.replace('_', '-')}", bool(getattr(args, n))) for n in _LIBRARY_ACTIONS)) if on]
    if len(actions) > 1:
        parser.error(f"choose one operation at a time (got {', '.join(actions)})")
    if args.exact_cues:
        quick_listening(args.exact_cues == "off")
        print(f"  Sections are found {'by the large models' if args.exact_cues == 'on' else 'the quick way'}")
        if not actions:
            return
    is_interactive = not actions

    # Options that only make sense alongside a specific operation
    for flag, on, needs in (("--organize", args.organize, "--ai-genres"),
                            ("--everything", args.everything, "--fix-tags"),
                            ("--stage", args.stage, "--undo"),
                            ("--lossless", args.lossless, "--detect-fakes"),
                            ("--keep-flac", args.keep_flac, "--convert-flac"),
                            ("--keep-videos", args.keep_videos, "--convert-videos"),
                            ("--convert-cued", args.convert_cued, "--convert-flac"),
                            ("--by", args.by, "--sort-crate"),
                            ("--cascade", args.cascade, "--crate-delete"),
                            ("--search-dir", args.search_dir, "--crate-repair"),
                            ("--relink-only", args.relink_only, "--crate-repair"),
                            ("--parent-crate", args.parent_crate, "--folders-to-crates"),
                            ("--copy-to-library", args.copy_to_library, "--folders-to-crates"),
                            ("--out", args.out, "--crates-to-folders"),
                            ("--numbered", args.numbered, "--crates-to-folders"),
                            ("--cue-preset", args.cue_preset, "--tracksense"),
                            ("--overwrite-cues", args.overwrite_cues, "--tracksense"),
                            ("--serato-crates", args.serato_crates, "--tracksense"),
                            ("--mp3", args.mp3, "folder"),
                            ("--import-only", args.import_only, "folder"),
                            ("--gemini", args.gemini, "folder")):
        if on and needs not in actions:
            parser.error(f"{flag} only works together with "
                         + ("a folder to import" if needs == "folder" else needs))

    # First-run: show setup wizard if no config exists at all (interactive mode only)
    if is_interactive:
        no_config = (not CONFIG_FILE.exists() and not (CONFIG_DIR / ".env").exists()
                     and not _OLD_CONFIG_FILE.exists())
        if no_config:
            _first_run_setup()
        _check_api_keys()
        interactive_menu()
        return

    if args.yes:
        _share("_ASSUME_YES", True)

    library_dir = Path(os.path.expanduser(_clean_path_input(args.library))) \
        if args.library else get_library_dir()

    if args.remove_dupes:
        remove_duplicates(library_dir, args.dry_run)
        return

    if args.fix_tags:
        fix_all_tags(library_dir, args.dry_run, args.everything)
        return

    if args.clean_source:
        source = Path(os.path.expanduser(_clean_path_input(args.clean_source)))
        if not source.is_dir():
            print(f"Not a directory: {source}")
            sys.exit(1)
        clean_source_folder(source, library_dir, args.dry_run)
        return

    if args.convert_videos:
        batch_convert_videos(library_dir, args.dry_run, keep_original=args.keep_videos)
        return

    if args.convert_flac:
        if not check_ffmpeg():
            print(f"FFmpeg not found. {ffmpeg_install_hint()}")
            sys.exit(1)
        batch_convert_flac(library_dir, args.dry_run, keep_original=args.keep_flac,
                           convert_cued=args.convert_cued)
        return

    if args.ai_genres:
        ai_genre_tag(library_dir, args.dry_run, organize=args.organize)
        return

    if args.clean_names:
        clean_names(library_dir, args.dry_run)
        return

    if args.batch_rename:
        batch_rename_library(library_dir, args.dry_run)
        return

    if args.history:
        show_history()
        return

    if args.undo is not None:
        try:
            undo_step(args.undo, args.stage)
        except ValueError as e:
            print(f"  {C_RED}{e}{C_RESET}")
            sys.exit(1)
        return

    if args.empty_trash:
        empty_trash(library_dir, args.dry_run)
        return

    if any(getattr(args, n) for n in _LIBRARY_ACTIONS):
        try:
            _library_action(args)
        except ValueError as e:
            _abort_active_progress()
            print(f"  {C_RED}{e}{C_RESET}")
            sys.exit(1)
        return

    if args.tracksense is not None or args.learn_cues:
        try:
            if args.learn_cues:
                learn_magic_cue_preset(args.learn_cues, library_dir=library_dir)
            else:
                auto_cue(library_dir, args.dry_run, args.tracksense, args.cue_preset,
                           overwrite_cues=args.overwrite_cues or None,
                           serato_crates=args.serato_crates)
        except ValueError as e:
            print(f"  {C_RED}{e}{C_RESET}")
            sys.exit(1)
        return

    if args.detect_fakes is not None:
        targets = ([Path(os.path.expanduser(_clean_path_input(p))) for p in args.detect_fakes]
                   if args.detect_fakes else None)
        analyze_bitrate_quality(library_dir, include_lossless=args.lossless,
                                target_paths=targets)
        return

    try:
        if args.retry_tags:
            retry_failed(args.dry_run)
            return
        if args.djay:
            link_djay(args.dry_run, args.overwrite_cues)
            return
        if args.loudness is not None:
            tag_loudness(args.loudness or [library_dir], args.dry_run, quality=True)
            return
        if not args.targets:
            export_dj_software([k for k in ("rekordbox", "traktor") if getattr(args, k)],
                               dry_run=args.dry_run)
            return
        if not (args.import_only or args.mp3 or args.gemini):
            run_autopilot(args.targets, args.dry_run, library_dir)
            if not args.dry_run:
                refresh_own_crates()  # as after every change: only those that exist
            kinds = [k for k in ("rekordbox", "traktor") if getattr(args, k)]
            if kinds and not args.dry_run:
                export_dj_software(kinds)
            return
    except ValueError as e:
        _abort_active_progress()
        print(f"  {C_RED}{e}{C_RESET}")
        sys.exit(1)

    if len(args.targets) > 1:
        parser.error("import one folder at a time")
    folder = Path(os.path.expanduser(_clean_path_input(args.targets[0])))
    if not folder.is_dir():
        print(f"Not a directory: {folder}")
        sys.exit(1)

    process_folder(folder, library_dir, args.dry_run, args.gemini, convert_flac=args.mp3)


def _crates_follow() -> None:
    """After a command that changed tags: CrateMate's own crates follow."""
    changing = {"--fix-tags", "--ai-genres", "--undo", "--remove-dupes", "--batch-rename", "--clean-names", "--moods",
                "--link-countries", "--retry-tags", "--tracksense", "--auto-cues", "--import-only"}
    if changing & set(sys.argv) and "--dry-run" not in sys.argv:
        try:
            scan_library(quiet=True)
            refresh_own_crates()
        except (ValueError, OSError) as e:
            print(f"  {C_YELLOW}Crates weren't brought up to date: {e}{C_RESET}")


def run() -> None:
    """Console entry point: friendly handling of Ctrl+C and crashes.

    When the Windows .exe is double-clicked its console window closes the
    moment the process exits — so on a crash, keep it open long enough for
    the user to read (and report) the error.
    """
    try:
        main()
        _crates_follow()
    except KeyboardInterrupt:
        _abort_active_progress()
        print("\n  Interrupted.")
        sys.exit(130)
    except Exception:
        _abort_active_progress()
        import traceback
        print("\n  CrateMate hit an unexpected error:\n", file=sys.stderr)
        traceback.print_exc()
        print("\n  Please report this at the project's GitHub Issues page.", file=sys.stderr)
        if IS_FROZEN and IS_WINDOWS:
            try:
                input("\n  Press Enter to close...")
            except (EOFError, KeyboardInterrupt):
                pass
        sys.exit(1)
