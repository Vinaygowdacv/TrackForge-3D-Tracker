"""Camera, point cloud and alignment tools adapted from glomap-blender's src/colmap/operators.py."""
import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector


def tag(obj, role, job):
    obj["trackforge_role"] = role
    obj["trackforge_job"] = str(job)


def get_result(clip):
    if clip is None or not clip.tf3d.result_dir:
        raise ValueError("Run a camera solve for this movie first.")
    job = Path(bpy.path.abspath(clip.tf3d.result_dir))
    stats = json.loads((job / "result.json").read_text(encoding="utf8"))
    src = Path(bpy.path.abspath(clip.filepath, library=clip.library)).resolve()
    if not src.is_file() or not src.samefile(stats["source"]):
        raise ValueError("The movie path has changed. Run a new solve for this clip.")
    info = src.stat()
    if [info.st_size, info.st_mtime_ns] != stats.get("fingerprint"):
        raise ValueError("The movie has changed on disk. Run a new solve before importing.")
    if clip.frame_offset != 0:
        raise ValueError("Set the Movie Clip frame offset to zero before importing.")
    return job, stats


def set_active(context, obj):
    for item in context.selected_objects:
        item.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def match_scene(scene, clip, data):
    render = scene.render
    render.resolution_x, render.resolution_y = data["width"], data["height"]
    render.resolution_percentage = 100
    render.pixel_aspect_x = render.pixel_aspect_y = 1
    n, d = data["fps"]
    render.fps = max(1, round(n / d))
    render.fps_base = render.fps * d / n
    start = clip.frame_start - 1
    scene.frame_start = start + data["first"]
    scene.frame_end = start + data["last"]
    scene.frame_set(start + data["first_solved"])


def build_scene(context, clip):
    import numpy as np
    job, stats = get_result(clip)
    scene = context.scene
    start = clip.frame_start - 1
    for obj in scene.objects:
        if obj.get("trackforge_role") == "camera" and obj.get("trackforge_job") == str(job) and obj.get("trackforge_start") == start:
            if clip.tf3d.match_scene:
                match_scene(scene, clip, stats)
            scene.camera = obj
            return "This solve is already in the scene. Its camera is active."
    with np.load(job / "scene.npz", allow_pickle=False) as data:
        frames, poses, xyz, rgb = (data[k] for k in ("frames", "poses", "xyz", "rgb"))
    collection = bpy.data.collections.new(f"TrackForge • {clip.name}")
    scene.collection.children.link(collection)
    owned = []
    mesh = camera = None
    try:
        root = bpy.data.objects.new("TF • Alignment", None)
        owned.append(root)
        collection.objects.link(root)
        tag(root, "root", job)
        root.empty_display_type = 'PLAIN_AXES'
        root.empty_display_size = 0.3

        mesh = bpy.data.meshes.new("TF • Reconstructed points")
        cloud = bpy.data.objects.new("TF • Point Cloud", mesh)
        owned.append(cloud)
        collection.objects.link(cloud)
        tag(cloud, "cloud", job)
        cloud.parent = root
        cloud.hide_render = True
        cloud.lock_location = cloud.lock_rotation = cloud.lock_scale = (True, True, True)
        mesh.vertices.add(len(xyz))
        mesh.vertices.foreach_set("co", xyz.astype(np.float32, copy=False).ravel())
        mesh.update()
        attr = mesh.color_attributes.new(name="Color", domain='POINT', type='BYTE_COLOR')
        rgba = np.ones((len(rgb), 4), dtype=np.float32)
        rgba[:, :3] = rgb / 255.0
        attr.data.foreach_set("color_srgb", rgba.ravel())

        camera = bpy.data.cameras.new("TF • Solved Lens")
        camera.sensor_fit = 'HORIZONTAL'
        camera.sensor_width = 36.0
        camera.lens = stats["focal_px"] * camera.sensor_width / stats["width"]
        camera.display_size = 0.3
        camera.show_background_images = True
        bg = camera.background_images.new()
        bg.source, bg.clip, bg.alpha = 'MOVIE_CLIP', clip, 1.0
        bg.clip_user.use_render_undistorted = False
        cam = bpy.data.objects.new("TF • Tracked Camera", camera)
        owned.append(cam)
        collection.objects.link(cam)
        tag(cam, "camera", job)
        cam["trackforge_start"] = start
        cam.parent = root
        cam.rotation_mode = 'QUATERNION'
        # COLMAP sees +Z forward / +Y down. Blender cameras see -Z forward / +Y up.
        flip_x180 = Matrix.Rotation(math.pi, 4, 'X')
        previous = None
        for source_frame, pose in zip(frames, poses):
            world_from_cam = Matrix(pose.tolist()).to_4x4() @ flip_x180
            rotation = world_from_cam.to_quaternion()
            if previous is None:
                # First recovered camera at the origin, looking along Blender +Y.
                root.matrix_world = Matrix.Rotation(math.pi / 2, 4, 'X') @ world_from_cam.inverted()
            else:
                rotation.make_compatible(previous)
            cam.location, cam.rotation_quaternion = world_from_cam.translation, rotation
            frame = int(source_frame) + start
            cam.keyframe_insert(data_path="location", frame=frame, group="Camera motion")
            cam.keyframe_insert(data_path="rotation_quaternion", frame=frame, group="Camera motion")
            previous = rotation.copy()
        for curve in cam.animation_data.action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = 'LINEAR'
        if clip.tf3d.match_scene:
            match_scene(scene, clip, stats)
        scene.camera = cam
        if context.mode == 'OBJECT':
            set_active(context, cloud)
        context.view_layer.update()
    except Exception:
        for obj in reversed(owned):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
        if mesh and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        if camera and camera.users == 0:
            bpy.data.cameras.remove(camera)
        raise
    return f"Built a camera with {len(frames)} poses and {len(xyz):,} scene points."


