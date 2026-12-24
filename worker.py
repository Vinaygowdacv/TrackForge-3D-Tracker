"""Offline worker. Adapted from glomap-blender src/utils.py and src/colmap/operators.py."""
import json
import math
import os
from pathlib import Path
import shutil
import sys
import traceback


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, allow_nan=False), encoding="utf8")
    os.replace(temporary, path)


def decode(job, cfg, pc, np, status):
    import av
    images = job / "frames"
    images.mkdir()
    sampled = list(range(cfg["first"], cfg["last"] + 1, cfg["step"]))
    if sampled[-1] != cfg["last"]:
        sampled.append(cfg["last"])
    wanted = set(sampled)
    saved = 0
    with av.open(cfg["source"]) as video:
        stream = video.streams.video[0]
        fps = stream.average_rate or stream.guessed_rate
        if not fps or fps <= 0:
            raise ValueError("Cannot read a frame rate. Convert the shot to a constant-frame-rate movie.")
        if stream.sample_aspect_ratio and stream.sample_aspect_ratio != 1:
            raise ValueError("Convert anamorphic footage to square pixels before tracking.")
        first_time = None
        for index, frame in enumerate(video.decode(stream), 1):
            if frame.pts is not None and frame.time_base:
                timestamp = frame.pts * frame.time_base
                if first_time is None:
                    first_time = timestamp - (index - 1) / fps
                drift = abs(float((timestamp - first_time) * fps) - (index - 1))
                if drift > 0.55:
                    raise ValueError("The video uses irregular frame times. Convert it to constant frame rate and track the converted movie.")
            if index not in wanted:
                continue
            rgb = frame.to_ndarray(format="rgb24")
            # Match Blender's displayed dimensions for metadata-rotated phone footage.
            if (rgb.shape[1], rgb.shape[0]) != tuple(cfg["size"]):
                if abs(frame.rotation) != 90:
                    raise ValueError("Video and Movie Clip dimensions differ. Bake rotation and reload the movie.")
                rgb = np.ascontiguousarray(np.rot90(rgb, frame.rotation // 90))
            elif frame.rotation and (abs(frame.rotation) == 180 or rgb.shape[0] == rgb.shape[1]):
                raise ValueError("Bake the rotation metadata into the video pixels, then reopen the movie.")
            if (rgb.shape[1], rgb.shape[0]) != tuple(cfg["size"]):
                raise ValueError("Decoded dimensions changed. Convert the shot to a constant-size movie.")
            bitmap = pc.Bitmap.from_array(rgb)
            if not bitmap.write(images / f"{index:09d}.png"):
                raise OSError("Frame export failed. Check free disk space in the cache folder.")
            saved += 1
            if saved == 1 or saved % 5 == 0:
                status("Preparing frames", f"Decoded {saved} of {len(sampled)} samples")
            if index == cfg["last"]:
                break
    if saved != len(sampled):
        raise ValueError(f"Only {saved} of {len(sampled)} selected frames decoded. Shorten the range or transcode the clip.")
    return sampled, [fps.numerator, fps.denominator]


def reconstruct(job, cfg, pc, sampled, status):
    db = job / "tracks.db"
    images = job / "frames"
    sparse = job / "sparse"
    sparse.mkdir()
    threads = cfg["threads"]
    status("Finding features", f"Detecting SIFT points in {len(sampled)} images")
    reader = pc.ImageReaderOptions()
    reader.camera_model = "SIMPLE_PINHOLE"
    if cfg["focal"] > 0:
        width, height = cfg["size"]
        reader.camera_params = f"{width * cfg['focal'] / 36},{width / 2},{height / 2}"
    extraction = pc.FeatureExtractionOptions()
    extraction.num_threads = threads
    extraction.use_gpu = False
    sizes = {"FAST": (1024, 2500), "BALANCED": (1600, 5000), "DETAIL": (2400, 8192)}
    extraction.max_image_size, extraction.sift.max_num_features = sizes[cfg["quality"]]
    pc.extract_features(db, images, camera_mode=pc.CameraMode.SINGLE, reader_options=reader,
                        extraction_options=extraction, device=pc.Device.cpu)
    status("Matching features", "Comparing views and verifying image pairs")
    matching = pc.FeatureMatchingOptions()
    matching.use_gpu = False
    matching.num_threads = threads
    if cfg["pairing"] == "ALL":
        pc.match_exhaustive(db, matching_options=matching, device=pc.Device.cpu)
    else:
        pairing = pc.SequentialPairingOptions()
        pairing.loop_detection = False
        pairing.num_threads = threads
        pc.match_sequential(db, matching_options=matching, pairing_options=pairing, device=pc.Device.cpu)
    database = pc.Database.open(db)
    try:
        _, inliers = database.read_two_view_geometry_num_inliers()
        stats = {"features": database.num_keypoints(), "pairs": sum(n >= 15 for n in inliers)}
    finally:
        database.close()
    if stats["pairs"] < 2:
        raise ValueError("Too few verified image pairs. Use a textured shot with overlap, try step 1 or choose All pairs.")
    if cfg["solver"] == "GLOBAL":
        if not cfg["focal"]:
            status("Calibrating lens", "Estimating a shared focal length from the matched views")
            pc.calibrate_view_graph(db)
        status("Solving with GLOMAP", "Estimating camera poses and triangulating points")
        options = pc.GlobalPipelineOptions()
        options.num_threads = options.mapper.num_threads = threads
        options.mapper.global_positioning.use_gpu = False
        options.mapper.bundle_adjustment.ceres.use_gpu = False
        options.mapper.bundle_adjustment.ceres.solver_options.num_threads = threads
        options.mapper.bundle_adjustment.refine_focal_length = not bool(cfg["focal"])
        models = pc.global_mapping(db, images, sparse, options)
    else:
        status("Solving with COLMAP", "Registering views with the incremental mapper")
        options = pc.IncrementalPipelineOptions()
        options.num_threads = threads
        options.ba_use_gpu = False
        options.ba_refine_focal_length = not bool(cfg["focal"])
        options.min_model_size = min(len(sampled), options.min_model_size)
        models = pc.incremental_mapping(db, images, sparse, options)
    candidates = [m for m in models.values() if m.num_reg_images() >= 3 and m.num_points3D() > 0]
    if not candidates:
        raise ValueError("No usable 3D solve. Try the other solver, a known lens, or a shot with sideways camera motion.")
    model = max(candidates, key=lambda m: (m.num_reg_images(), m.num_points3D()))
    return model, stats


def export(job, model, stats, sampled, fps, cfg, np):
    model.update_point_3d_errors()
    model.extract_colors_for_all_images(job / "frames")
    images = sorted((model.image(i) for i in model.reg_image_ids()), key=lambda image: image.name)
    frames = [int(Path(image.name).stem) for image in images]
    poses = [image.cam_from_world().inverse().matrix() for image in images]
    points = list(model.points3D.items())
    positions = np.array([p.xyz for _, p in points], dtype=np.float32)
    colors = np.array([p.color for _, p in points], dtype=np.uint8)
    # Keep a limited set of long, low-error tracks for review in the Movie Clip Editor.
    selected = sorted(points, key=lambda item: (-item[1].track.length(), item[1].error))[:100]
    markers = []
    by_id = {image.image_id: (frame, image) for image, frame in zip(images, frames)}
    width, height = cfg["size"]
    for track_index, (_, point) in enumerate(selected):
        # GLOMAP can retain several features from one image on a 3D track.
        # Blender stores one marker per track per frame. Keep the closest observation.
        by_frame = {}
        for obs in point.track.elements:
            frame, image = by_id[obs.image_id]
            xy = image.points2D[obs.point2D_idx].xy
            expected = image.project_point(point.xyz)
            if expected is None:
                continue
            residual = float(np.linalg.norm(xy - expected))
            if frame not in by_frame or residual < by_frame[frame][0]:
                by_frame[frame] = (residual, xy)
        for frame, (_, (x, y)) in sorted(by_frame.items()):
            markers.append((track_index, frame, x / width, 1 - y / height))
    camera = model.camera(images[0].camera_id)
    error = model.compute_mean_reprojection_error()
    if not math.isfinite(error) or not np.isfinite(poses).all() or not np.isfinite(positions).all():
        raise ValueError("The solve produced invalid coordinates. Try another shot or the incremental mapper.")
    gaps = sorted(set(sampled) - set(frames))
    np.savez_compressed(job / "scene.npz", frames=frames, poses=poses, xyz=positions, rgb=colors,
                        markers=np.asarray(markers, dtype=np.float64).reshape(-1, 4))
    stats.update(sampled=len(sampled), solved=len(frames), points=len(points), error=error,
                 first=sampled[0], last=sampled[-1], first_solved=frames[0], last_solved=frames[-1],
                 missing=gaps, max_gap=max(b-a-1 for a,b in zip(frames,frames[1:])),
                 width=width, height=height, fps=fps, focal_px=camera.focal_length_x,
                 source=cfg["source"], fingerprint=cfg.get("fingerprint"), solver=cfg["solver"], step=cfg["step"])
    write_json(job / "result.json", stats)


def main(job, cfg):
    def status(stage, detail):
        write_json(job / "status.json", {"stage": stage, "detail": detail})
    try:
        sys.path[:0] = cfg["module_paths"]
        import numpy as np
        import pycolmap as pc
        if pc.__version__ != "4.0.4":
            raise ValueError(f"Expected bundled PyCOLMAP 4.0.4, found {pc.__version__}. Reinstall the extension in a clean local repository.")
        status("Preparing frames", "Opening video")
        sampled, fps = decode(job, cfg, pc, np, status)
        model, stats = reconstruct(job, cfg, pc, sampled, status)
        status("Preparing Blender scene", "Measuring projection error and collecting 3D points")
        export(job, model, stats, sampled, fps, cfg, np)
        status("Solve ready", "Build the tracking scene to add the animated camera")
        return 0
    except Exception as exc:
        traceback.print_exc()
        status("Solve failed", str(exc) or type(exc).__name__)
        return 1
    finally:
        if not cfg["keep"]:
            for name in ("frames", "sparse"):
                shutil.rmtree(job / name, ignore_errors=True)
            for file in job.glob("tracks.db*"):
                file.unlink(missing_ok=True)


if __name__ == "__main__":
    folder = Path(sys.argv[-1])
    raise SystemExit(main(folder, json.loads((folder / "job.json").read_text(encoding="utf8"))))
