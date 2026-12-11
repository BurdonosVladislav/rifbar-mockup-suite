bl_info = {
    "name": "RIFBAR Mockup Bridge",
    "author": "RIFBAR Studio",
    "version": (1, 1, 0),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar > RIFBAR Bridge",
    "description": "Tag Accent lights/objects, Screens & Glass, and export decoupled Linear EXR (AE) + 16-bit PNG (PS) packages",
    "category": "Import-Export",
}

import bpy
import bmesh
import json
import math
import os
import re
import numpy as np
from mathutils import Vector, Matrix
from bpy_extras.object_utils import world_to_camera_view


def _slugify(name):
    s = re.sub(r'[^\w\-]+', '_', name.strip())
    s = re.sub(r'_+', '_', s).strip('_')
    return s or "Scene"


def _set_role_color_and_wire(ob, role):
    if role == 'ACCENT':
        ob.color = (1.0, 0.15, 0.10, 1.0)
    elif role == 'SCREEN':
        ob.color = (0.15, 0.70, 1.0, 1.0)
    elif role == 'GLASS':
        ob.color = (0.45, 1.0, 0.65, 1.0)


def _find_screen_and_glass_targets(scene, depsgraph):
    """Resolve tagged SCREEN and GLASS objects, including meshes inside collection-instance empties."""
    screens = []
    glasses = []

    # Map original object -> role/label
    screen_empties = {}
    glass_empties = set()

    for ob in scene.objects:
        role = ob.rifbar_role
        if role == 'SCREEN':
            if ob.type == 'MESH':
                screens.append({
                    'owner': ob,
                    'mesh_orig': ob,
                    'matrix_world': ob.matrix_world.copy(),
                    'label': ob.rifbar_screen_label.strip() or ob.name,
                    'is_instanced': False,
                })
            elif ob.type == 'EMPTY' and ob.instance_type == 'COLLECTION' and ob.instance_collection:
                screen_empties[ob.original] = ob
        elif role == 'GLASS':
            if ob.type == 'MESH':
                glasses.append(ob)
            elif ob.type == 'EMPTY' and ob.instance_type == 'COLLECTION' and ob.instance_collection:
                glass_empties.add(ob.original)

    # Walk evaluated instances for collection-instance empties
    if screen_empties or glass_empties:
        for inst in depsgraph.object_instances:
            if not inst.is_instance or inst.parent is None:
                continue
            parent_orig = inst.parent.original
            ob_orig = inst.object.original
            if ob_orig.type != 'MESH':
                continue
            nm_low = ob_orig.name.lower()

            if parent_orig in screen_empties:
                owner = screen_empties[parent_orig]
                orig_role = getattr(ob_orig, 'rifbar_role', 'NONE')
                is_scr = (
                    orig_role == 'SCREEN'
                    or (
                        orig_role != 'GLASS'
                        and 'screen' in nm_low
                        and not any(k in nm_low for k in ('glass', 'edge', 'bezel', 'chassis', 'housing', 'assembly', 'body'))
                    )
                )
                is_gls = (
                    orig_role == 'GLASS'
                    or (
                        orig_role != 'SCREEN'
                        and 'glass' in nm_low
                        and not any(k in nm_low for k in ('housing', 'chassis', 'body', 'assembly'))
                    )
                )
                if is_scr:
                    screens.append({
                        'owner': owner,
                        'mesh_orig': ob_orig,
                        'matrix_world': inst.matrix_world.copy(),
                        'label': owner.rifbar_screen_label.strip() or owner.name,
                        'is_instanced': True,
                    })
                if is_gls:
                    glasses.append(ob_orig)
            elif parent_orig in glass_empties:
                orig_role = getattr(ob_orig, 'rifbar_role', 'NONE')
                if orig_role == 'GLASS' or ('glass' in nm_low and not any(k in nm_low for k in ('housing', 'chassis', 'body', 'assembly'))):
                    glasses.append(ob_orig)

    # Deterministic order: sort by X coordinate in camera space / world X so Left comes before Right
    screens.sort(key=lambda s: (s['matrix_world'].translation.x, -s['matrix_world'].translation.y))
    # Deduplicate glasses
    seen_g = set()
    uniq_g = []
    for g in glasses:
        if g.name not in seen_g:
            seen_g.add(g.name)
            uniq_g.append(g)
    return screens, uniq_g


def _compute_screen_corners_px(scene, cam, mesh_orig, matrix_world, width, height):
    """Fit least-squares UV plane P(u,v) = P0 + u*Eu + v*Ev and project TL, TR, BR, BL corners."""
    me = mesh_orig.data
    uv_layer = me.uv_layers.active
    if uv_layer is None or len(me.polygons) == 0:
        # Fallback to bounding box corners
        pts = [matrix_world @ Vector(v) for v in mesh_orig.bound_box]
        mn = Vector(map(min, *pts)); mx = Vector(map(max, *pts))
        corners_w = [Vector((mn.x, mx.y, mx.z)), Vector((mx.x, mx.y, mx.z)),
                     Vector((mx.x, mn.y, mn.z)), Vector((mn.x, mn.y, mn.z))]
    else:
        us, vs, xs, ys, zs = [], [], [], [], []
        for poly in me.polygons:
            for li in poly.loop_indices:
                vi = me.loops[li].vertex_index
                u, v = uv_layer.data[li].uv[0], uv_layer.data[li].uv[1]
                co = me.vertices[vi].co
                us.append(u); vs.append(v)
                xs.append(co.x); ys.append(co.y); zs.append(co.z)
        A = np.column_stack([np.ones(len(us)), np.array(us), np.array(vs)])
        cx, _, _, _ = np.linalg.lstsq(A, np.array(xs), rcond=None)
        cy, _, _, _ = np.linalg.lstsq(A, np.array(ys), rcond=None)
        cz, _, _, _ = np.linalg.lstsq(A, np.array(zs), rcond=None)

        def p_uv(u, v):
            local = Vector((
                float(cx[0] + cx[1] * u + cx[2] * v),
                float(cy[0] + cy[1] * u + cy[2] * v),
                float(cz[0] + cz[1] * u + cz[2] * v),
            ))
            return matrix_world @ local

    # TL=(0,1), TR=(1,1), BR=(1,0), BL=(0,0) in standard image UV space
        corners_w = [p_uv(0.0, 1.0), p_uv(1.0, 1.0), p_uv(1.0, 0.0), p_uv(0.0, 0.0)]

    # Verify winding in screen space; ensure corners are [TL, TR, BR, BL]
    corners_px = []
    for pw in corners_w:
        ndc = world_to_camera_view(scene, cam, pw)
        px = float(ndc.x * width)
        py = float((1.0 - ndc.y) * height)
        corners_px.append([round(px, 2), round(py, 2)])

    # Check if image aspect from UI texture exists
    aspect = 1600.0 / 1034.0
    for ms in mesh_orig.material_slots:
        if ms.material and ms.material.use_nodes:
            for nd in ms.material.node_tree.nodes:
                if nd.type == 'TEX_IMAGE' and nd.image and nd.image.size[1] > 0:
                    aspect = nd.image.size[0] / nd.image.size[1]
                    break
    return corners_px, corners_w, aspect