def add_markers(clip):
    import numpy as np
    job, _ = get_result(clip)
    with np.load(job / "scene.npz", allow_pickle=False) as model:
        markers = model["markers"]
    tracks = next(obj for obj in clip.tracking.objects if obj.is_camera).tracks
    prefix = f"TF-{job.name[-8:]}-"
    count = 0
    for index in np.unique(markers[:, 0]):
        obs = markers[markers[:, 0] == index]
        obs = obs[np.argsort(obs[:, 1])]
        name = prefix + f"{int(index)+1:03d}"
        if tracks.get(name):
            continue
        track = tracks.new(name=name, frame=int(obs[0, 1]))
        previous = None
        for _, frame, x, y in obs:
            frame = int(frame)
            if previous is not None and previous + 1 < frame:
                track.markers.insert_frame(previous + 1).mute = True
            track.markers.insert_frame(frame, co=(x, y))
            previous = frame
        if obs[0, 1] > 1:
            track.markers.insert_frame(int(obs[0, 1])-1).mute = True
        track.markers.insert_frame(previous + 1).mute = True
        count += 1
    return f"Added {count} review tracks to the Movie Clip Editor."


def resolve_clip(context, clip=None):
    if clip is not None and clip.source == 'MOVIE':
        return clip
    space = getattr(context, "space_data", None)
    space_clip = getattr(space, "clip", None)
    if space_clip is not None and space_clip.source == 'MOVIE':
        return space_clip
    scene = context.scene
    cam = scene.camera
    if cam and cam.type == 'CAMERA':
        for bg in cam.data.background_images:
            if bg.source == 'MOVIE_CLIP' and bg.clip and bg.clip.source == 'MOVIE':
                return bg.clip
    for obj in scene.objects:
        if obj.type == 'CAMERA' and obj.get("trackforge_role") == "camera":
            for bg in obj.data.background_images:
                if bg.source == 'MOVIE_CLIP' and bg.clip and bg.clip.source == 'MOVIE':
                    return bg.clip
    active_clip = getattr(scene, "active_clip", None)
    if active_clip is not None and active_clip.source == 'MOVIE':
        return active_clip
    movies = [c for c in bpy.data.movieclips if c.source == 'MOVIE']
    if len(movies) == 1:
        return movies[0]
    raise ValueError("Open a movie file in the Movie Clip Editor or build the tracking scene first.")


def get_compositor_tree(scene, create=False):
    # Blender 4.x uses scene.node_tree; Blender 5.x uses scene.compositing_node_group.
    if hasattr(scene, "node_tree"):
        if create and not scene.use_nodes:
            scene.use_nodes = True
        return scene.node_tree if scene.use_nodes else None
    if hasattr(scene, "compositing_node_group"):
        tree = scene.compositing_node_group
        if tree is None and create:
            tree = bpy.data.node_groups.new(f"TrackForge • {scene.name}", 'CompositorNodeTree')
            scene.compositing_node_group = tree
        return tree
    return None


def _find_tf_node(tree, role):
    if tree is None:
        return None
    for node in tree.nodes:
        if node.get("trackforge_role") == role:
            return node
    return None


def get_render_footage_node(scene):
    return _find_tf_node(get_compositor_tree(scene, create=False), "render_clip")


def _alpha_over_sockets(node):
    bg = node.inputs.get("Background")
    fg = node.inputs.get("Foreground")
    fac = node.inputs.get("Factor")
    if bg is not None and fg is not None:
        return fac, bg, fg
    # Blender 4.x has two sockets both named "Image": [1] Background, [2] Foreground.
    return node.inputs[0], node.inputs[1], node.inputs[2]


