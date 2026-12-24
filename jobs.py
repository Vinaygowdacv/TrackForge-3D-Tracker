"""Manage one isolated native solver process, leaving Blender's UI responsive."""
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import bpy
from bpy.app.handlers import persistent

active = None


def load_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def redraw():
    for wm in bpy.data.window_managers:
        for win in wm.windows:
            for area in win.screen.areas:
                if area.type in {'CLIP_EDITOR', 'VIEW_3D'}:
                    area.tag_redraw()


def cleanup_intermediates(folder):
    for name in ("frames", "sparse"):
        shutil.rmtree(folder / name, ignore_errors=True)
    for file in folder.glob("tracks.db*"):
        try:
            file.unlink()
        except OSError:
            pass


def start(clip):
    global active
    if active is not None:
        raise ValueError("A tracking job is already running. Finish or cancel it first.")
    if clip is None or clip.source != 'MOVIE':
        raise ValueError("Open a movie file in the Movie Clip Editor first.")
    if clip.frame_offset:
        raise ValueError("Set Movie Clip frame offset to zero, or open an untrimmed copy of the clip.")
    s = clip.tf3d
    src = Path(bpy.path.abspath(clip.filepath, library=clip.library)).resolve()
    size = list(clip.size)
    if not src.is_file() or min(size) < 1 or clip.frame_duration < 1:
        raise ValueError("Blender could not read this movie. Relink it or choose a different file.")
    last = s.last or clip.frame_duration
    if last > clip.frame_duration or last < s.first:
        raise ValueError(f"Choose a valid range within frames 1–{clip.frame_duration}.")
    if len(range(s.first, last + 1, s.step)) + bool((last-s.first) % s.step) < 3:
        raise ValueError("Choose at least three sampled frames. Increase the range or reduce the frame step.")
    roots = []
    for name in ("av", "pycolmap"):
        spec = importlib.util.find_spec(name)
        if not spec or not spec.origin:
            raise ValueError(f"Bundled module {name} is missing. Install the ZIP in an official Blender 4.2–4.5 x64 build.")
        parent = str(Path(spec.origin).parent.parent)
        if parent not in roots:
            roots.append(parent)
    binary = Path(sys.executable)
    if sys.version_info[:2] != (3, 11) or not binary.is_file() or 'python' not in binary.name.lower():
        raise ValueError("This package uses the Python 3.11 bundled in official Blender 4.2–4.5 x64 builds.")
    cache = (Path(bpy.path.abspath(s.directory)).resolve() if s.directory else
             Path(bpy.utils.extension_path_user(__package__, path="solves", create=True)))
    cache.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="solve-", dir=cache))
    info = src.stat()
    config = dict(source=str(src), size=size, first=s.first, last=last, step=s.step,
                  quality=s.quality, solver=s.solver, pairing=s.pairing, threads=s.threads,
                  focal=s.focal, keep=s.keep, module_paths=roots, fingerprint=[info.st_size, info.st_mtime_ns])
    (folder / "job.json").write_text(json.dumps(config), encoding="utf8")
    env = os.environ.copy()
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        env[key] = str(s.threads)
    cmd = [str(binary), "-I", "-u", str(Path(__file__).with_name("worker.py")), str(folder)]
    with (folder / "solver.log").open("wb") as output:
        proc = subprocess.Popen(cmd, stdout=output, stderr=subprocess.STDOUT, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    active = dict(process=proc, folder=folder, clip=clip, keep=s.keep, cancel=False)
    s.last_dir = str(folder)
    s.stage, s.detail = "Starting solver", "Loading the bundled CPU engine"
    if not bpy.app.timers.is_registered(poll):
        bpy.app.timers.register(poll, first_interval=0.25)
    redraw()


def progress_detail(folder, stage, fallback):
    # Adapt the upstream extract/match log counters. Read a bounded tail for large shots.
    if stage not in {"Finding features", "Matching features"}:
        return fallback
    try:
        with (folder / "solver.log").open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 12288))
            tail = log.read().decode("utf8", errors="replace")
    except OSError:
        return fallback
    if stage == "Finding features":
        matches = re.findall(r"Processed file \[(\d+)/(\d+)\]", tail)
        if matches:
            current, total = matches[-1]
            return f"Detected features in {current} of {total} sampled frames."
    else:
        matches = re.findall(r"Processing (image|block) \[([0-9/, ]+)\]", tail)
        if matches:
            kind, counter = matches[-1]
            return f"Matching {kind} {counter}."
    return fallback


def poll():
    global active
    if active is None:
        return None
    task = active
    proc, folder, clip = task["process"], task["folder"], task["clip"]
    code = proc.poll()
    try:
        s = clip.tf3d
    except ReferenceError:
        stop()
        return None
    try:
        status = load_json(folder / "status.json")
    except (ValueError, OSError):
        status = {}
    if code is None:
        if not task["cancel"] and status:
            s.stage = status["stage"]
            s.detail = progress_detail(folder, s.stage, status["detail"])
        redraw()
        return 0.5
    active = None
    if task["cancel"]:
        s.stage, s.detail = "Cancelled", "The tracking process has stopped."
    elif code == 0 and (folder / "result.json").is_file() and (folder / "scene.npz").is_file():
        result = load_json(folder / "result.json")
        s.result_dir = str(folder)
        s.summary = json.dumps({k: result[k] for k in ("sampled", "solved", "points", "error", "pairs", "max_gap", "first_solved", "last_solved")})
        s.stage, s.detail = "Solve ready", "Build the tracking scene to inspect the camera."
    else:
        s.stage = "Solve failed"
        s.detail = status.get("detail") if status.get("stage") == "Solve failed" else f"Solver exited with code {code}. Open the latest log for details."
    if not task["keep"]:
        cleanup_intermediates(folder)
    redraw()
    return None


def cancel():
    if active:
        active["cancel"] = True
        if active["process"].poll() is None:
            active["process"].terminate()
        try:
            active["clip"].tf3d.stage = "Cancelling"
        except ReferenceError:
            pass


@persistent
def stop(*args):
    global active
    if active:
        task = active
        cancel()
        try:
            task["process"].wait(timeout=2)
        except subprocess.TimeoutExpired:
            task["process"].kill()
            task["process"].wait()
        if not task["keep"]:
            cleanup_intermediates(task["folder"])
        try:
            task["clip"].tf3d.stage = "Cancelled"
            task["clip"].tf3d.detail = "The tracking process stopped."
        except ReferenceError:
            pass
        active = None
    if bpy.app.timers.is_registered(poll):
        bpy.app.timers.unregister(poll)


def on_exit():
    # Blender may already have disposed RNA data. Touch only the child process here.
    if active and active["process"].poll() is None:
        proc = active["process"]
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if not active["keep"]:
            cleanup_intermediates(active["folder"])
