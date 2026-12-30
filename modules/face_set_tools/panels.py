"""Sculpt tab panel for Face Set Tools."""

import bpy
from bpy.app.translations import pgettext_iface as iface

from ...core import tabs
from . import picking, polygon_ops


class VIEW3D_PT_sts_face_set_tools(bpy.types.Panel):
    bl_label = "Face Sets"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = tabs.SCULPT

    def draw(self, context):
        layout = self.layout
        if context.mode != 'SCULPT':
            layout.label(text="Sculpt Mode only")
            return

        s = context.scene.sts_face_set_tools
        layout.use_property_split = True
        layout.use_property_decorate = False
        col = layout.column()
        col.prop(s, "mode", expand=True)
        col.prop(s, "invert")

        layout.use_property_split = False
        row = layout.row()
        row.scale_y = 1.6
        # UILayout.operator() takes no operator properties as keywords
        # (Blender 5.3): set them on the returned properties instead.
        # face_set = 0 makes every press wait for a click.
        op = row.operator("sculpt.sts_face_set_to_mask", text="Face Set to Mask",
                          icon='MOD_MASK')
        op.face_set = 0
        op.mode = s.mode
        op.invert = s.invert

        row = layout.row()
        row.scale_y = 1.3
        op = row.operator("sculpt.sts_face_set_smooth", text="Smooth Face Set", icon='MOD_SMOOTH')
        op.face_set = 0

        row = layout.row()
        row.scale_y = 1.3
        op = row.operator("sculpt.sts_face_set_clear", text="Clear Face Set", icon='X')
        op.face_set = 0

        box = layout.box()
        box.label(text="Flatten Face Sets", icon='MOD_BEVEL')
        on = picking.active()
        text = iface("Picked face sets: %d") % len(picking.picked(context.active_object)) if on else iface("Pick Face Sets")
        box.operator("sculpt.sts_face_set_pick", text=text, translate=False, icon='EYEDROPPER', depress=on)
        row = box.row(align=True)
        row.scale_y = 1.3
        for style, text in (('SHARP', "Sharp Edge"), ('CHAMFER', "Flat Bevel"), ('ROUND', "Round Bevel")):
            row.operator("sculpt.sts_face_set_hard_edge", text=text).style = style

        on = polygon_ops.active()
        col = layout.column(align=True)
        row = col.row(align=True)
        row.scale_y = 1.3
        row.operator("sculpt.sts_face_set_polygons", icon='MESH_GRID', depress=on,
                     text="Finish Polygons" if on else "Face Sets to Polygons")
        col.prop(s, "divisions")

        col = layout.column(align=True)
        col.operator("sculpt.face_sets_create", text="Face Set from Mask").mode = 'MASKED'
        col.operator("sculpt.mesh_filter", text="Smooth").type = 'SMOOTH'
        col.operator("sculpt.mesh_filter", text="Inflate").type = 'INFLATE'
        col.label(text="Smooth / Inflate: drag in the viewport")


classes = (
    VIEW3D_PT_sts_face_set_tools,
)