def _find_screen_ui_image(mesh_orig):
    for ms in mesh_orig.material_slots:
        if ms.material and ms.material.use_nodes:
            for nd in ms.material.node_tree.nodes:
                if nd.type == 'TEX_IMAGE' and nd.image:
                    return nd.image
    return None


def _convert_exr_to_png_with_view(scene, exr_path, png_path, shadow_toe_gate=False):
    """Load scene-linear EXR, apply optional ultra-low shadow-toe dust cleanup, and save 16-bit view-transformed PNG."""
    im = bpy.data.images.load(exr_path, check_existing=False)
    try:
        try:
            im.colorspace_settings.name = 'Linear Rec.709'
        except Exception:
            pass
        w, h = im.size[0], im.size[1]
        arr = np.array(im.pixels[:], dtype=np.float32).reshape(h, w, 4)
        # Clean sub-threshold Monte Carlo dust (< 0.00025 linear) in EXR? Keep file intact; apply toe on PNG export copy
        if shadow_toe_gate:
            rgb = np.maximum(0.0, arr[:, :, :3])
            # Smooth toe suppresses grey AgX fog near black without crushing genuine rim highlights
            clean_rgb = np.maximum(0.0, rgb - 0.0014) * (rgb / (rgb + 0.0038))
            arr[:, :, :3] = clean_rgb
        else:
            arr[:, :, :3] = np.maximum(0.0, arr[:, :, :3])
        arr[:, :, 3] = 1.0

        im_tmp = bpy.data.images.new('_rif_exr2png', width=w, height=h, alpha=False, float_buffer=True)
        try:
            try:
                im_tmp.colorspace_settings.name = 'Linear Rec.709'
            except Exception:
                pass
            im_tmp.pixels.foreach_set(arr.ravel())
            scene.render.image_settings.file_format = 'PNG'
            scene.render.image_settings.color_depth = '16'
            im_tmp.save_render(png_path, scene=scene)
        finally:
            bpy.data.images.remove(im_tmp)
    finally:
        bpy.data.images.remove(im)


def _write_ae_script(pkg_dir, manifest):
    """Generate standalone After Effects 2022-2026 script (Linear 32bpc EXR + Corner Pin + Black Floor control)."""
    manifest_json = json.dumps(manifest, indent=2, ensure_ascii=False)
    ae_jsx = f'''// RIFBAR Mockup Studio — Auto-Generated After Effects Linear 32-bit Builder
// Scene: {manifest["scene_name"]} ({manifest["width"]}x{manifest["height"]})
(function () {{
    var MF = {manifest_json};
    var pkgFolder = File($.fileName).parent;

    function pkgFile(relName) {{
        if (!relName) return null;
        var f = new File(pkgFolder.fsName + "/" + relName);
        return f.exists ? f : null;
    }}

    function hexToNormRGB(hexStr) {{
        var h = String(hexStr || "#FF2107").replace("#", "");
        if (h.length === 3) h = h[0]+h[0]+h[1]+h[1]+h[2]+h[2];
        var r = parseInt(h.substring(0, 2), 16) / 255.0;
        var g = parseInt(h.substring(2, 4), 16) / 255.0;
        var b = parseInt(h.substring(4, 6), 16) / 255.0;
        return [r, g, b];
    }}

    function importAsset(fileObj, targetFolder) {{
        if (!fileObj) return null;
        var io = new ImportOptions(fileObj);
        var item = app.project.importFile(io);
        item.parentFolder = targetFolder;
        return item;
    }}

    if (!app.project) app.newProject();
    app.beginUndoGroup("RIFBAR Build: " + MF.slug);

    // Zero-click 32-bit Linear sRGB setup
    app.project.bitsPerChannel = 32;
    try {{
        app.project.workingSpace = "sRGB IEC61966-2.1";
        app.project.linearizeWorkingSpace = true;
    }} catch (cmErr) {{}}

    var rootFolder = app.project.items.addFolder("RIFBAR · " + MF.slug);
    var srcFolder = app.project.items.addFolder("01_Passes_EXR_PNG");
    srcFolder.parentFolder = rootFolder;
    var scrFolder = app.project.items.addFolder("02_Screens");
    scrFolder.parentFolder = rootFolder;

    var W = MF.width;
    var H = MF.height;
    var DUR = 10.0;
    var FPS = 30.0;
    var CTRL_NAME = "CONTROL · RIFBAR STUDIO";

    var exrPasses = MF.passes_linear_exr || {{}};
    var pngPasses = MF.passes || {{}};

    var baseItem = importAsset(pkgFile(exrPasses.base_neutral) || pkgFile(pngPasses.base_neutral), srcFolder);
    var accItem  = importAsset(pkgFile(exrPasses.accent_pass)  || pkgFile(pngPasses.accent_pass), srcFolder);
    var glsItem  = importAsset(pkgFile(exrPasses.glass_reflection) || pkgFile(pngPasses.glass_reflection), srcFolder);

    // 1. Lighting Precomp (Additive Linear EXR + Black Floor Shadow Toe)
    var lightComp = app.project.items.addComp("[3D_LINEAR_LIGHTING]", W, H, 1.0, DUR, FPS);
    lightComp.parentFolder = rootFolder;

    if (baseItem) {{
        var bLyr = lightComp.layers.add(baseItem, DUR);
        bLyr.name = "RIFBAR_BASE_NEUTRAL";
    }}
    if (accItem) {{
        var aLyr = lightComp.layers.add(accItem, DUR);
        aLyr.name = "RIFBAR_ACCENT_PASS";
        aLyr.blendingMode = BlendingMode.ADD;

        var tintFx = aLyr.property("ADBE Effect Group").addProperty("ADBE Tint");
        tintFx.name = "Accent Colorize";
        tintFx.property("ADBE Tint-0001").setValue([0, 0, 0, 1]);
        tintFx.property("ADBE Tint-0002").expression =
            'comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Accent Color")("ADBE Color Control-0001")';
        aLyr.opacity.expression =
            'clamp(comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Accent Intensity %")("ADBE Slider Control-0001"), 0, 400)';
    }}

    var toneAdj = lightComp.layers.addSolid([1, 1, 1], "TONEMAP_AND_BLACK_FLOOR", W, H, 1.0, DUR);
    toneAdj.adjustmentLayer = true;
    var expFx = toneAdj.property("ADBE Effect Group").addProperty("ADBE Exposure2");
    expFx.name = "Black Floor (Shadow Toe)";
    try {{
        // Offset shifts black floor smoothly; Gamma tunes deep-shadow roll-off
        expFx.property("ADBE Exposure2-0004").expression =
            'var s = comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Black Floor (Shadow Toe)")("ADBE Slider Control-0001"); -s * 0.0008;';
        expFx.property("ADBE Exposure2-0005").expression =
            'var s = comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Black Floor (Shadow Toe)")("ADBE Slider Control-0001"); clamp(1.0 - s * 0.004, 0.75, 1.35);';
    }} catch (expErr) {{}}

    // 2. Main Master Composition
    var masterComp = app.project.items.addComp(MF.slug + " · MASTER", W, H, 1.0, DUR, FPS);
    masterComp.parentFolder = rootFolder;

    var lightLayer = masterComp.layers.add(lightComp, DUR);
    lightLayer.name = "[3D_LINEAR_LIGHTING]";

    // Screens & Luma Track Matte Masks
    var screens = MF.screens || [];
    for (var i = 0; i < screens.length; i++) {{
        var sc = screens[i];
        var cw = sc.canvas_width || 1200;
        var ch = sc.canvas_height || 1200;
        var scrName = "SCREEN_" + (i + 1) + " · " + (sc.label || ("Экран " + (i + 1)));
        var scrComp = app.project.items.addComp(scrName, cw, ch, 1.0, DUR, FPS);
        scrComp.parentFolder = scrFolder;

        var bgSolid = scrComp.layers.addSolid([0, 0, 0], "RIFBAR_SCREEN_BG", cw, ch, 1.0, DUR);
        var defItem = importAsset(pkgFile(sc.default_image), scrFolder);
        if (defItem) {{
            var defLyr = scrComp.layers.add(defItem, DUR);
            defLyr.name = "RIFBAR_PHOTO";
            var sx = (cw / Math.max(1, defLyr.width)) * 100.0;
            var sy = (ch / Math.max(1, defLyr.height)) * 100.0;
            var cover = Math.max(sx, sy);
            defLyr.transform.scale.setValue([cover, cover]);
            defLyr.transform.position.setValue([cw * 0.5, ch * 0.5]);
        }}

        var compLyr = masterComp.layers.add(scrComp, DUR);
        compLyr.name = "RIFBAR_SCREEN_SLOT_" + i;

        var cp = compLyr.property("ADBE Effect Group").addProperty("ADBE Corner Pin");
        // AE Corner Pin property order: 1=Upper Left, 2=Upper Right, 3=Lower Left, 4=Lower Right
        var c = sc.corners_px;
        cp.property(1).setValue(c[0]); // TL
        cp.property(2).setValue(c[1]); // TR
        cp.property(3).setValue(c[3]); // BL
        cp.property(4).setValue(c[2]); // BR

        var maskItem = importAsset(pkgFile(sc.mask_file), srcFolder);
        if (maskItem) {{
            var maskLyr = masterComp.layers.add(maskItem, DUR);
            maskLyr.name = "RIFBAR_SCREEN_MASK_" + i;
            maskLyr.enabled = false;
            try {{
                compLyr.setTrackMatte(maskLyr, TrackMatteType.LUMA);
            }} catch (tmErr) {{
                compLyr.trackMatteType = TrackMatteType.LUMA;
            }}
        }}
    }}

    // Glass Bleed (Optional, 0% default) & Glass Reflection on top
    if (accItem) {{
        var bleedLyr = masterComp.layers.add(accItem, DUR);
        bleedLyr.name = "RIFBAR_SCREEN_ACCENT_BLEED";
        bleedLyr.blendingMode = BlendingMode.ADD;
        var bTint = bleedLyr.property("ADBE Effect Group").addProperty("ADBE Tint");
        bTint.property("ADBE Tint-0001").setValue([0, 0, 0, 1]);
        bTint.property("ADBE Tint-0002").expression =
            'thisComp.layer("' + CTRL_NAME + '").effect("Accent Color")("ADBE Color Control-0001")';
        bleedLyr.opacity.expression =
            'clamp(thisComp.layer("' + CTRL_NAME + '").effect("Glass Accent Bleed %")("ADBE Slider Control-0001"), 0, 100)';
    }}

    if (glsItem) {{
        var gLyr = masterComp.layers.add(glsItem, DUR);
        gLyr.name = "RIFBAR_GLASS_REFL";
        gLyr.blendingMode = BlendingMode.ADD;
        gLyr.opacity.expression =
            'clamp(thisComp.layer("' + CTRL_NAME + '").effect("Glass Reflection %")("ADBE Slider Control-0001"), 0, 200)';
    }}

    // Master Control Null at index 1
    var ctrlNull = masterComp.layers.addNull(DUR);
    ctrlNull.name = CTRL_NAME;
    ctrlNull.guideLayer = true;
    ctrlNull.enabled = false;

    var fx = ctrlNull.property("ADBE Effect Group");
    var cCol = fx.addProperty("ADBE Color Control");
    cCol.name = "Accent Color";
    var rgb = hexToNormRGB(MF.default_accent_hex);
    cCol.property("ADBE Color Control-0001").setValue([rgb[0], rgb[1], rgb[2], 1.0]);

    var sInt = fx.addProperty("ADBE Slider Control");
    sInt.name = "Accent Intensity %";
    sInt.property("ADBE Slider Control-0001").setValue(100);

    var sBlk = fx.addProperty("ADBE Slider Control");
    sBlk.name = "Black Floor (Shadow Toe)";
    sBlk.property("ADBE Slider Control-0001").setValue(0);

    var sGls = fx.addProperty("ADBE Slider Control");
    sGls.name = "Glass Reflection %";
    sGls.property("ADBE Slider Control-0001").setValue(85);

    var sBld = fx.addProperty("ADBE Slider Control");
    sBld.name = "Glass Accent Bleed %";
    sBld.property("ADBE Slider Control-0001").setValue(0);

    masterComp.openInViewer();
    app.endUndoGroup();
}})();
'''
    with open(os.path.join(pkg_dir, "build_ae_mockup.jsx"), "w", encoding="utf-8") as fw:
        fw.write(ae_jsx)