def _get_or_create_output(tree):
    is_group = not hasattr(bpy.types.Scene, "node_tree")
    if is_group:
        output = next((n for n in tree.nodes if n.type == 'GROUP_OUTPUT'), None)
        if output is None:
            output = tree.nodes.new("NodeGroupOutput")
            output.location = (240, 0)
        has_color = any(
            item.item_type == 'SOCKET' and item.in_out == 'OUTPUT' and item.socket_type == 'NodeSocketColor'
            for item in tree.interface.items_tree
        )
        if not has_color:
            tree.interface.new_socket(name="Image", in_out='OUTPUT', socket_type='NodeSocketColor')
        out_input = next((s for s in output.inputs if s.type == 'RGBA'), None)
        if out_input is None:
            out_input = next((s for s in output.inputs if s.identifier != '__extend__'), None)
        return output, out_input
    output = next((n for n in tree.nodes if n.type == 'COMPOSITE'), None)
    if output is None:
        output = tree.nodes.new("CompositorNodeComposite")
        output.location = (240, 0)
    return output, output.inputs["Image"]


def _configure_scale_node(node):
    if "Type" in node.inputs:
        node.inputs["Type"].default_value = 'Render Size'
        if "Frame Type" in node.inputs:
            node.inputs["Frame Type"].default_value = 'Fit'
    else:
        node.space = 'RENDER_SIZE'
        if hasattr(node, "frame_method"):
            node.frame_method = 'FIT'


def add_footage_to_render(context, clip=None):
    clip = resolve_clip(context, clip)
    scene = context.scene
    if "trackforge_prev_film_transparent" not in scene:
        scene["trackforge_prev_film_transparent"] = bool(scene.render.film_transparent)
    scene.render.film_transparent = True
    scene.render.use_compositing = True

    tree = get_compositor_tree(scene, create=True)
    if tree is None:
        raise RuntimeError("Could not access or create the scene compositor node tree.")
    nodes = tree.nodes
    links = tree.links

    output, out_input = _get_or_create_output(tree)
    ox, oy = output.location

    clip_node = _find_tf_node(tree, "render_clip")
    if clip_node is None or clip_node.type != 'MOVIECLIP':
        clip_node = nodes.new("CompositorNodeMovieClip")
        clip_node["trackforge_role"] = "render_clip"
        clip_node.label = "TF • Source Footage"
        clip_node.location = (ox - 760, oy + 180)
    clip_node.clip = clip

    scale_node = _find_tf_node(tree, "render_scale")
    if scale_node is None or scale_node.type != 'SCALE':
        scale_node = nodes.new("CompositorNodeScale")
        scale_node["trackforge_role"] = "render_scale"
        scale_node.label = "TF • Fit Render Size"
        scale_node.location = (ox - 500, oy + 180)
    _configure_scale_node(scale_node)

    alpha_over = _find_tf_node(tree, "render_alpha_over")
    if alpha_over is None or alpha_over.type != 'ALPHAOVER':
        alpha_over = nodes.new("CompositorNodeAlphaOver")
        alpha_over["trackforge_role"] = "render_alpha_over"
        alpha_over.label = "TF • Composite Over Footage"
        alpha_over.location = (ox - 240, oy + 40)

    fac_sock, bg_sock, fg_sock = _alpha_over_sockets(alpha_over)
    if fac_sock is not None:
        fac_sock.default_value = 1.0
    if "Straight Alpha" in alpha_over.inputs:
        alpha_over.inputs["Straight Alpha"].default_value = False
    elif hasattr(alpha_over, "use_premultiply"):
        alpha_over.use_premultiply = False

    # Preserve any existing upstream chain wired into the output socket.
    upstream = None
    for link in list(out_input.links):
        if link.from_node != alpha_over:
            upstream = link.from_socket
            links.remove(link)

    if upstream is None and not fg_sock.is_linked:
        rlayers = next((n for n in nodes if n.type == 'R_LAYERS'), None)
        if rlayers is None:
            rlayers = nodes.new("CompositorNodeRLayers")
            rlayers.location = (ox - 520, oy - 120)
        upstream = rlayers.outputs["Image"]

    links.new(clip_node.outputs["Image"], scale_node.inputs["Image"])
    links.new(scale_node.outputs["Image"], bg_sock)
    if upstream is not None:
        links.new(upstream, fg_sock)
    links.new(alpha_over.outputs["Image"], out_input)

    message = f"Added {clip.name} to the render compositor with a transparent background."
    seq = scene.sequence_editor
    if seq and scene.render.use_sequencer:
        strips = getattr(seq, "strips", None)
        if strips is None:
            strips = getattr(seq, "sequences", ())
        if len(strips) > 0:
            message += " Note: Video Sequencer strips are active and may override the compositor."
    return message


