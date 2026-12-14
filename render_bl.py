"""Se ejecuta DENTRO de Blender:  blender -b -P render_bl.py -- params.json   (o:  python render_bl.py params.json  con el módulo bpy).

Escena del relieve Tanaka en 3D: malla con las alturas ya preparadas en Python (height.npy, en metros de escena), la textura del mapa 2D
(color.png, transparente fuera de la provincia), un suelo que solo recibe la sombra, luz de sol o HDRI y cámara ortográfica inclinada
(como plot_gg + render_highquality de rayshader en el código de Milos: phi = 60, theta = 0, fov = 0)."""
import sys, json, math, numpy as np, bpy
from mathutils import Vector
P = json.load(open(sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else sys.argv[1]))
z = np.load(P["carpeta"] + "/height.npy").astype(np.float32); h, w = z.shape; csx, csy = P["csx"], P["csy"]
Wm, Hm = (w - 1) * csx, (h - 1) * csy
bpy.ops.wm.read_factory_settings(use_empty=True)
xs = np.arange(w, dtype=np.float32) * csx; ys = (h - 1 - np.arange(h, dtype=np.float32)) * csy
X, Y = np.meshgrid(xs, ys)
verts = np.stack([X, Y, z], -1).reshape(-1, 3).astype(np.float32)
idx = np.arange(h * w).reshape(h, w)
quads = np.stack([idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]], -1).reshape(-1, 4).astype(np.int32)
me = bpy.data.meshes.new("t"); me.vertices.add(len(verts)); me.vertices.foreach_set("co", verts.ravel())
me.loops.add(len(quads) * 4); me.loops.foreach_set("vertex_index", quads.ravel())
me.polygons.add(len(quads)); me.polygons.foreach_set("loop_start", np.arange(0, len(quads) * 4, 4, dtype=np.int32))
me.polygons.foreach_set("loop_total", np.full(len(quads), 4, np.int32)); me.update(calc_edges=True)
# escalones: caras planas (las paredes quedan nítidas); relieve continuo: suavizado
me.polygons.foreach_set("use_smooth", np.full(len(quads), bool(P.get("suave", False))))
ob = bpy.data.objects.new("terreno", me); bpy.context.scene.collection.objects.link(ob)
# material: el mapa 2D como color, con su alfa (fuera de la provincia es transparente)
mat = bpy.data.materials.new("m"); mat.use_nodes = True; nt = mat.node_tree; nt.nodes.clear()
tc = nt.nodes.new("ShaderNodeTexCoord"); im = nt.nodes.new("ShaderNodeTexImage")
im.image = bpy.data.images.load(P["carpeta"] + "/color.png"); im.interpolation = "Linear"; im.extension = "EXTEND"
pb = nt.nodes.new("ShaderNodeBsdfPrincipled"); pb.inputs["Roughness"].default_value = P.get("rugosidad", 0.9)
for nombre in ("Specular IOR Level", "Specular"):
    if nombre in pb.inputs: pb.inputs[nombre].default_value = P.get("especular", 0.05); break
tp = nt.nodes.new("ShaderNodeBsdfTransparent"); mx = nt.nodes.new("ShaderNodeMixShader"); o = nt.nodes.new("ShaderNodeOutputMaterial")
nt.links.new(tc.outputs["Generated"], im.inputs["Vector"]); nt.links.new(im.outputs["Color"], pb.inputs["Base Color"])
nt.links.new(im.outputs["Alpha"], mx.inputs["Fac"]); nt.links.new(tp.outputs[0], mx.inputs[1]); nt.links.new(pb.outputs[0], mx.inputs[2])
nt.links.new(mx.outputs[0], o.inputs["Surface"]); ob.data.materials.append(mat)
# suelo que solo recibe la sombra (shadow = TRUE de plot_gg)
if P.get("suelo", True):
    bpy.ops.mesh.primitive_plane_add(size=1, location=(Wm / 2, Hm / 2, P.get("suelo_z", -1.0))); pl = bpy.context.object; pl.scale = (Wm * 4, Hm * 4, 1)
    pl.is_shadow_catcher = True
