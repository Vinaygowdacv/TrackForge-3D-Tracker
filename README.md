# TrackForge 3D Tracker

Offline 3D camera tracker extension for Blender. TrackForge detects and matches static details across frames on your CPU (using bundled PyCOLMAP / GLOMAP and PyAV), recovers the camera path, creates an animated Blender camera and sparse point cloud, and lets you composite the original footage straight into your final renders.

## Compatibility

| Blender Version | Platform | Python | Status |
| :--- | :--- | :--- | :--- |
| **Blender 4.2 – 4.5 (x64)** | Windows, Linux | 3.11 | **Supported** (matches bundled `cp311` wheels) |
| Blender 3.0 – 4.1 | Windows, Linux | 3.9 – 3.11 | Not supported (requires legacy `bl_info` add-on format; Extensions started in 4.2) |
| Blender 5.0+ | Windows, Linux | 3.13 | Not supported by this build (bundled wheels are `cp311` and camera f-curve setup targets 4.x; the render-footage compositor helper supports both 4.x and 5.x) |

## What's New in 1.0.1

- Added **Add Footage to Render** and **Remove Footage from Render** buttons in both the **Movie Clip Editor → TrackForge** panel and the **3D Viewport → TrackForge → Render Footage** panel.
- Automatically enables transparent film (`film_transparent`), enables compositing, and wires `Movie Clip → Scale (Render Size, Fit) → Alpha Over` while preserving any existing upstream compositor nodes.
- Restores the previous transparency setting and reconnects upstream nodes when removed.
- Warns if active Video Sequencer strips could override the compositor during rendering.

## Install

Use an official 64-bit Windows or Linux build of **Blender 4.2–4.5** (bundled Python 3.11).

1. Download **`TrackForge_3D_Tracker_1.0.1.zip`** from the [Releases](../../releases) page.
2. In Blender, go to **Edit → Preferences → Get Extensions**.
3. Open the top-right menu, choose **Install from Disk**, and select the complete ZIP.
4. Enable **TrackForge 3D Tracker** if prompted.

Keep the archive zipped. No external program, Python install, or network connection is needed at run time.

### Building the ZIP from Source

The pre-built wheel files are hosted inside the Release ZIP rather than tracked directly in Git. To rebuild the extension archive yourself, download these unmodified CPU wheels from PyPI into `wheels/`:

- `pycolmap-4.0.4-cp311-cp311-win_amd64.whl`
- `pycolmap-4.0.4-cp311-cp311-manylinux_2_28_x86_64.whl`
- `av-16.1.0-cp311-cp311-win_amd64.whl`
- `av-16.1.0-cp311-cp311-manylinux_2_28_x86_64.whl`

Then zip the repository contents (storing `.whl` files uncompressed is recommended) and install from disk in Blender 4.2–4.5.

## First shot

1. In any editor, use the editor-type selector in its top-left corner to switch to **Movie Clip Editor**. Press **N** and open **TrackForge**. Choose **Open** and select a movie.
2. Try a short range such as frames **1–60**. The source frame numbers start at 1. A last frame of 0 means the end of the movie. Set **Frame step** to 1 for a pose on each frame that the solver can register. Step 2 analyzes every other frame plus the final frame.
3. Choose **GLOMAP · Global** and **Balanced**, then **Track & Solve Camera**. The panel shows the current stage. **Cancel Solve** stops the active process. For limited RAM or an initial test use **Fast** and fewer CPU threads.
4. Check the number of solved frames against the number sampled. Mean reprojection error is the average distance in source-image pixels between a measured feature and its reconstructed projection. Inspect coverage and play the shot as well as reading the error.
5. Click **Build Tracking Scene**. By default, this sets the active camera, render size and percentage, pixel aspect, frame rate and timeline for the selected shot. Clear **Match scene to footage** to retain your scene settings. Your existing scene objects stay in place.
6. In the **3D Viewport**, press **Numpad 0**, or **View → Cameras → Active Camera**. Scrub the timeline to check the projected cloud against the original footage. The source movie appears as a camera-view background. To include the footage in final renders, click **Add Footage to Render** (available in both the **Movie Clip Editor → TrackForge** panel and the **3D Viewport → TrackForge → Render Footage** panel). This enables transparent film and composites the scaled movie clip behind your render layers. Click **Remove Footage from Render** to disconnect it and restore the previous transparency setting.
7. Optional: **Add 2D Review Tracks** adds up to 100 long, low-error feature tracks to the clip's Camera tracking object. Zoom into the Movie Clip Editor and scrub to inspect them. The solve is stored as ordinary camera keys. Editing a review marker changes that observation in Blender only.

