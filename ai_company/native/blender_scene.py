"""Fixed Blender script; receives only a validated SceneSpec JSON and output dir.

Run with Blender's --background --disable-autoexec --python-exit-code 1. This is
not a sandbox: a trusted Blender binary still runs with the service user's OS
permissions. Never replace this file with model-generated Python.
"""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5)) + (1.0,)


def main():
    if "--" not in sys.argv:
        raise ValueError("Scene and output arguments required")
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) != 2:
        raise ValueError("Scene and output arguments required")
    spec_path, output = Path(args[0]), Path(args[1])
    with spec_path.open(encoding="utf-8") as handle:
        spec = json.load(handle)

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.world.use_nodes = True
    scene.world.node_tree.nodes.get("Background").inputs["Color"].default_value = rgb(spec["background"])
    scene.world.node_tree.nodes.get("Background").inputs["Strength"].default_value = 0.45

    for index, item in enumerate(spec["objects"]):
        position, size, kind = tuple(item["position"]), item["size"], item["kind"]
        if kind == "cube":
            bpy.ops.mesh.primitive_cube_add(size=size * 2, location=position)
        elif kind == "sphere":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=size, location=position)
        elif kind == "cylinder":
            bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=size, depth=size * 2, location=position)
        elif kind == "cone":
            bpy.ops.mesh.primitive_cone_add(vertices=32, radius1=size, depth=size * 2, location=position)
        elif kind == "torus":
            bpy.ops.mesh.primitive_torus_add(major_segments=32, minor_segments=12,
                                             major_radius=size, minor_radius=size * 0.25, location=position)
        else:
            raise ValueError("Unknown primitive")
        obj = bpy.context.object
        obj.name = f"Primitive_{index + 1}"
        material = bpy.data.materials.new(name=f"Material_{index + 1}")
        material.diffuse_color = rgb(item["color"])
        material.use_nodes = True
        material.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = rgb(item["color"])
        obj.data.materials.append(material)

    bpy.ops.object.light_add(type="AREA", location=(3, -4, 7))
    bpy.context.object.data.energy = 1000
    bpy.context.object.data.shape = "DISK"
    bpy.context.object.data.size = 5
    bpy.ops.object.camera_add(location=(9, -11, 9))
    camera = bpy.context.object
    camera.rotation_euler = (Vector((0, 0, 0)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 14
    scene.camera = camera
    scene.render.filepath = str(output / "render.png")
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "scene.blend"), compress=False)
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
