# Source and licenses

TrackForge 3D Tracker is a modified version of the tracking workflow in Carson Katri's **glomap-blender**, commit `21f10fc67fad494f07d47dcfbe59f66e3bec88d3`. The Blender extension source in this archive is distributed under GPL-3.0-or-later. See LICENSE.

https://github.com/carson-katri/glomap-blender/tree/21f10fc67fad494f07d47dcfbe59f66e3bec88d3

The extraction, matching and camera-to-world import in worker.py and scene_tools.py adapt src/utils.py and src/colmap/operators.py. The import retains the camera-axis conversion, camera parent, mesh point colors and source-footage background. The floor, origin and metric scale tools adapt the original operators. This edition changes the interface, uses COLMAP's integrated GLOMAP global solver, and adds an isolated CPU worker, shot selection, diagnostics, partial-coverage reporting and editable review tracks.

## Bundled components

- PyCOLMAP 4.0.4, including COLMAP's global mapping implementation based on GLOMAP. See licenses/COLMAP.txt, licenses/GLOMAP.txt and the wheel notices. https://github.com/colmap/colmap/tree/4.0.4
- PyAV 16.1.0 with its packaged FFmpeg libraries, used to decode footage. PyAV's author list and license are in the wheel's dist-info/licenses directory. https://github.com/PyAV-Org/PyAV/tree/v16.1.0
- PyAV binary builds and FFmpeg build information are available at https://github.com/PyAV-Org/pyav-ffmpeg and https://ffmpeg.org/
- Wheel archives are unmodified CPU distributions from PyPI. NumPy is supplied by Blender.

The bundled PyAV Linux binary reports FFmpeg 8.0.1. The LGPL version 3 text is included in licenses/LGPL-3.txt. FFmpeg source for that release is available at https://github.com/FFmpeg/FFmpeg/tree/n8.0.1 . See PyAV's build project for dependency sources, platform-specific configurations and patches.