def remove_footage_from_render(context):
    scene = context.scene
    tree = get_compositor_tree(scene, create=False)
    if tree is None:
        return "No TrackForge footage nodes found in the compositor."
    clip_node = _find_tf_node(tree, "render_clip")
    scale_node = _find_tf_node(tree, "render_scale")
    alpha_over = _find_tf_node(tree, "render_alpha_over")
    if not any((clip_node, scale_node, alpha_over)):
        return "No TrackForge footage nodes found in the compositor."

    links = tree.links
    if alpha_over is not None:
        _, _, fg_sock = _alpha_over_sockets(alpha_over)
        fg_source = fg_sock.links[0].from_socket if fg_sock.is_linked else None
        targets = [link.to_socket for link in alpha_over.outputs["Image"].links]
        if fg_source is not None:
            for target in targets:
                links.new(fg_source, target)

    for node in (clip_node, scale_node, alpha_over):
        if node is not None:
            tree.nodes.remove(node)

    if "trackforge_prev_film_transparent" in scene:
        scene.render.film_transparent = bool(scene["trackforge_prev_film_transparent"])
        del scene["trackforge_prev_film_transparent"]
    return "Removed TrackForge footage from the render compositor."


class TF3D_OT_add_footage(bpy.types.Operator):
    bl_idname = "tf3d.add_footage"
    bl_label = "Add Footage to Render"
    bl_description = "Composite the original movie clip behind your 3D render and enable transparent film"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            message = add_footage_to_render(context)
        except (AttributeError, KeyError, OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class TF3D_OT_remove_footage(bpy.types.Operator):
    bl_idname = "tf3d.remove_footage"
    bl_label = "Remove Footage from Render"
    bl_description = "Disconnect the TrackForge footage nodes from the compositor and restore the previous film transparency setting"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return get_render_footage_node(context.scene) is not None

    def execute(self, context):
        message = remove_footage_from_render(context)
        self.report({'INFO'}, message)
        return {'FINISHED'}


class TF3D_OT_build(bpy.types.Operator):
    bl_idname = "tf3d.build"
    bl_label = "Build Tracking Scene"
    bl_description = "Create the solved camera and sparse point cloud in a new collection"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            message = build_scene(context, context.space_data.clip)
        except (AttributeError, KeyError, OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class TF3D_OT_markers(bpy.types.Operator):
    bl_idname = "tf3d.markers"
    bl_label = "Add 2D Review Tracks"
    bl_description = "Add up to 100 measured feature tracks, ranked by length and reprojection error"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            message = add_markers(context.space_data.clip)
        except (AttributeError, KeyError, OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class TF3D_OT_align(bpy.types.Operator):
    bl_idname = "tf3d.align"
    bl_label = "Align Reconstruction"
    bl_options = {'REGISTER', 'UNDO'}
    mode: bpy.props.EnumProperty(items=[('ORIGIN', "Origin", ""), ('FLOOR', "Floor", ""), ('SCALE', "Scale", "")])

    @classmethod
    def poll(cls, context):
        cloud = context.active_object
        return bool(cloud and cloud.get("trackforge_role") == "cloud" and cloud.mode == 'EDIT'
                    and cloud.parent and cloud.parent.get("trackforge_role") == "root")

    def execute(self, context):
        cloud = context.active_object
        root = cloud.parent
        points = [cloud.matrix_world @ v.co for v in bmesh.from_edit_mesh(cloud.data).verts if v.select]
        required = {'ORIGIN': 1, 'FLOOR': 3, 'SCALE': 2}[self.mode]
        if len(points) != required:
            self.report({'ERROR'}, f"Select exactly {required} cloud vertices. Currently selected: {len(points)}.")
            return {'CANCELLED'}
        p = points[0]
        if self.mode == 'ORIGIN':
            transform = Matrix.Translation(-p)
        elif self.mode == 'FLOOR':
            normal = (points[1] - p).cross(points[2] - p)
            if normal.length < 1e-10:
                self.report({'ERROR'}, "Choose three points spread across the floor.")
                return {'CANCELLED'}
            camera = next((o for o in root.children if o.get("trackforge_role") == "camera"), None)
            upward = (camera.matrix_world.translation - p) if camera else Vector((0, 0, 1))
            if normal.dot(upward) < 0:
                normal.negate()
            rotate = normal.normalized().rotation_difference(Vector((0, 0, 1))).to_matrix().to_4x4()
            transform = Matrix.Translation((0, 0, -(rotate @ p).z)) @ rotate
        else:
            distance = (points[1] - p).length
            if distance < 1e-9:
                self.report({'ERROR'}, "Choose two distinct vertices.")
                return {'CANCELLED'}
            pivot = (p + points[1]) / 2
            scale = Matrix.Scale(context.scene.tf3d_distance / distance, 4)
            transform = Matrix.Translation(pivot) @ scale @ Matrix.Translation(-pivot)
        root.matrix_world = transform @ root.matrix_world
        return {'FINISHED'}