# luz: sol (azimut y elevación) o solo HDRI (render_highquality(light = FALSE, environment_light = ...) de rayshader)
if not P.get("hdri"):
    sun = bpy.data.lights.new("sol", "SUN"); sun.energy = P.get("sol", 3.0); sun.angle = math.radians(P.get("sol_ang", 4))
    so = bpy.data.objects.new("sol", sun); bpy.context.scene.collection.objects.link(so)
    a, e = math.radians(P.get("azimut", 315)), math.radians(P.get("elevacion_sol", 35))
    so.rotation_euler = (-Vector((math.cos(e) * math.sin(a), math.cos(e) * math.cos(a), math.sin(e)))).to_track_quat("-Z", "Y").to_euler()
# cámara ortográfica: mira al norte desde el sur, inclinada `phi` grados sobre el horizonte (90 = cenital)
C = P["camara"]; phi = math.radians(C["phi"])
cam = bpy.data.cameras.new("c"); cam.type = "ORTHO"; cam.ortho_scale = C["ortho"]; cam.clip_start = 1; cam.clip_end = 1e7
co = bpy.data.objects.new("c", cam); bpy.context.scene.collection.objects.link(co)
co.rotation_euler = (math.pi / 2 - phi, 0, 0)
v = Vector((0, math.cos(phi), -math.sin(phi))); u = Vector((0, math.sin(phi), math.cos(phi)))
co.location = Vector((C["cx"], 0, 0)) + u * C["cy"] - v * C["distancia"]
sc = bpy.context.scene; sc.camera = co
sc.render.engine = "CYCLES"; sc.cycles.samples = P["muestras"]; sc.cycles.use_denoising = True
try: sc.cycles.denoiser = "OPENIMAGEDENOISE"
except Exception: pass
sc.cycles.device = "CPU"; dispositivo = "CPU (no se pidió GPU)"
if P.get("gpu"):                                            # Colab con GPU: primero OptiX, si no CUDA
    dispositivo = "CPU (Blender no encontró una GPU OptiX ni CUDA)"
    try:
        pr = bpy.context.preferences.addons["cycles"].preferences
        for tipo in ("OPTIX", "CUDA"):
            try:
                pr.compute_device_type = tipo
                try: pr.refresh_devices()
                except Exception: pr.get_devices()
                gp = [d for d in pr.devices if d.type == tipo]
                if gp:
                    for d in pr.devices: d.use = d.type == tipo
                    sc.cycles.device = "GPU"; dispositivo = f"GPU {tipo} ({', '.join(sorted(set(d.name for d in gp)))})"; break
            except Exception as ex: print("no se pudo usar", tipo, ":", ex)
    except Exception as ex: print("sin GPU:", ex)
print("DISPOSITIVO:", dispositivo, flush=True)                # lo lee mapa_relieve.informar_dispositivo()
sc.render.film_transparent = True
sc.render.resolution_x = C["rx"]; sc.render.resolution_y = C["ry"]; sc.render.resolution_percentage = 100
sc.view_settings.view_transform = "Standard"; sc.view_settings.look = "None"
wd = bpy.data.worlds.new("w"); wd.use_nodes = True; bg = wd.node_tree.nodes["Background"]
bg.inputs["Color"].default_value = (1, 1, 1, 1); bg.inputs["Strength"].default_value = P.get("ambiente", 0.6); sc.world = wd
if P.get("hdri"):                                            # luz de entorno con el HDRI (el fondo sigue transparente: film_transparent)
    env = wd.node_tree.nodes.new("ShaderNodeTexEnvironment"); env.image = bpy.data.images.load(P["hdri"])
    mp = wd.node_tree.nodes.new("ShaderNodeMapping"); tco = wd.node_tree.nodes.new("ShaderNodeTexCoord")
    mp.inputs["Rotation"].default_value[2] = math.radians(P.get("hdri_giro", 90))
    wd.node_tree.links.new(tco.outputs["Generated"], mp.inputs["Vector"]); wd.node_tree.links.new(mp.outputs["Vector"], env.inputs["Vector"])
    wd.node_tree.links.new(env.outputs["Color"], bg.inputs["Color"]); bg.inputs["Strength"].default_value = P.get("hdri_fuerza", 1.5)
    print("LUZ: HDRI", P["hdri"].split("/")[-1], "fuerza", P.get("hdri_fuerza", 1.5), flush=True)
sc.render.image_settings.file_format = "PNG"; sc.render.image_settings.color_mode = "RGBA"; sc.render.filepath = P["salida"]
bpy.ops.render.render(write_still=True)
print("RENDER OK", sc.render.resolution_x, sc.render.resolution_y)