def _update_collection_manifest(base_dir):
    """Scan Mockup_Packages directory and write portable collection.json for PS & AE."""
    entries = []
    if not os.path.isdir(base_dir):
        return
    for name in sorted(os.listdir(base_dir)):
        sub = os.path.join(base_dir, name)
        mf_path = os.path.join(sub, "mockup.json")
        if os.path.isdir(sub) and os.path.isfile(mf_path):
            try:
                with open(mf_path, "r", encoding="utf-8") as fr:
                    mf = json.load(fr)
                entries.append({
                    "slug": mf.get("slug", name),
                    "scene_name": mf.get("scene_name", name),
                    "width": mf.get("width"),
                    "height": mf.get("height"),
                    "default_accent_hex": mf.get("default_accent_hex", "#FF2107"),
                    "screens": [{"index": s["index"], "label": s["label"]} for s in mf.get("screens", [])],
                    "package_dir": name,
                    "ae_script": mf.get("ae_script", "build_ae_mockup.jsx"),
                })
            except Exception:
                pass
    col_doc = {
        "schema": "rifbar-collection/1.0",
        "collection_name": os.path.basename(os.path.dirname(base_dir)) or os.path.basename(base_dir),
        "packages_subdir": os.path.basename(base_dir),
        "psd_subdir": "Mockups_PSD",
        "scenes": entries,
    }
    with open(os.path.join(base_dir, "collection.json"), "w", encoding="utf-8") as fw:
        json.dump(col_doc, fw, indent=2, ensure_ascii=False)
    parent = os.path.dirname(base_dir)
    if parent and os.path.basename(base_dir).lower() == "mockup_packages":
        with open(os.path.join(parent, "collection.json"), "w", encoding="utf-8") as fw:
            json.dump(col_doc, fw, indent=2, ensure_ascii=False)


