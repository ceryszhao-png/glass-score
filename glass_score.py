"""Glass Score • turn a MusicXML file into a self-contained Blender scene."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def find_blender(requested=None):
    """Prefer an explicit executable, then PATH, then standard installations."""
    requested = requested or os.environ.get("BLENDER")
    candidates = [requested] if requested else [
        "blender",
        "/Applications/Blender.app/Contents/MacOS/Blender",
        str(Path.home() / "Applications/Blender.app/Contents/MacOS/Blender"),
    ]
    if not requested and sys.platform == "win32":
        base = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        candidates += sorted((base / "Blender Foundation").glob("Blender 5*/blender.exe"), reverse=True)
    for item in candidates:
        path = Path(item).expanduser()
        if path.suffix == ".app":
            path /= "Contents/MacOS/Blender"
        exe = shutil.which(str(path))
        if exe:
            return str(Path(exe).resolve())
    raise ValueError("Blender 5.2 not found. Pass --blender /path/to/blender.")


def output_folder(explicit, score):
    """Keep every run separate. Never replace someone's edited Blender file."""
    if explicit:
        out = Path(explicit).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise ValueError(f"Use a new or empty output folder: {out}")
        return out
    base = score.parent / "build" / score.stem
    for n in range(1, 10000):
        out = base if n == 1 else base.with_name(f"{base.name}-{n}")
        try:
            out.mkdir(parents=True)
        except FileExistsError:
            continue
        return out
    raise ValueError("Choose an empty folder with --output.")


def select_file():
    """Optional OS picker for a double-click launch. The CLI needs no Tk."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    try:
        return filedialog.askopenfilename(
            title="Glass Score · 选择钢琴谱 / Choose a score",
            filetypes=[("MusicXML", ("*.musicxml", "*.mxl", "*.xml")), ("All files", "*")],
        )
    finally:
        root.destroy()


def build(opts):
    from engrave import engrave
    source = Path(opts.score).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in (".xml", ".musicxml", ".mxl"):
        raise ValueError("Select a .musicxml, .xml or .mxl file.")
    audio = Path(opts.audio).expanduser().resolve() if opts.audio else None
    if audio and not audio.is_file():
        raise ValueError(f"Audio file not found: {audio}")
    executable = find_blender(opts.blender)
    cmd = [executable, "--background", "--factory-startup", "--disable-autoexec",
           "-t", "4"]
    out = output_folder(opts.output, source)
    print(f"[1/3] Engraving · 排谱  {source.name}", flush=True)
    scroll = engrave(source, out / "assets")
    print("[2/3] Baking · 生成跟拍动画", flush=True)
    args = ["--input", str(scroll), "--output-dir", str(out)]
    for name in ("fps", "width", "height", "samples", "hop_scale", "look_ahead", "view_width"):
        args.extend(["--" + name.replace("_", "-"), str(getattr(opts, name))])
    if audio:
        args.extend(["--audio", str(audio)])
    run_script = ["--python-exit-code", "1", "--python"]
    subprocess.run(cmd + run_script + [str(HERE / "scene.py"), "--"] + args, check=True)
    blend = out / "score.blend"
    if not blend.is_file():
        raise RuntimeError("The Blender scene was not created.")
    print("[3/3] Checking · 重新打开并逐帧检查", flush=True)
    report = out / "check.json"
    subprocess.run(cmd + [str(blend)] + run_script + [str(HERE / "verify.py"),
                   "--", "--report", str(report)], check=True)
    if not json.loads(report.read_text(encoding="utf-8"))["ok"]:
        raise RuntimeError(f"Scene verification failed. See {report}")
    return blend


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("score", nargs="?", help="MusicXML file. Omit to choose a file with Tk.")
    p.add_argument("-o", "--output", type=Path, help="New or empty folder. Default: build/<stem> next to the score.")
    p.add_argument("--blender", help="Blender executable or macOS .app path")
    p.add_argument("--audio", type=Path, help="Optional aligned local recording starting at time zero")
    p.add_argument("--fps", type=int, default=24)
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--height", type=int, default=720)
    p.add_argument("--samples", type=int, default=16)
    p.add_argument("--hop-scale", type=float, default=0.8)
    p.add_argument("--look-ahead", type=float, default=0.35, help="Camera lead, seconds")
    p.add_argument("--view-width", type=float, default=11.5, help="Minimum view width, scene units")
    opts = p.parse_args(argv)
    for name, low, high in (("fps", 1, 120), ("width", 64, 8192), ("height", 64, 8192),
                            ("samples", 1, 1024), ("hop_scale", 0, 4),
                            ("look_ahead", 0, 2), ("view_width", 2, 100)):
        value = getattr(opts, name)
        if not math.isfinite(value) or not low <= value <= high:
            p.error(f"--{name.replace('_', '-')} must be between {low} and {high}")
    try:
        if not opts.score:
            opts.score = select_file()
            if not opts.score:
                return 0
        result = build(opts)
    except (ImportError, OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Glass Score: {exc}", file=sys.stderr)
        return 1
    print(f"Ready · 已生成并核验\n{result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
