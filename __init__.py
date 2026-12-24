"""TrackForge 3D Tracker. GPL-3.0-or-later. See CREDITS.md for upstream source."""
import atexit
import json
from pathlib import Path
import textwrap

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

from . import jobs, scene_tools


class TF3D_Settings(bpy.types.PropertyGroup):
    first: IntProperty(name="First frame", min=1, default=1, description="First source frame to track, counting from 1")
    last: IntProperty(name="Last frame", min=0, default=0, description="Last source frame, or zero for the end of the movie")
    step: IntProperty(name="Frame step", min=1, default=1, description="Track every Nth frame and the last frame. Blender interpolates between solved poses")
    quality: EnumProperty(name="Detail", items=[
        ('FAST', "Fast", "Up to 1,024 pixels and 2,500 SIFT features per frame"),
        ('BALANCED', "Balanced", "Up to 1,600 pixels and 5,000 SIFT features per frame"),
        ('DETAIL', "High detail", "Up to 2,400 pixels and 8,192 SIFT features per frame")], default='BALANCED')
    solver: EnumProperty(name="Solver", items=[
        ('GLOBAL', "GLOMAP · Global", "Estimate camera poses jointly from verified image pairs"),
        ('INCREMENTAL', "COLMAP · Incremental", "Build the reconstruction a few views at a time")], default='GLOBAL')
    pairing: EnumProperty(name="Compare", items=[
        ('SEQUENTIAL', "Nearby frames", "Sequential matching for continuous video"),
        ('ALL', "All pairs", "Compare every pair. Useful for short difficult shots, slower on long clips")])
    focal: FloatProperty(name="35 mm equiv.", min=0, max=2000, default=0, description="Horizontal 35 mm equivalent focal length for this crop. Zero estimates the lens. A positive input locks it")
    threads: IntProperty(name="CPU threads", min=1, max=64, default=4)
    directory: StringProperty(name="Cache folder", subtype='DIR_PATH', description="Optional parent for solve folders. By default TrackForge uses Blender's extension user directory")
    keep: BoolProperty(name="Keep frames and solver database", default=False, description="Retain full-size sampled PNG files, the feature database and native sparse models after the run")
    match_scene: BoolProperty(name="Match scene to footage", default=True, description="Set scene resolution, pixel aspect, frame rate and timeline to the selected shot")
    more: BoolProperty(name="Advanced settings", default=False)
    guide: BoolProperty(name="Shot tips", default=False)
    last_dir: StringProperty(subtype='DIR_PATH')
    result_dir: StringProperty(subtype='DIR_PATH')
    stage: StringProperty()
    detail: StringProperty()
    summary: StringProperty()