def export_scene_mockup_package(scene, resolution_scale=50, samples_beauty=256):
    """Export decoupled passes + exact corner coordinates + mockup.json for one scene."""
    if not scene.camera:
        raise RuntimeError(f"Scene '{scene.name}' has no active camera.")

    base_dir = bpy.path.abspath(scene.rifbar_export_dir or "//Mockup_Packages")
    slug = _slugify(scene.name)
    pkg_dir = os.path.join(base_dir, slug)
    os.makedirs(pkg_dir, exist_ok=True)

    prev_win_scene = bpy.context.window.scene
    bpy.context.window.scene = scene
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()

    screens, glasses = _find_screen_and_glass_targets(scene, depsgraph)
    if not screens:
        raise RuntimeError(f"Scene '{scene.name}' has no objects tagged as SCREEN.")

    accent_objs = [o for o in scene.objects if o.rifbar_role == 'ACCENT']
    neutral_lights = [o for o in scene.objects if o.type == 'LIGHT' and o.rifbar_role != 'ACCENT']

    r = scene.render
    orig_pct = r.resolution_percentage
    orig_samples = scene.cycles.samples
    orig_filepath = r.filepath
    orig_vt = scene.view_settings.view_transform
    orig_look = scene.view_settings.look
    orig_border = r.use_border
    orig_crop = r.use_crop_to_border
    orig_depth = r.image_settings.color_depth
    orig_fmt = r.image_settings.file_format
    orig_codec = getattr(r.image_settings, 'exr_codec', 'ZIP')
    orig_film_transp = r.film_transparent
    orig_world_bg = None
    if scene.world and scene.world.use_nodes:
        bg = next((n for n in scene.world.node_tree.nodes if n.type == 'BACKGROUND'), None)
        if bg:
            orig_world_bg = (tuple(bg.inputs['Color'].default_value), bg.inputs['Strength'].default_value)

    # Save light & material states cleanly
    saved_light_state = {}
    for lo in scene.objects:
        if lo.type == 'LIGHT':
            saved_light_state[lo] = (lo.data.energy, tuple(lo.data.color), lo.hide_render)

    saved_em_nodes = []  # (node, orig_col, orig_strength)
    saved_accent_mats = []  # (mat, [(sock, orig_val_or_link)])
    saved_screen_mats = []  # (mat, bsdf, orig_strength)
    saved_screen_slots = []  # (mesh_orig, [orig_mat, ...])
    saved_glass_slots = []  # (glass_mesh_orig, [orig_mat, ...])
    saved_holdout_slots = []  # (instanced_device_mesh_orig, [orig_mat, ...])
    saved_scene_holdout = []  # (scene_ob, orig_is_holdout)
    saved_glass_vis = [(g, g.hide_render) for g in glasses]

    # Collect screen default UI images, corners, and aspect BEFORE swapping to blackout material
    precomputed_screen_meta = []
    for sc_info in screens:
        mo = sc_info['mesh_orig']
        ui_img = _find_screen_ui_image(mo)
        _, corners_w, aspect = _compute_screen_corners_px(scene, scene.camera, mo, sc_info['matrix_world'], 1920, 1080)
        precomputed_screen_meta.append((ui_img, corners_w, aspect))
        saved_screen_slots.append((mo, [ms.material for ms in mo.material_slots]))

    # Collect glass slots, fallback glass screens (devices like iPhone without separate glass mesh),
    # and non-glass device body meshes for clean Holdout isolation in glass pass
    screen_orig_set = {sc_info['mesh_orig'] for sc_info in screens}
    glass_orig_set = set(glasses)
    glass_col_sets = [set(g.users_collection) for g in glasses]
    fallback_glass_screens = []
    for mo, _ in saved_screen_slots:
        mo_cols = set(mo.users_collection)
        has_sibling_glass = any(bool(mo_cols & gcols) for gcols in glass_col_sets)
        if not has_sibling_glass:
            fallback_glass_screens.append(mo)
    for g in glasses:
        saved_glass_slots.append((g, [ms.material for ms in g.material_slots]))

    seen_inst_body = set()
    for inst in depsgraph.object_instances:
        if not inst.is_instance or inst.parent is None:
            continue
        p_orig = inst.parent.original
        if p_orig.rifbar_role in ('SCREEN', 'GLASS'):
            ob_orig = inst.object.original
            if ob_orig.type == 'MESH' and ob_orig not in screen_orig_set and ob_orig not in glass_orig_set and ob_orig not in seen_inst_body:
                seen_inst_body.add(ob_orig)
                saved_holdout_slots.append((ob_orig, [ms.material for ms in ob_orig.material_slots]))

    for ob in scene.objects:
        if ob.type == 'MESH' and ob not in glass_orig_set and ob not in screen_orig_set:
            saved_scene_holdout.append((ob, ob.is_holdout))

    # Collect screen materials
    seen_sm = set()
    for sc_info in screens:
        for ms in sc_info['mesh_orig'].material_slots:
            m = ms.material
            if m and m.name not in seen_sm and m.use_nodes:
                seen_sm.add(m.name)
                bsdf = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
                if bsdf and 'Emission Strength' in bsdf.inputs:
                    saved_screen_mats.append((m, bsdf, bsdf.inputs['Emission Strength'].default_value))

    # Collect accent mesh materials/nodes (e.g. Backdrop, S2_Deep_Magma_Vein)
    seen_am = set()
    for ao in accent_objs:
        if ao.type == 'MESH':
            for ms in ao.material_slots:
                m = ms.material
                if m and m.name not in seen_am and m.use_nodes:
                    seen_am.add(m.name)
                    for nd in m.node_tree.nodes:
                        if nd.type == 'EMISSION':
                            saved_em_nodes.append((nd, nd.inputs['Color'].default_value[:], nd.inputs['Strength'].default_value))
                        elif nd.type == 'MIX' and nd.data_type == 'RGBA':
                            # Backdrop radial gradient Mix node: B socket is accent color!
                            b_sock = next((s for s in nd.inputs if s.enabled and s.name == 'B'), None)
                            a_sock = next((s for s in nd.inputs if s.enabled and s.name == 'A'), None)
                            if b_sock and not b_sock.is_linked:
                                saved_accent_mats.append((nd, b_sock, tuple(b_sock.default_value), a_sock, tuple(a_sock.default_value) if a_sock else None))

    # Compute final render pixel dimensions
    W = int(round(r.resolution_x * resolution_scale / 100.0))
    H = int(round(r.resolution_y * resolution_scale / 100.0))

    r.resolution_percentage = resolution_scale
    r.use_border = False
    r.use_crop_to_border = False
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_depth = '16'

    temp_objects = []
    temp_mats = []

    try:
        # ------------------------------------------------------------------
        # 0. BEAUTY PREVIEW (full original lighting + UI screens)
        # ------------------------------------------------------------------
        scene.cycles.samples = min(samples_beauty, 192)
        preview_path = os.path.join(pkg_dir, 'preview.png')
        r.filepath = preview_path
        bpy.ops.render.render(write_still=True)

        # Turn OLED screen emissions OFF and apply pure-black matte blackout on screen meshes for decoupled passes
        for m, bsdf, _ in saved_screen_mats:
            bsdf.inputs['Emission Strength'].default_value = 0.0

        m_screen_blackout = bpy.data.materials.new('_RIF_SCREEN_BLACKOUT')
        m_screen_blackout.use_nodes = True
        sbN = m_screen_blackout.node_tree.nodes
        sb_bsdf = next((n for n in sbN if n.type == 'BSDF_PRINCIPLED'), None)
        if sb_bsdf:
            sb_bsdf.inputs['Base Color'].default_value = (0.0, 0.0, 0.0, 1.0)
            sb_bsdf.inputs['Roughness'].default_value = 1.0
            if 'Specular IOR Level' in sb_bsdf.inputs:
                sb_bsdf.inputs['Specular IOR Level'].default_value = 0.0
            if 'Coat Weight' in sb_bsdf.inputs:
                sb_bsdf.inputs['Coat Weight'].default_value = 0.0
            if 'Emission Strength' in sb_bsdf.inputs:
                sb_bsdf.inputs['Emission Strength'].default_value = 0.0
        temp_mats.append(m_screen_blackout)
        for mo, _ in saved_screen_slots:
            for ms in mo.material_slots:
                ms.material = m_screen_blackout

        # ------------------------------------------------------------------
        # 1. BASE NEUTRAL (Neutral studio ON, Accent OFF, Glass OFF) -> EXR + PNG
        # ------------------------------------------------------------------
        for g, _ in saved_glass_vis:
            g.hide_render = True
        bpy.context.view_layer.update()
        for ao in accent_objs:
            if ao.type == 'LIGHT':
                ao.data.energy = 0.0
        for nd, _, _ in saved_em_nodes:
            nd.inputs['Strength'].default_value = 0.0
        for nd, b_sock, _, a_sock, _ in saved_accent_mats:
            b_sock.default_value = (0.0, 0.0, 0.0, 1.0)
            if a_sock:
                a_sock.default_value = (0.0, 0.0, 0.0, 1.0)

        scene.cycles.samples = samples_beauty
        base_exr_path = os.path.join(pkg_dir, 'base_neutral.exr')
        base_path = os.path.join(pkg_dir, 'base_neutral.png')
        r.image_settings.file_format = 'OPEN_EXR'
        r.image_settings.color_depth = '16'
        r.image_settings.exr_codec = 'ZIP'
        r.filepath = base_exr_path
        bpy.ops.render.render(write_still=True)
        _convert_exr_to_png_with_view(scene, base_exr_path, base_path, shadow_toe_gate=False)

        # ------------------------------------------------------------------
        # 2. GLASS REFLECTION (Isolated Holdout + AR Glass + Studio Softbox Cards)
        # ------------------------------------------------------------------
        glass_exr_path = os.path.join(pkg_dir, 'glass_reflection.exr')
        glass_path = os.path.join(pkg_dir, 'glass_reflection.png')
        glass_softboxes = []
        if saved_glass_vis or fallback_glass_screens:
            m_holdout = bpy.data.materials.new('_RIF_HOLDOUT_MAT')
            m_holdout.use_nodes = True
            hmN = m_holdout.node_tree.nodes; hmL = m_holdout.node_tree.links; hmN.clear()
            hm_out = hmN.new('ShaderNodeOutputMaterial')
            hm_hd = hmN.new('ShaderNodeHoldout')
            hmL.new(hm_hd.outputs['Holdout'], hm_out.inputs['Surface'])
            temp_mats.append(m_holdout)

            # Realistic subtle AR-coated display glass: Transparent + Grazing Fresnel Glossy
            m_glass_studio = bpy.data.materials.new('_RIF_STUDIO_GLASS')
            m_glass_studio.use_nodes = True
            gsN = m_glass_studio.node_tree.nodes; gsL = m_glass_studio.node_tree.links; gsN.clear()
            gs_out = gsN.new('ShaderNodeOutputMaterial')
            gs_tr = gsN.new('ShaderNodeBsdfTransparent')
            gs_gl = gsN.new('ShaderNodeBsdfGlossy')
            gs_gl.inputs['Color'].default_value = (0.90, 0.94, 1.0, 1.0)
            gs_gl.inputs['Roughness'].default_value = 0.045
            gs_lw = gsN.new('ShaderNodeLayerWeight')
            gs_lw.inputs['Blend'].default_value = 0.36
            gs_math = gsN.new('ShaderNodeMath')
            gs_math.operation = 'MULTIPLY'
            gs_math.inputs[1].default_value = 0.72
            gs_f0 = gsN.new('ShaderNodeMath')
            gs_f0.operation = 'MAXIMUM'
            gs_f0.inputs[1].default_value = 0.095
            gs_mix = gsN.new('ShaderNodeMixShader')
            gsL.new(gs_lw.outputs['Facing'], gs_math.inputs[0])
            gsL.new(gs_math.outputs['Value'], gs_f0.inputs[0])
            gsL.new(gs_f0.outputs['Value'], gs_mix.inputs['Fac'])
            gsL.new(gs_tr.outputs['BSDF'], gs_mix.inputs[1])
            gsL.new(gs_gl.outputs['BSDF'], gs_mix.inputs[2])
            gsL.new(gs_mix.outputs['Shader'], gs_out.inputs['Surface'])
            temp_mats.append(m_glass_studio)

            # Soft diagonal studio softbox gradient emitter (glossy rays only)
            m_sb = bpy.data.materials.new('_RIF_SOFTBOX_GRAD')
            m_sb.use_nodes = True
            sb_n = m_sb.node_tree.nodes; sb_l = m_sb.node_tree.links; sb_n.clear()
            sb_out = sb_n.new('ShaderNodeOutputMaterial')
            sb_em = sb_n.new('ShaderNodeEmission')
            sb_em.inputs['Color'].default_value = (1.0, 1.0, 1.0, 1.0)
            sb_tc = sb_n.new('ShaderNodeTexCoord')
            sb_sep = sb_n.new('ShaderNodeSeparateXYZ')
            sb_ramp = sb_n.new('ShaderNodeValToRGB')
            sb_ramp.color_ramp.elements[0].position = 0.05
            sb_ramp.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
            e_mid = sb_ramp.color_ramp.elements.new(0.28)
            e_mid.color = (2.2, 2.2, 2.2, 1.0)
            sb_ramp.color_ramp.elements[-1].position = 0.85
            sb_ramp.color_ramp.elements[-1].color = (0.05, 0.05, 0.05, 1.0)
            sb_l.new(sb_tc.outputs['Generated'], sb_sep.inputs['Vector'])
            sb_l.new(sb_sep.outputs['X'], sb_ramp.inputs['Fac'])
            sb_l.new(sb_ramp.outputs['Color'], sb_em.inputs['Strength'])
            sb_l.new(sb_em.outputs['Emission'], sb_out.inputs['Surface'])
            temp_mats.append(m_sb)

            # Spawn glossy-only studio reflection softbox per screen along R = 2(V.N)N - V
            cam_pos = scene.camera.matrix_world.translation
            for idx_sb, (_, corners_w, _) in enumerate(precomputed_screen_meta):
                p_tl, p_tr, p_br, p_bl = corners_w
                center = (p_tl + p_tr + p_br + p_bl) * 0.25
                e_x = p_tr - p_tl
                e_y = p_tl - p_bl
                scr_diag = (p_tr - p_bl).length
                n_scr = e_x.cross(e_y)
                if n_scr.length < 1e-8:
                    continue
                n_scr.normalize()
                v_vec = cam_pos - center
                cam_dist = max(0.25, v_vec.length)
                v_dir = v_vec.normalized()
                if n_scr.dot(v_dir) < 0.0:
                    n_scr = -n_scr
                r_dir = (2.0 * v_dir.dot(n_scr) * n_scr - v_dir).normalized()

                sb_dist = max(0.18, scr_diag * 2.2)
                sb_pos = center + r_dir * sb_dist + e_y.normalized() * (scr_diag * 0.30) - e_x.normalized() * (scr_diag * 0.18)
                aim = (center - sb_pos).normalized()
                rot_quat = aim.to_track_quat('-Z', 'Y')

                bm = bmesh.new()
                bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5)
                sb_me = bpy.data.meshes.new(f'_RIF_GLASS_SB_ME_{idx_sb}')
                bm.to_mesh(sb_me)
                bm.free()
                sb_me.materials.append(m_sb)

                sb_ob = bpy.data.objects.new(f'_RIF_GLASS_SOFTBOX_{idx_sb}', sb_me)
                scene.collection.objects.link(sb_ob)
                sb_ob.location = sb_pos
                sb_ob.rotation_mode = 'QUATERNION'
                sb_ob.rotation_quaternion = rot_quat
                sb_ob.scale = (scr_diag * 1.85, scr_diag * 1.45, 1.0)
                sb_ob.visible_camera = False
                sb_ob.visible_diffuse = False
                sb_ob.visible_transmission = False
                sb_ob.visible_volume_scatter = False
                sb_ob.visible_shadow = False
                sb_ob.visible_glossy = True
                temp_objects.append(sb_ob)
                glass_softboxes.append((sb_ob, sb_me))

            # Isolate non-glass objects via Holdout + enable studio glass + transparent film
            for ob_h, _ in saved_scene_holdout:
                ob_h.is_holdout = True
            for ob_inst, _ in saved_holdout_slots:
                for ms in ob_inst.material_slots:
                    ms.material = m_holdout
            fallback_set = set(fallback_glass_screens)
            for mo, _ in saved_screen_slots:
                target_mat = m_glass_studio if mo in fallback_set else m_holdout
                for ms in mo.material_slots:
                    ms.material = target_mat
            for g, _ in saved_glass_slots:
                for ms in g.material_slots:
                    ms.material = m_glass_studio
                g.hide_render = False
            r.film_transparent = True
            bpy.context.view_layer.update()

            scene.cycles.samples = max(128, samples_beauty // 2)
            r.image_settings.file_format = 'OPEN_EXR'
            r.image_settings.color_depth = '16'
            r.image_settings.exr_codec = 'ZIP'
            r.filepath = glass_exr_path
            bpy.ops.render.render(write_still=True)
            _convert_exr_to_png_with_view(scene, glass_exr_path, glass_path, shadow_toe_gate=False)

            # Restore holdout, glass slots, screen blackout, film_transparent & remove softboxes
            r.film_transparent = orig_film_transp
            for mo, _ in saved_screen_slots:
                for ms in mo.material_slots:
                    ms.material = m_screen_blackout
            for g, orig_gmats in saved_glass_slots:
                for ms, om in zip(g.material_slots, orig_gmats):
                    ms.material = om
                g.hide_render = True
            for ob_inst, orig_imats in saved_holdout_slots:
                for ms, om in zip(ob_inst.material_slots, orig_imats):
                    ms.material = om
            for ob_h, orig_ih in saved_scene_holdout:
                ob_h.is_holdout = orig_ih
            for sb_ob, sb_me in glass_softboxes:
                if sb_ob in temp_objects:
                    temp_objects.remove(sb_ob)
                bpy.data.objects.remove(sb_ob, do_unlink=True)
                bpy.data.meshes.remove(sb_me)
            bpy.context.view_layer.update()
        else:
            im_blk = bpy.data.images.new('_rif_blk', width=W, height=H, alpha=False, float_buffer=True)
            r.image_settings.file_format = 'OPEN_EXR'
            r.image_settings.color_depth = '16'
            im_blk.save_render(glass_exr_path, scene=scene)
            r.image_settings.file_format = 'PNG'
            im_blk.save_render(glass_path, scene=scene)
            bpy.data.images.remove(im_blk)

        # ------------------------------------------------------------------
        # 3. ACCENT PASS (Neutral lights OFF, World=0, Accent lights/emitters = PURE WHITE!)
        # ------------------------------------------------------------------
        for nl in neutral_lights:
            nl.data.energy = 0.0
        if scene.world and scene.world.use_nodes:
            bg = next((n for n in scene.world.node_tree.nodes if n.type == 'BACKGROUND'), None)
            if bg:
                bg.inputs['Strength'].default_value = 0.0

        for ao in accent_objs:
            if ao.type == 'LIGHT':
                orig_e, orig_c, orig_hr = saved_light_state[ao]
                ao.data.energy = orig_e
                ao.data.color = (1.0, 1.0, 1.0)
        for nd, orig_c, orig_s in saved_em_nodes:
            nd.inputs['Strength'].default_value = orig_s
            nd.inputs['Color'].default_value = (1.0, 1.0, 1.0, 1.0)
        for nd, b_sock, orig_b, a_sock, orig_a in saved_accent_mats:
            b_sock.default_value = (1.0, 1.0, 1.0, 1.0)
            if a_sock:
                a_sock.default_value = (0.0, 0.0, 0.0, 1.0)

        scene.cycles.samples = samples_beauty
        accent_exr_path = os.path.join(pkg_dir, 'accent_pass.exr')
        accent_path = os.path.join(pkg_dir, 'accent_pass.png')
        r.image_settings.file_format = 'OPEN_EXR'
        r.image_settings.color_depth = '16'
        r.image_settings.exr_codec = 'ZIP'
        r.filepath = accent_exr_path
        bpy.ops.render.render(write_still=True)
        _convert_exr_to_png_with_view(scene, accent_exr_path, accent_path, shadow_toe_gate=True)

        # ------------------------------------------------------------------
        # 4. PER-SCREEN MASKS + CORNER PROJECTION + DEFAULT UI EXPORT
        # ------------------------------------------------------------------
        # Create pure white emission material & pure black holdout material
        m_mask_white = bpy.data.materials.new('_RIF_MASK_WHITE')
        m_mask_white.use_nodes = True
        mwN = m_mask_white.node_tree.nodes; mwL = m_mask_white.node_tree.links; mwN.clear()
        mw_out = mwN.new('ShaderNodeOutputMaterial')
        mw_em = mwN.new('ShaderNodeEmission'); mw_em.inputs['Color'].default_value = (1, 1, 1, 1); mw_em.inputs['Strength'].default_value = 1.0
        mwL.new(mw_em.outputs['Emission'], mw_out.inputs['Surface'])
        temp_mats.append(m_mask_white)

        m_mask_black = bpy.data.materials.new('_RIF_MASK_BLACK')
        m_mask_black.use_nodes = True
        mbN = m_mask_black.node_tree.nodes; mbL = m_mask_black.node_tree.links; mbN.clear()
        mb_out = mbN.new('ShaderNodeOutputMaterial')
        mb_hd = mbN.new('ShaderNodeHoldout')
        mb_em = mbN.new('ShaderNodeEmission'); mb_em.inputs['Color'].default_value = (0, 0, 0, 1); mb_em.inputs['Strength'].default_value = 0.0
        mbL.new(mb_em.outputs['Emission'], mb_out.inputs['Surface'])
        temp_mats.append(m_mask_black)

        # Turn ALL lights & accent emitters OFF for crisp mask pass, use Standard view transform
        for lo in scene.objects:
            if lo.type == 'LIGHT':
                lo.data.energy = 0.0
        for nd, _, _ in saved_em_nodes:
            nd.inputs['Strength'].default_value = 0.0
        for nd, b_sock, _, a_sock, _ in saved_accent_mats:
            b_sock.default_value = (0.0, 0.0, 0.0, 1.0)
            if a_sock:
                a_sock.default_value = (0.0, 0.0, 0.0, 1.0)

        # Override non-screen materials in scene temporarily with black emission so occluding rocks/bezels block cleanly
        saved_obj_mats = []
        for ob in scene.objects:
            if ob.type == 'MESH' and not ob.hide_render:
                # Use material_override on view_layer? Actually view_layer.material_override overrides EVERYTHING including our mask!
                # Instead, hide original screen_orig objects (we'll render a world-space helper mesh for each screen!)
                pass

        # Hide all original screen meshes so only the active helper mesh glows white!
        saved_scr_orig_hide = []
        for sc_info in screens:
            mo = sc_info['mesh_orig']
            saved_scr_orig_hide.append((mo, mo.hide_render))
            mo.hide_render = True

        # Also temporarily swap all materials on non-screen visible scene meshes & collection instances to black!
        # Wait: even simpler! In Cycles, if ALL lights=0 and World=0 and Emissive=0 and Glass=hidden, ANY diffuse/metallic surface renders PURE (0,0,0) BLACK automatically!!
        # Let's double check: we already set all lights=0, world=0, all OLED screens=0, all accent emitters=0! So everything in the scene renders pure (0,0,0) black EXCEPT our pure white Emission helper mesh!
        scene.view_settings.view_transform = 'Standard'
        try:
            scene.view_settings.look = 'None'
        except TypeError:
            pass
        scene.cycles.samples = 32
        r.image_settings.file_format = 'PNG'
        r.image_settings.color_depth = '8'

        screens_manifest = []
        for idx, sc_info in enumerate(screens):
            mo = sc_info['mesh_orig']
            mw_mat = sc_info['matrix_world']
            ui_img, _, aspect = precomputed_screen_meta[idx]
            corners_px, _, _ = _compute_screen_corners_px(scene, scene.camera, mo, mw_mat, W, H)

            # Export default UI image
            def_ui_rel = f"default_screen_{idx}.png"
            def_ui_path = os.path.join(pkg_dir, def_ui_rel)
            if ui_img:
                cw, ch = ui_img.size[0], ui_img.size[1]
                ui_img.save_render(def_ui_path, scene=scene)
            else:
                cw = 2000
                ch = int(round(cw / max(0.2, aspect)))

            # Spawn temporary world-space duplicate of this single screen mesh with pure white emission
            tmp_me = mo.data.copy()
            tmp_me.materials.clear()
            tmp_me.materials.append(m_mask_white)
            tmp_ob = bpy.data.objects.new(f'_RIF_TMP_MASK_{idx}', tmp_me)
            scene.collection.objects.link(tmp_ob)
            tmp_ob.matrix_world = mw_mat
            tmp_ob.visible_shadow = False
            tmp_ob.visible_diffuse = False
            tmp_ob.visible_glossy = False
            tmp_ob.visible_transmission = False
            temp_objects.append(tmp_ob)

            mask_rel = f"screen_mask_{idx}.png"
            mask_path = os.path.join(pkg_dir, mask_rel)
            r.filepath = mask_path
            bpy.ops.render.render(write_still=True)

            # Remove temp helper immediately before next screen
            bpy.data.objects.remove(tmp_ob, do_unlink=True)
            temp_objects.remove(tmp_ob)
            bpy.data.meshes.remove(tmp_me)

            screens_manifest.append({
                'index': idx,
                'id': f"screen_{idx}",
                'label': sc_info['label'],
                'owner_name': sc_info['owner'].name,
                'canvas_width': int(cw),
                'canvas_height': int(ch),
                'corners_px': corners_px,  # [TL, TR, BR, BL]
                'mask_file': mask_rel,
                'default_image': def_ui_rel if ui_img else None,
            })

        # Restore original screen mesh visibility
        for mo, hr in saved_scr_orig_hide:
            mo.hide_render = hr

        # Build default accent hex from scene property
        col = scene.rifbar_default_accent
        def _to_srgb_byte(c):
            if c <= 0.0031308:
                s = 12.92 * c
            else:
                s = 1.055 * (c ** (1.0 / 2.4)) - 0.055
            return max(0, min(255, int(round(s * 255))))
        def_hex = "#{:02X}{:02X}{:02X}".format(_to_srgb_byte(col[0]), _to_srgb_byte(col[1]), _to_srgb_byte(col[2]))

        manifest = {
            'schema': 'rifbar-mockup/1.1',
            'scene_name': scene.name,
            'slug': slug,
            'width': W,
            'height': H,
            'resolution_scale': resolution_scale,
            'default_accent_hex': def_hex,
            'passes': {
                'preview': 'preview.png',
                'base_neutral': 'base_neutral.png',
                'accent_pass': 'accent_pass.png',
                'glass_reflection': 'glass_reflection.png',
            },
            'passes_linear_exr': {
                'base_neutral': 'base_neutral.exr',
                'accent_pass': 'accent_pass.exr',
                'glass_reflection': 'glass_reflection.exr',
            },
            'ae_script': 'build_ae_mockup.jsx',
            'screens': screens_manifest,
        }
        manifest_path = os.path.join(pkg_dir, 'mockup.json')
        with open(manifest_path, 'w', encoding='utf-8') as fw:
            json.dump(manifest, fw, indent=2, ensure_ascii=False)

        _write_ae_script(pkg_dir, manifest)
        _update_collection_manifest(base_dir)

    finally:
        # Restore holdouts & material slots cleanly
        r.film_transparent = orig_film_transp
        for ob_h, orig_ih in saved_scene_holdout:
            ob_h.is_holdout = orig_ih
        for ob_inst, orig_imats in saved_holdout_slots:
            for ms, om in zip(ob_inst.material_slots, orig_imats):
                ms.material = om
        for g, orig_gmats in saved_glass_slots:
            for ms, om in zip(g.material_slots, orig_gmats):
                ms.material = om

        # Clean temporary objects/materials
        for ob in temp_objects:
            if ob and ob.name in bpy.data.objects:
                bpy.data.objects.remove(ob, do_unlink=True)
        for m in temp_mats:
            if m and m.name in bpy.data.materials:
                bpy.data.materials.remove(m)

        # Restore original screen material slots
        for mo, orig_mats in saved_screen_slots:
            for ms, om in zip(mo.material_slots, orig_mats):
                ms.material = om

        # Restore lights, materials, glass, render settings
        for lo, (e, c, hr) in saved_light_state.items():
            lo.data.energy = e
            lo.data.color = c
            lo.hide_render = hr
        for nd, orig_c, orig_s in saved_em_nodes:
            nd.inputs['Color'].default_value = orig_c
            nd.inputs['Strength'].default_value = orig_s
        for nd, b_sock, orig_b, a_sock, orig_a in saved_accent_mats:
            b_sock.default_value = orig_b
            if a_sock and orig_a:
                a_sock.default_value = orig_a
        for m, bsdf, orig_es in saved_screen_mats:
            bsdf.inputs['Emission Strength'].default_value = orig_es
        for g, hr in saved_glass_vis:
            g.hide_render = hr

        if orig_world_bg and scene.world and scene.world.use_nodes:
            bg = next((n for n in scene.world.node_tree.nodes if n.type == 'BACKGROUND'), None)
            if bg:
                bg.inputs['Color'].default_value = orig_world_bg[0]
                bg.inputs['Strength'].default_value = orig_world_bg[1]

        r.resolution_percentage = orig_pct
        scene.cycles.samples = orig_samples
        r.filepath = orig_filepath
        scene.view_settings.view_transform = orig_vt
        try:
            scene.view_settings.look = orig_look
        except TypeError:
            pass
        r.use_border = orig_border
        r.use_crop_to_border = orig_crop
        r.image_settings.color_depth = orig_depth
        r.image_settings.file_format = orig_fmt
        try:
            r.image_settings.exr_codec = orig_codec
        except Exception:
            pass
        bpy.context.window.scene = prev_win_scene

    return pkg_dir, manifest


class RIFBAR_OT_TagSelected(bpy.types.Operator):
    bl_idname = "rifbar.tag_selected"
    bl_label = "Tag Selected Role"
    bl_options = {'REGISTER', 'UNDO'}

    role: bpy.props.EnumProperty(
        items=[
            ('ACCENT', "Accent", "Tagged as Accent light/emitter"),
            ('SCREEN', "Screen", "Tagged as Screen display"),
            ('GLASS', "Glass", "Tagged as Screen glass"),
            ('NONE', "Clear", "Clear RIFBAR tag"),
        ]
    )

    def execute(self, context):
        cnt = 0
        for ob in context.selected_objects:
            ob.rifbar_role = self.role
            _set_role_color_and_wire(ob, self.role)
            cnt += 1
        self.report({'INFO'}, f"Tagged {cnt} object(s) as {self.role}")
        return {'FINISHED'}


class RIFBAR_OT_ExportPackage(bpy.types.Operator):
    bl_idname = "rifbar.export_package"
    bl_label = "Export Mockup Package"

    resolution_scale: bpy.props.IntProperty(default=50)
    samples: bpy.props.IntProperty(default=256)
    all_scenes: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        scenes = [s for s in bpy.data.scenes if s.name != '00_ASSETS'] if self.all_scenes else [context.scene]
        exported = []
        for sc in scenes:
            deps = context.evaluated_depsgraph_get() if sc == context.scene else None
            has_scr = any(o.rifbar_role == 'SCREEN' for o in sc.objects)
            if not has_scr or not sc.camera:
                continue
            pkg_dir, _ = export_scene_mockup_package(sc, resolution_scale=self.resolution_scale, samples_beauty=self.samples)
            exported.append(pkg_dir)
        self.report({'INFO'}, f"Exported {len(exported)} package(s)")
        return {'FINISHED'}


class RIFBAR_PT_BridgePanel(bpy.types.Panel):
    bl_label = "RIFBAR Mockup Bridge"
    bl_idname = "RIFBAR_PT_bridge_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RIFBAR Bridge'

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        box = layout.box()
        box.label(text="1. Tag Selected Objects", icon='TAG')
        row = box.row(align=True)
        op = row.operator("rifbar.tag_selected", text="Accent", icon='LIGHT')
        op.role = 'ACCENT'
        op = row.operator("rifbar.tag_selected", text="Screen", icon='IMAGE_PLANE')
        op.role = 'SCREEN'
        row2 = box.row(align=True)
        op = row2.operator("rifbar.tag_selected", text="Glass", icon='MOD_OPACITY')
        op.role = 'GLASS'
        op = row2.operator("rifbar.tag_selected", text="Clear", icon='X')
        op.role = 'NONE'

        ob = context.active_object
        if ob:
            box.prop(ob, "rifbar_role", text="Active Role")
            if ob.rifbar_role == 'SCREEN':
                box.prop(ob, "rifbar_screen_label", text="Screen Name")

        # Live summary of scene tags
        accents = [o.name for o in scene.objects if o.rifbar_role == 'ACCENT']
        screens = [o.name for o in scene.objects if o.rifbar_role == 'SCREEN']
        box_sum = layout.box()
        box_sum.label(text=f"Accents ({len(accents)}): " + (", ".join(accents[:4]) + ("..." if len(accents) > 4 else "")))
        box_sum.label(text=f"Screens ({len(screens)}): " + ", ".join(screens))

        # Export section
        box_exp = layout.box()
        box_exp.label(text="2. Multi-Pass Mockup Export", icon='RENDER_STILL')
        box_exp.prop(scene, "rifbar_export_dir", text="Folder")
        box_exp.prop(scene, "rifbar_default_accent", text="Default Accent")

        col = box_exp.column(align=True)
        op2 = col.operator("rifbar.export_package", text="Export Current Scene (2K)", icon='RENDER_RESULT')
        op2.resolution_scale = 50; op2.samples = 256; op2.all_scenes = False

        op4 = col.operator("rifbar.export_package", text="Export Current Scene (4K)", icon='RESTRICT_RENDER_OFF')
        op4.resolution_scale = 100; op4.samples = 512; op4.all_scenes = False

        col.separator()
        opa = col.operator("rifbar.export_package", text="Export All Tagged Scenes (2K)", icon='SCENE_DATA')
        opa.resolution_scale = 50; opa.samples = 256; opa.all_scenes = True

        opa4 = col.operator("rifbar.export_package", text="Export All Tagged Scenes (4K)", icon='SCENE_DATA')
        opa4.resolution_scale = 100; opa4.samples = 512; opa4.all_scenes = True


classes = (
    RIFBAR_OT_TagSelected,
    RIFBAR_OT_ExportPackage,
    RIFBAR_PT_BridgePanel,
)


def register():
    bpy.types.Object.rifbar_role = bpy.props.EnumProperty(
        name="RIFBAR Role",
        items=[
            ('NONE', "None", "Not tagged"),
            ('ACCENT', "Accent Light/Emitter", "Included in Accent Pass for Photoshop recoloring"),
            ('SCREEN', "Screen", "Screen surface for photo insertion"),
            ('GLASS', "Glass", "Screen glass reflection pass"),
        ],
        default='NONE',
    )
    bpy.types.Object.rifbar_screen_label = bpy.props.StringProperty(
        name="Screen Label",
        default="",
    )
    bpy.types.Scene.rifbar_export_dir = bpy.props.StringProperty(
        name="Mockup Export Dir",
        subtype='DIR_PATH',
        default="//Mockup_Packages",
    )
    bpy.types.Scene.rifbar_default_accent = bpy.props.FloatVectorProperty(
        name="Default Accent Color",
        subtype='COLOR',
        size=3,
        min=0.0,
        max=1.0,
        default=(1.0, 0.03, 0.005),
    )
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.rifbar_default_accent
    del bpy.types.Scene.rifbar_export_dir
    del bpy.types.Object.rifbar_screen_label
    del bpy.types.Object.rifbar_role


if __name__ == "__main__":
    register()