## Orient and scale the shot

The first recovered camera starts at the world origin looking along +Y. The world scale is arbitrary until you supply a measured distance. The **TF • Alignment** parent moves the camera and cloud together.

Select **TF • Point Cloud** in the Outliner, switch to the 3D Viewport, press **Tab** for Edit Mode and **1** for vertex selection. Open **N → TrackForge**. Deselect all vertices with **Alt+A** before each selection. Use **Shift-click** to add individual vertices.

| Action | Pick | Result |
| --- | --- | --- |
| Set Floor | Three widely separated points on the same real floor | Rotates the floor level and places it at Z = 0. The camera side faces up. |
| Set Origin | One point, ideally on the floor | Moves that point to world (0, 0, 0). |
| Set Scale | Two points a known distance apart | Scales the reconstruction around their midpoint to the entered scene distance. |

For a measured floor layout, set the floor, set the scale, then set the final origin. Place a cube on the reconstructed floor and play the shot to judge drift.

## Controls and troubleshooting

| Situation | What to try |
| --- | --- |
| Short test on a CPU | Start with 30–60 frames, Fast detail and a frame step of 1. High detail detects more features and uses more RAM. |
| Camera fails to solve | Use a continuous shot with sideways motion, visible overlap and textured static objects at several distances. Try COLMAP · Incremental. Pure rotation, moving subjects, cuts and heavy motion blur can prevent a 3D solution. |
| Fast movement or missing camera poses | Use frame step 1. On a short shot use Advanced settings → Compare → All pairs. Long clips cost substantially more in this mode. |
| Good coverage but visible drift | Inspect markers near static edges. Enter a known horizontal 35 mm equivalent focal length for the recorded crop. Zero estimates the lens. A positive value locks it. Use lens-corrected footage for very wide cameras. |
| Framing differs from the plate | Use square-pixel footage, a fixed zoom and a constant frame rate. Bake stabilization, rotation or lens correction into the file before tracking if needed. The solver uses a centered pinhole camera. |
| Partial coverage | Only registered frames receive camera keys. Blender interpolates between keys and holds the nearest pose outside their span. The panel reports the largest interior gap. Open Result Folder contains result.json with the list of missing sampled frames. |
| Need to place the movie later on the timeline | Set Movie Clip **Frame Start** to the desired scene frame before building. Keep the separate **Frame Offset** at zero. |
| Need to inspect a failure | Click **Open Solver Log**. It opens solver.log in the latest run folder. The worker keeps the last successful result available if a later attempt fails. |

## Files and portability

Each run has a unique folder. Choose **Advanced settings → Cache folder** for a known destination before starting. The default is the extension's user data directory. Each run retains its log, settings and status. Successful runs also retain result.json and scene.npz for scene and marker import. **Keep frames and solver database** preserves full-resolution sampled PNGs, the SQLite feature database and COLMAP sparse model files. Leave it off to remove these larger intermediate files after completion or cancellation.

Save the .blend after building. The camera, points, animation and any imported markers are stored in it. Keep or relink the source movie for background playback. Keep the solve folder if you want to import the result again. The resulting cloud consists of measured vertices with colors.

See CREDITS.md for the upstream GitHub revision, changes and bundled components.