class TF3D_OT_solve(bpy.types.Operator):
    bl_idname = "tf3d.solve"
    bl_label = "Track & Solve Camera"
    bl_description = "Decode the selected movie range, match features and recover a 3D camera on the CPU"

    def execute(self, context):
        try:
            jobs.start(context.space_data.clip)
        except (AttributeError, OSError, ValueError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class TF3D_OT_cancel(bpy.types.Operator):
    bl_idname = "tf3d.cancel"
    bl_label = "Cancel Solve"
    def execute(self, context):
        jobs.cancel()
        return {'FINISHED'}


class TF3D_OT_log(bpy.types.Operator):
    bl_idname = "tf3d.log"
    bl_label = "Open Solver Log"
    bl_description = "Open the latest tracking log in the system text viewer"
    def execute(self, context):
        path = Path(context.space_data.clip.tf3d.last_dir) / "solver.log"
        if not path.is_file():
            self.report({'ERROR'}, "The solver log has moved or been removed.")
            return {'CANCELLED'}
        return bpy.ops.wm.path_open(filepath=str(path))


class TF3D_OT_folder(bpy.types.Operator):
    bl_idname = "tf3d.folder"
    bl_label = "Open Result Folder"
    bl_description = "Show the last successful solve, including the list of missing frames, in your file manager"

    def execute(self, context):
        folder = Path(context.space_data.clip.tf3d.result_dir)
        if not (folder / "result.json").is_file():
            self.report({'ERROR'}, "The saved result folder has moved or been removed.")
            return {'CANCELLED'}
        return bpy.ops.wm.path_open(filepath=str(folder))


def note(layout, context, message):
    ui_scale = context.preferences.system.ui_scale or 1.0
    width = max(22, min(86, int(context.region.width / (7.3 * ui_scale)) - 5))
    col = layout.column(align=True)
    col.scale_y = 0.85
    for line in textwrap.wrap(message, width):
        col.label(text=line)


class TF3D_PT_tracker(bpy.types.Panel):
    bl_label = "TrackForge 3D Tracker"
    bl_space_type = 'CLIP_EDITOR'
    bl_region_type = 'UI'
    bl_category = "TrackForge"

    def draw(self, context):
        layout = self.layout
        clip = context.space_data.clip
        layout.template_ID(context.space_data, "clip", open="clip.open")
        if not clip:
            note(layout, context, "Open one continuous movie shot to recover the camera and scene points.")
            return
        if clip.source != 'MOVIE':
            note(layout, context, "Choose a movie file. This tracker reads video frames in presentation order.")
            return
        s = clip.tf3d
        box = layout.box()
        box.label(text="1   Choose frames", icon='FILE_MOVIE')
        box.label(text=f"{clip.size[0]} × {clip.size[1]}   ·   {clip.frame_duration} frames   ·   {clip.fps:.2f} fps")
        busy = bool(jobs.active)
        col = box.column()
        col.enabled = not busy
        row = col.row(align=True)
        row.prop(s, "first", text="From")
        row.prop(s, "last", text="To")
        col.prop(s, "step")
        end = s.last or clip.frame_duration
        count = (end-s.first+s.step-1)//s.step+1 if end >= s.first else 0
        note(box, context, f"{count:,} frames to analyze. To = 0 uses the end of the movie.")
        box = layout.box()
        box.label(text="2   Track camera motion", icon='CAMERA_DATA')
        col = box.column()
        col.enabled = not busy
        col.prop(s, "solver")
        col.prop(s, "quality")
        col.prop(s, "more", emboss=False, icon='TRIA_DOWN' if s.more else 'TRIA_RIGHT')
        if s.more:
            col.prop(s, "pairing")
            col.prop(s, "focal")
            note(col, context, "Use 0 to estimate the lens, or enter the horizontal 35 mm equivalent for this video crop.")
            col.prop(s, "threads")
            col.prop(s, "directory")
            col.prop(s, "keep")
        row = col.row()
        row.scale_y = 1.3
        row.operator("tf3d.solve", icon='PLAY')
        if jobs.active and jobs.active["clip"] == clip:
            box.operator("tf3d.cancel", icon='CANCEL')
        elif busy:
            note(box, context, "Another movie is being solved.")
        if s.stage:
            stage = s.stage
            if not busy and stage not in {"Cancelled", "Solve ready", "Solve failed"}:
                stage = "Previous run interrupted"
            box.label(text=stage, icon='INFO')
            if stage == s.stage:
                note(box, context, s.detail)
        if s.last_dir:
            box.operator("tf3d.log", icon='TEXT')
        box = layout.box()
        box.label(text="3   Inspect reconstruction", icon='VIEW_CAMERA')
        if s.result_dir and s.summary:
            stats = json.loads(s.summary)
            box.label(text=f"{stats['solved']} / {stats['sampled']} sampled frames solved")
            box.label(text=f"{stats['points']:,} points   ·   {stats['error']:.2f} px mean error")
            box.label(text=f"{stats['pairs']:,} verified image pairs")
            if stats["max_gap"]:
                note(box, context, f"Largest gap between camera keys: {stats['max_gap']} frame(s). Motion there is interpolated.")
            if stats["solved"] < stats["sampled"]:
                note(box, context, f"Partial solve. Measured poses span source frames {stats['first_solved']}–{stats['last_solved']}. See result.json for missing samples.")
            if s.stage != 'Solve ready':
                note(box, context, "These results belong to the last successful solve.")
            box.prop(s, "match_scene")
            box.operator("tf3d.build", icon='OUTLINER_OB_CAMERA')
            box.operator("tf3d.markers", icon='TRACKER')
            box.operator("tf3d.folder", icon='FILE_FOLDER')
        else:
            note(box, context, "After solving, check coverage and pixel error here, then build the camera and point cloud.")
        footage_node = scene_tools.get_render_footage_node(context.scene)
        row = box.row(align=True)
        row.operator("tf3d.add_footage", text="Update Render Footage" if footage_node else "Add Footage to Render", icon='FILE_MOVIE')
        if footage_node:
            row.operator("tf3d.remove_footage", text="", icon='X')
            if footage_node.clip:
                note(box, context, f"Render background: {footage_node.clip.name}")
        layout.prop(s, "guide", emboss=False, icon='TRIA_DOWN' if s.guide else 'TRIA_RIGHT')
        if s.guide:
            note(layout, context, "Use fixed-zoom footage with sideways camera movement and static details at several depths. Trim out cuts. For a difficult shot, try frame step 1 and the incremental solver.")
            note(layout, context, "With the scene built, use Numpad 0 in the 3D Viewport. The TrackForge sidebar there has floor, origin and scale controls.")


class TF3D_PT_alignment(bpy.types.Panel):
    bl_label = "TrackForge Alignment"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "TrackForge"

    def draw(self, context):
        layout = self.layout
        cloud = context.active_object
        if not cloud or cloud.get("trackforge_role") != "cloud":
            note(layout, context, "Select the TF • Point Cloud mesh created by Build Tracking Scene.")
            return
        if cloud.mode != 'EDIT':
            note(layout, context, "Press Tab for Edit Mode and 1 for vertex selection. Deselect all, then pick points on the reconstruction.")
            return
        layout.operator("tf3d.align", text="Set Origin · 1 point").mode = 'ORIGIN'
        layout.operator("tf3d.align", text="Set Floor · 3 points").mode = 'FLOOR'
        layout.prop(context.scene, "tf3d_distance")
        layout.operator("tf3d.align", text="Set Scale · 2 points").mode = 'SCALE'


class TF3D_PT_render(bpy.types.Panel):
    bl_label = "Render Footage"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "TrackForge"

    def draw(self, context):
        layout = self.layout
        footage_node = scene_tools.get_render_footage_node(context.scene)
        if footage_node and footage_node.clip:
            note(layout, context, f"Active in render: {footage_node.clip.name}")
        else:
            note(layout, context, "Add the original movie clip to the compositor so it appears behind your 3D scene when rendering.")
        row = layout.row(align=True)
        row.scale_y = 1.2
        row.operator("tf3d.add_footage", text="Update Render Footage" if footage_node else "Add Footage to Render", icon='FILE_MOVIE')
        if footage_node:
            layout.operator("tf3d.remove_footage", icon='X')


classes = (TF3D_Settings, TF3D_OT_solve, TF3D_OT_cancel, TF3D_OT_log, TF3D_OT_folder,
           scene_tools.TF3D_OT_build, scene_tools.TF3D_OT_markers, scene_tools.TF3D_OT_align,
           scene_tools.TF3D_OT_add_footage, scene_tools.TF3D_OT_remove_footage,
           TF3D_PT_tracker, TF3D_PT_alignment, TF3D_PT_render)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.MovieClip.tf3d = PointerProperty(type=TF3D_Settings)
    bpy.types.Scene.tf3d_distance = FloatProperty(name="Known distance", description="Physical distance between the two selected scene points, in scene units", subtype='DISTANCE', min=0.000001, default=1)
    bpy.app.handlers.load_pre.append(jobs.stop)
    atexit.register(jobs.on_exit)


def unregister():
    jobs.stop()
    atexit.unregister(jobs.on_exit)
    bpy.app.handlers.load_pre.remove(jobs.stop)
    del bpy.types.Scene.tf3d_distance
    del bpy.types.MovieClip.tf3d
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
