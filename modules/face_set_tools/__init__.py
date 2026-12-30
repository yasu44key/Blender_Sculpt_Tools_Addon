"""Face Set Tools — mask the face set you click in Sculpt Mode.

Replaces: CFS2.py, FaceToMaskTest43.py, FaceSetDeformer_fixed.py
(the deformer is dropped: Blender's built-in Mesh Filter does that job)
"""

import bpy

from . import ops, panels, picking, polygon_ops

META = {
    "label": "Face Set Tools",
    "description": "Mask, smooth or flatten face sets, or turn them into light polygons",
    "tabs": ("Sculpt",),
}

# Only strings Blender's own dictionary does not translate; its dictionary wins.
JA = {
    "Face Set Tools": "面セットツール",
    "Face Set to Mask": "面セットをマスクに",
    "Face Set from Mask": "マスクから面セット",
    "Sculpt Mode only": "スカルプトモードのみ",
    "Click a face set": "面セットをクリック",
    "Esc / right-click: cancel": "Esc・右クリック: キャンセル",
    "Smooth / Inflate: drag in the viewport": "スムーズ / インフレート: ビューポートでドラッグ",
    "Smooth Face Set": "面セットをスムーズ",
    "Keep Outline": "輪郭を保つ",
    "Clear Face Set": "面セットをクリア",
    "No face set painted here": "ここには面セットが塗られていません",
    "Click face sets to clear them": "消したい面セットを順にクリック",
    "Esc / Enter / right-click: finish": "Esc・Enter・右クリック: 終了",
    "Pick Face Sets": "塗った面を選ぶ",
    "Picked face sets: %d": "選んだ面: %d",
    "Click face sets to pick them, again to leave them out": "使う面をクリック（もう一度で外す）",
    "Enter or an edge button: flatten them": "Enter か「エッジ・面取り・丸め」ボタン: 実行",
    "Flattened face sets: %d": "平らにした面セット: %d",
    "Last Painted": "最後に塗った面の数",
    "Flatten Face Sets": "面セットを平らに",
    "Sharp Edge": "エッジ",
    "Flat Bevel": "面取り",
    "Round Bevel": "丸め",
    "Bevel Size": "面取りの幅",
    "At this height the areas run into each other without an edge": "この高さでは面どうしがなめらかにつながり、エッジができません。高さを変えてください",
    "Largest possible: %s": "ここで作れる最大: %s",
    "Bulge Height": "ふくらみの高さ",
    "Smooth Outline": "外周をなめらかに",
    "Blend Around": "周囲のなじみ",
    "The painted area is empty": "塗った範囲の面積がありません",
    "A painted area wraps around too far to be flattened": "塗った範囲が回り込みすぎていて、平らにできません",
    "The painted areas wrap around too far: paint fewer at a time": "塗った範囲が回り込みすぎています。一度に使う面を減らしてください",
    "The finished areas do not meet near the painted borders": "仕上げた面どうしが、塗った境目の近くで交わりません",
    "Ridges and valleys meet here: only Sharp Edge can be used": "山と谷が混ざっているため、ここでは「エッジ」だけ使えます",
    "Paint the areas to flatten with face sets first": "先に、平らにする所を面セットで塗ってください",
    "The two areas are nearly parallel: no edge to form between them": "隣り合う2面がほぼ平行で、エッジを作れません",
    "Does not work on a mesh with shape keys": "シェイプキーのあるメッシュには使えません",
    "Apply the Multiresolution modifier first": "先にマルチレゾモディファイアーを適用してください",
    "Turn off Dyntopo first": "先に Dyntopo をオフにしてください",
    "Face Sets to Polygons": "面セットをポリゴンに",
    "Finish Polygons": "ポリゴン化を終了",
    "Quad Divisions": "分割数",
    "Ctrl+wheel: divisions": "Ctrl+ホイール: 分割数",
    "Join Distance": "つなぐ距離",
    "Polygons: %d": "ポリゴン: %d",
    "Click face sets to make polygons, again to take them away": "面セットを順にクリック（もう一度で取り消し）",
    "Ctrl+Z: take back the last click": "Ctrl+Z: 直前のクリックを戻す",
    "Enter / Esc / right-click: finish": "Enter・Esc・右クリック: 終了",
    "A closed or empty area cannot be turned into polygons": "縁のない塗り（全体を1色など）はポリゴンにできません",
    "A ring-shaped area cannot be one patch: split it into two or more face sets": "輪の形の塗りは1枚にできません。2つ以上の面セットに塗り分けてください",
    "The quads are larger than the painted area: use more divisions": "塗った範囲より四角形が大きすぎます。分割数を増やしてください",
    "Too many quads: use fewer divisions": "四角形が多すぎます。分割数を減らしてください",
}

classes = ops.classes + polygon_ops.classes + panels.classes


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.sts_face_set_tools = bpy.props.PointerProperty(type=ops.FaceSetToolsSettings)


def unregister():
    picking.stop()
    polygon_ops.hide()
    del bpy.types.Scene.sts_face_set_tools
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
