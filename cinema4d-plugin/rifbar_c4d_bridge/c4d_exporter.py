# Cinema 4D 2026 & 2027 Multi-Pass Exporter (Redshift + Standard / Physical)
# Exports: preview.png, base_neutral.(exr|png), accent_pass.(exr|png),
#          glass_reflection.(exr|png), screen_mask_*.png, default_screen_*.png,
#          mockup.json, build_ae_mockup.jsx, collection.json, and Master .psd

import os
import re
import json
import math
import c4d
from c4d import documents, bitmaps, utils

import psd_ae_writer

PLUGIN_ID = 1064891
KEY_ROLE = 1
KEY_LABEL = 2

REDSHIFT_ENGINE_ID = 1036219
REDSHIFT_LIGHT_ID = 1036751

FORMAT_PNG = getattr(c4d, "FILTER_PNG", 1023671)
FORMAT_EXR = getattr(c4d, "FILTER_EXR", 1020031)


def slugify(name):
    s = re.sub(r"[^\w\-]+", "_", (name or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "C4D_Scene"


def get_role(op):
    if op is None:
        return "NONE"
    bc = op.GetDataInstance().GetContainer(PLUGIN_ID)
    return bc.GetString(KEY_ROLE, "NONE") or "NONE"


def get_screen_label(op):
    if op is None:
        return ""
    bc = op.GetDataInstance().GetContainer(PLUGIN_ID)
    return bc.GetString(KEY_LABEL, "") or op.GetName()


def set_role(op, role, label=None):
    bc = op.GetDataInstance().GetContainerInstance(PLUGIN_ID)
    bc.SetString(KEY_ROLE, role)
    if label is not None:
        bc.SetString(KEY_LABEL, label)

    # Create or remove viewport Annotation badge so tags stay visible in Viewport/OM
    ann = None
    for t in op.GetTags():
        if t.GetType() == c4d.Tannotation and t.GetName().startswith("[RIFBAR]"):
            ann = t
            break
    if role == "NONE":
        if ann:
            ann.Remove()
        return

    if ann is None:
        ann = c4d.BaseTag(c4d.Tannotation)
        op.InsertTag(ann)
    ann.SetName(f"[RIFBAR] {role}")
    lbl_text = f"RIFBAR: {role}"
    if role == "SCREEN":
        lbl_text += f" ({label or op.GetName()})"
    try:
        ann[c4d.ANNOTATIONTAG_TEXT] = lbl_text
        if role == "ACCENT":
            ann[c4d.ANNOTATIONTAG_COLOR] = c4d.Vector(1.0, 0.16, 0.10)
        elif role == "SCREEN":
            ann[c4d.ANNOTATIONTAG_COLOR] = c4d.Vector(0.10, 0.68, 1.0)
        elif role == "GLASS":
            ann[c4d.ANNOTATIONTAG_COLOR] = c4d.Vector(0.30, 0.95, 0.65)
    except Exception:
        pass


def iter_objects(root):
    cur = root
    while cur:
        yield cur
        for ch in iter_objects(cur.GetDown()):
            yield ch
        cur = cur.GetNext()


def _solve_3x3(M, y):
    # Gaussian elimination 3x3
    A = [list(M[r]) + [float(y[r])] for r in range(3)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(A[r][col]))
        A[col], A[piv] = A[piv], A[col]
        diag = A[col][col]
        if abs(diag) < 1e-12:
            return [0.0, 0.0, 0.0]
        for c in range(col, 4):
            A[col][c] /= diag
        for r in range(3):
            if r == col:
                continue
            f = A[r][col]
            for c in range(col, 4):
                A[r][c] -= f * A[col][c]
    return [A[i][3] for i in range(3)]


def compute_screen_corners_px(doc, cam, screen_obj, W, H):
    """Fit UV->local plane on PolygonObject's UVWTag and project [TL, TR, BR, BL] into active camera pixels."""
    if not isinstance(screen_obj, c4d.PolygonObject):
        # Attempt polygonization if primitive/generator
        res = utils.SendModelingCommand(
            command=c4d.MCOMMAND_CURRENTSTATETOOBJECT,
            list=[screen_obj],
            mode=c4d.MODELINGCOMMANDMODE_ALL,
            doc=doc,
        )
        if not res or not isinstance(res[0], c4d.PolygonObject):
            return [[0, 0], [W, 0], [W, H], [0, H]], [c4d.Vector(0, 0, 0)] * 4, (W / max(1.0, H))
        poly_obj = res[0]
        mg = screen_obj.GetMg()
    else:
        poly_obj = screen_obj
        mg = screen_obj.GetMg()

    uvw = poly_obj.GetTag(c4d.Tuvw)
    pts = poly_obj.GetAllPoints()
    polys = poly_obj.GetAllPolygons()

    if uvw is not None and len(polys) > 0:
        # Normal equations for [1, u, v] -> X, Y, Z
        XtX = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
        XtX_x = [0.0, 0.0, 0.0]
        XtX_y = [0.0, 0.0, 0.0]
        XtX_z = [0.0, 0.0, 0.0]

        for pi, poly in enumerate(polys):
            d = uvw.GetSlow(pi)
            if not d:
                continue
            vert_indices = [poly.a, poly.b, poly.c] if poly.c == poly.d else [poly.a, poly.b, poly.c, poly.d]
            uv_keys = ["a", "b", "c"] if poly.c == poly.d else ["a", "b", "c", "d"]
            for vi, uk in zip(vert_indices, uv_keys):
                uv = d[uk]
                p = pts[vi]
                row = (1.0, float(uv.x), float(uv.y))
                for r in range(3):
                    for c in range(3):
                        XtX[r][c] += row[r] * row[c]
                    XtX_x[r] += row[r] * p.x
                    XtX_y[r] += row[r] * p.y
                    XtX_z[r] += row[r] * p.z

        cx = _solve_3x3(XtX, XtX_x)
        cy = _solve_3x3(XtX, XtX_y)
        cz = _solve_3x3(XtX, XtX_z)

        def p_uv(u, v):
            loc = c4d.Vector(
                cx[0] + cx[1] * u + cx[2] * v,
                cy[0] + cy[1] * u + cy[2] * v,
                cz[0] + cz[1] * u + cz[2] * v,
            )
            return mg * loc

        # In Cinema 4D UVWTag, v=0 is top (or bottom depending on orientation; check both against V_img=(0,0) top-left)
        corners_w = [p_uv(0.0, 1.0), p_uv(1.0, 1.0), p_uv(1.0, 0.0), p_uv(0.0, 0.0)]
    else:
        mp = poly_obj.GetMp()
        rad = poly_obj.GetRad()
        corners_w = [
            mg * c4d.Vector(mp.x - rad.x, mp.y + rad.y, mp.z),
            mg * c4d.Vector(mp.x + rad.x, mp.y + rad.y, mp.z),
            mg * c4d.Vector(mp.x + rad.x, mp.y - rad.y, mp.z),
            mg * c4d.Vector(mp.x - rad.x, mp.y - rad.y, mp.z),
        ]

    # Exact pinhole projection through active CameraObject
    cam_inv = ~cam.GetMg()
    aperture = float(cam[c4d.CAMERAOBJECT_APERTURE] or 36.0)
    focal = float(cam[c4d.CAMERAOBJECT_FOCUS] or 36.0)
    ox = float(cam[c4d.CAMERAOBJECT_FILM_OFFSET_X] or 0.0)
    oy = float(cam[c4d.CAMERAOBJECT_FILM_OFFSET_Y] or 0.0)
    aspect = float(W) / max(1.0, float(H))
    tan_hx = (aperture * 0.5) / max(1e-5, focal)
    tan_hy = tan_hx / max(1e-5, aspect)

    corners_px = []
    for pw in corners_w:
        pc = cam_inv * pw
        z = max(1e-5, pc.z)
        ndc_x = (pc.x / (z * tan_hx)) * 0.5 + 0.5 - ox
        ndc_y = 0.5 - (pc.y / (z * tan_hy)) * 0.5 - oy
        corners_px.append([round(ndc_x * W, 2), round(ndc_y * H, 2)])

    return corners_px, corners_w, aspect


def _set_light_energy(light_obj, enabled, make_white=False):
    if light_obj is None:
        return
    if not enabled:
        light_obj.SetRenderMode(c4d.MODE_OFF)
        light_obj[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_OFF
        return
    light_obj[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_UNDEF
    if make_white:
        if light_obj.GetType() == c4d.Olight:
            light_obj[c4d.LIGHT_COLOR] = c4d.Vector(1.0, 1.0, 1.0)
        elif light_obj.GetType() == REDSHIFT_LIGHT_ID:
            for cid in (getattr(c4d, "REDSHIFT_LIGHT_COLOR", 10002),):
                try:
                    light_obj[cid] = c4d.Vector(1.0, 1.0, 1.0)
                except Exception:
                    pass


def _is_light(op):
    return op.GetType() in (c4d.Olight, REDSHIFT_LIGHT_ID) or "Light" in op.GetTypeName()


def _make_standard_emissive_mat(doc, name, rgb_vec):
    mat = c4d.BaseMaterial(c4d.Mmaterial)
    mat.SetName(name)
    mat[c4d.MATERIAL_USE_COLOR] = False
    mat[c4d.MATERIAL_USE_REFLECTION] = False
    mat[c4d.MATERIAL_USE_LUMINANCE] = True
    mat[c4d.MATERIAL_LUMINANCE_COLOR] = rgb_vec
    mat[c4d.MATERIAL_LUMINANCE_BRIGHTNESS] = 1.0
    doc.InsertMaterial(mat)
    return mat


def _make_ar_glass_mat(doc, name):
    mat = c4d.BaseMaterial(c4d.Mmaterial)
    mat.SetName(name)
    mat[c4d.MATERIAL_USE_COLOR] = False
    mat[c4d.MATERIAL_USE_TRANSPARENCY] = True
    mat[c4d.MATERIAL_TRANSPARENCY_COLOR] = c4d.Vector(1.0, 1.0, 1.0)
    mat[c4d.MATERIAL_TRANSPARENCY_BRIGHTNESS] = 1.0
    mat[c4d.MATERIAL_TRANSPARENCY_REFRACTION] = 1.0
    mat[c4d.MATERIAL_USE_REFLECTION] = True
    try:
        # Clean Fresnel specular coating
        mat[c4d.REFLECTION_LAYER_MAIN_DISTRIBUTION] = 3
        mat[c4d.REFLECTION_LAYER_MAIN_VALUE_SPECULAR] = 0.65
        mat[c4d.REFLECTION_LAYER_MAIN_VALUE_ROUGHNESS] = 0.045
    except Exception:
        pass
    doc.InsertMaterial(mat)
    return mat


def _assign_single_mat(op, mat):
    for t in list(op.GetTags()):
        if t.GetType() == c4d.Ttexture:
            t.Remove()
    tt = c4d.BaseTag(c4d.Ttexture)
    tt.SetMaterial(mat)
    tt[c4d.TEXTURETAG_PROJECTION] = c4d.TEXTURETAG_PROJECTION_UVW
    op.InsertTag(tt)


def _extract_screen_texture_path(screen_obj):
    for t in screen_obj.GetTags():
        if t.GetType() == c4d.Ttexture:
            mat = t.GetMaterial()
            if not mat:
                continue
            for sh_id in (c4d.MATERIAL_COLOR_SHADER, c4d.MATERIAL_LUMINANCE_SHADER):
                try:
                    sh = mat[sh_id]
                    if sh and sh.GetType() == c4d.Xbitmap:
                        p = sh[c4d.BITMAPSHADER_FILENAME]
                        if p and os.path.isfile(p):
                            return p
                except Exception:
                    pass
    return None


def _render_clone_to_bitmap(clone_doc, W, H, out_exr_path=None, out_png_path=None):
    rd = clone_doc.GetActiveRenderData()
    rd[c4d.RDATA_XRES] = float(W)
    rd[c4d.RDATA_YRES] = float(H)
    bmp = bitmaps.MultipassBitmap(W, H, c4d.COLORMODE_RGBf if out_exr_path else c4d.COLORMODE_RGB)
    bmp.AddChannel(True, True)
    flags = c4d.RENDERFLAGS_EXTERNAL | c4d.RENDERFLAGS_NODOCUMENTCLONE
    res = documents.RenderDocument(clone_doc, rd.GetDataInstance(), bmp, flags)
    if res != c4d.RENDERRESULT_OK:
        raise RuntimeError(f"Cinema 4D RenderDocument failed with code {res}")
    if out_exr_path:
        bmp.Save(out_exr_path, FORMAT_EXR, None, c4d.SAVEBIT_USE_ICC_PROFILE)
    if out_png_path:
        bmp.Save(out_png_path, FORMAT_PNG, None, c4d.SAVEBIT_NONE)


def export_c4d_mockup_package(doc, out_base_dir, resolution_scale=50, default_accent_rgb=(1.0, 0.13, 0.03)):
    """Clones doc per pass (non-destructive) and exports full PS + AE + EXR package."""
    bd = doc.GetActiveBaseDraw()
    cam = bd.GetSceneCamera(doc) if bd else None
    if not isinstance(cam, c4d.CameraObject):
        # Fallback: first camera in scene
        for op in iter_objects(doc.GetFirstObject()):
            if isinstance(op, c4d.CameraObject):
                cam = op
                break
    if cam is None:
        raise RuntimeError("No active Camera found in Cinema 4D scene.")

    rd = doc.GetActiveRenderData()
    W = int(round(rd[c4d.RDATA_XRES] * resolution_scale / 100.0))
    H = int(round(rd[c4d.RDATA_YRES] * resolution_scale / 100.0))

    doc_name = os.path.splitext(doc.GetDocumentName() or "C4D_Mockup")[0]
    slug = slugify(doc_name)
    pkg_dir = os.path.join(out_base_dir, slug)
    os.makedirs(pkg_dir, exist_ok=True)

    # Identify tagged objects by GUID/path in live doc
    screens = []
    glasses = []
    accents = []
    for op in iter_objects(doc.GetFirstObject()):
        role = get_role(op)
        if role == "SCREEN":
            screens.append(op)
        elif role == "GLASS":
            glasses.append(op)
        elif role == "ACCENT":
            accents.append(op)
    if not screens:
        raise RuntimeError("No objects tagged as SCREEN in Cinema 4D scene.")

    screens.sort(key=lambda o: (o.GetMg().off.x, -o.GetMg().off.y))

    def _clone_and_map():
        c = doc.GetClone(c4d.COPYFLAGS_NONE)
        by_name = {}
        for o in iter_objects(c.GetFirstObject()):
            by_name[o.GetName()] = o
        c_cam = by_name.get(cam.GetName())
        return c, by_name, c_cam

    # ------------------------------------------------------------------
    # 0. BEAUTY PREVIEW
    # ------------------------------------------------------------------
    c0, _, _ = _clone_and_map()
    preview_path = os.path.join(pkg_dir, "preview.png")
    _render_clone_to_bitmap(c0, W, H, out_png_path=preview_path)
    documents.KillDocument(c0)

    # ------------------------------------------------------------------
    # 1. BASE NEUTRAL (Accent OFF, Glass Hidden, Screens Pure Black)
    # ------------------------------------------------------------------
    c1, map1, _ = _clone_and_map()
    blk_mat1 = _make_standard_emissive_mat(c1, "_RIF_BLK", c4d.Vector(0, 0, 0))
    for op in accents:
        co = map1.get(op.GetName())
        if co:
            _set_light_energy(co, False)
            co[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_OFF
    for g in glasses:
        cg = map1.get(g.GetName())
        if cg:
            cg[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_OFF
    for s in screens:
        cs = map1.get(s.GetName())
        if cs:
            _assign_single_mat(cs, blk_mat1)

    base_exr = os.path.join(pkg_dir, "base_neutral.exr")
    base_png = os.path.join(pkg_dir, "base_neutral.png")
    _render_clone_to_bitmap(c1, W, H, out_exr_path=base_exr, out_png_path=base_png)
    documents.KillDocument(c1)

    # ------------------------------------------------------------------
    # 2. GLASS REFLECTION (Holdout Matte Occluders + AR Glass + Studio Softbox Cards)
    # ------------------------------------------------------------------
    c2, map2, c2_cam = _clone_and_map()
    glass_exr = os.path.join(pkg_dir, "glass_reflection.exr")
    glass_png = os.path.join(pkg_dir, "glass_reflection.png")
    glass_names = {g.GetName() for g in glasses}
    for s in screens:
        par = s.GetUp()
        has_sib_glass = False
        if par:
            ch = par.GetDown()
            while ch:
                if ch.GetName() in glass_names:
                    has_sib_glass = True
                    break
                ch = ch.GetNext()
        elif glasses:
            has_sib_glass = True
        if not has_sib_glass:
            glass_names.add(s.GetName())

    if glass_names:
        glass_mat = _make_ar_glass_mat(c2, "_RIF_AR_GLASS")
        blk_mat2 = _make_standard_emissive_mat(c2, "_RIF_HOLDOUT", c4d.Vector(0, 0, 0))
        for op in iter_objects(c2.GetFirstObject()):
            if _is_light(op) or isinstance(op, c4d.CameraObject):
                continue
            if op.GetName() in glass_names:
                op[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_UNDEF
                _assign_single_mat(op, glass_mat)
            elif isinstance(op, c4d.PolygonObject) or op.CheckType(c4d.Obase):
                _assign_single_mat(op, blk_mat2)
                comp = c4d.BaseTag(c4d.Tcompositing)
                comp[c4d.COMPOSITINGTAG_MATTEOBJECT] = True
                comp[c4d.COMPOSITINGTAG_MATTECOLOR] = c4d.Vector(0, 0, 0)
                op.InsertTag(comp)

        # Spawn softbox reflection cards visible to reflections/specular only
        sb_mat = _make_standard_emissive_mat(c2, "_RIF_SB_EMIT", c4d.Vector(1.0, 1.0, 1.0))
        cam_pos = c2_cam.GetMg().off if c2_cam else c4d.Vector(0, 0, -500)
        for i_s, s in enumerate(screens):
            cs = map2.get(s.GetName())
            if not cs or not c2_cam:
                continue
            _, cw_pts, _ = compute_screen_corners_px(c2, c2_cam, cs, W, H)
            p_tl, p_tr, p_br, p_bl = cw_pts
            center = (p_tl + p_tr + p_br + p_bl) * 0.25
            n_scr = (p_tr - p_tl).Cross(p_tl - p_bl)
            if n_scr.GetLength() < 1e-6:
                continue
            n_scr.Normalize()
            v_vec = cam_pos - center
            cam_dist = max(25.0, v_vec.GetLength())
            v_dir = v_vec.GetNormalized()
            if n_scr.Dot(v_dir) < 0.0:
                n_scr = -n_scr
            r_dir = (n_scr * (2.0 * v_dir.Dot(n_scr)) - v_dir).GetNormalized()
            diag = (p_tr - p_bl).GetLength()
            sb_dist = max(18.0, diag * 2.2)
            sb_pos = center + r_dir * sb_dist
            plane = c4d.BaseObject(c4d.Oplane)
            plane.SetName(f"_RIF_GLASS_SB_{i_s}")
            plane[c4d.PRIM_PLANE_WIDTH] = diag * 1.85
            plane[c4d.PRIM_PLANE_HEIGHT] = diag * 1.45
            plane.SetAbsPos(sb_pos)
            # Align +Y/+Z normal toward screen center
            z_axis = (center - sb_pos).GetNormalized()
            x_axis = c4d.Vector(0, 1, 0).Cross(z_axis).GetNormalized()
            y_axis = z_axis.Cross(x_axis).GetNormalized()
            plane.SetMg(c4d.Matrix(sb_pos, x_axis, y_axis, z_axis))
            _assign_single_mat(plane, sb_mat)
            sb_comp = c4d.BaseTag(c4d.Tcompositing)
            sb_comp[c4d.COMPOSITINGTAG_SEENBYCAMERA] = False
            sb_comp[c4d.COMPOSITINGTAG_CASTSHADOW] = False
            sb_comp[c4d.COMPOSITINGTAG_SEENBYRAYS] = True
            plane.InsertTag(sb_comp)
            c2.InsertObject(plane)

        _render_clone_to_bitmap(c2, W, H, out_exr_path=glass_exr, out_png_path=glass_png)
    else:
        bmp = bitmaps.MultipassBitmap(W, H, c4d.COLORMODE_RGBf)
        bmp.Save(glass_exr, FORMAT_EXR, None, c4d.SAVEBIT_NONE)
        bmp.Save(glass_png, FORMAT_PNG, None, c4d.SAVEBIT_NONE)
    documents.KillDocument(c2)

    # ------------------------------------------------------------------
    # 3. ACCENT PASS (Neutral lights OFF, Accent lights/emitters PURE WHITE)
    # ------------------------------------------------------------------
    c3, map3, _ = _clone_and_map()
    blk_mat3 = _make_standard_emissive_mat(c3, "_RIF_BLK3", c4d.Vector(0, 0, 0))
    wht_mat3 = _make_standard_emissive_mat(c3, "_RIF_ACC_WHT", c4d.Vector(1, 1, 1))
    accent_names = {a.GetName() for a in accents}
    for op in iter_objects(c3.GetFirstObject()):
        if _is_light(op):
            if op.GetName() in accent_names:
                _set_light_energy(op, True, make_white=True)
            else:
                _set_light_energy(op, False)
        elif op.GetName() in accent_names:
            _assign_single_mat(op, wht_mat3)
    for g in glasses:
        cg = map3.get(g.GetName())
        if cg:
            cg[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_OFF
    for s in screens:
        cs = map3.get(s.GetName())
        if cs:
            _assign_single_mat(cs, blk_mat3)

    acc_exr = os.path.join(pkg_dir, "accent_pass.exr")
    acc_png = os.path.join(pkg_dir, "accent_pass.png")
    _render_clone_to_bitmap(c3, W, H, out_exr_path=acc_exr, out_png_path=acc_png)
    documents.KillDocument(c3)

    # ------------------------------------------------------------------
    # 4. PER-SCREEN MASKS + CORNERS + DEFAULT TEXTURES
    # ------------------------------------------------------------------
    screens_manifest = []
    for idx, s in enumerate(screens):
        cm, map_m, cm_cam = _clone_and_map()
        corners_px, _, aspect = compute_screen_corners_px(cm, cm_cam, map_m[s.GetName()], W, H)

        wht_m = _make_standard_emissive_mat(cm, "_RIF_MSK_W", c4d.Vector(1, 1, 1))
        blk_m = _make_standard_emissive_mat(cm, "_RIF_MSK_B", c4d.Vector(0, 0, 0))
        target_name = s.GetName()
        for op in iter_objects(cm.GetFirstObject()):
            if _is_light(op):
                _set_light_energy(op, False)
            elif op.GetName() == target_name:
                _assign_single_mat(op, wht_m)
            elif isinstance(op, c4d.PolygonObject):
                _assign_single_mat(op, blk_m)
        for g in glasses:
            cg = map_m.get(g.GetName())
            if cg:
                cg[c4d.ID_BASEOBJECT_VISIBILITY_RENDER] = c4d.MODE_OFF

        mask_rel = f"screen_mask_{idx}.png"
        _render_clone_to_bitmap(cm, W, H, out_png_path=os.path.join(pkg_dir, mask_rel))
        documents.KillDocument(cm)

        tex_path = _extract_screen_texture_path(s)
        def_rel = None
        cw, ch = 1600, int(round(1600 / max(0.2, aspect)))
        if tex_path:
            def_rel = f"default_screen_{idx}.png"
            bmap = bitmaps.BaseBitmap()
            if bmap.InitWith(tex_path)[0] == c4d.IMAGERESULT_OK:
                cw, ch = bmap.GetSize()
                bmap.Save(os.path.join(pkg_dir, def_rel), FORMAT_PNG, None, c4d.SAVEBIT_NONE)

        screens_manifest.append({
            "index": idx,
            "id": f"screen_{idx}",
            "label": get_screen_label(s),
            "owner_name": s.GetName(),
            "canvas_width": int(cw),
            "canvas_height": int(ch),
            "corners_px": corners_px,
            "mask_file": mask_rel,
            "default_image": def_rel,
        })

    r_u8 = max(0, min(255, int(round(default_accent_rgb[0] * 255))))
    g_u8 = max(0, min(255, int(round(default_accent_rgb[1] * 255))))
    b_u8 = max(0, min(255, int(round(default_accent_rgb[2] * 255))))
    def_hex = f"#{r_u8:02X}{g_u8:02X}{b_u8:02X}"

    manifest = {
        "schema": "rifbar-mockup/1.1",
        "scene_name": doc_name,
        "slug": slug,
        "width": W,
        "height": H,
        "resolution_scale": resolution_scale,
        "default_accent_hex": def_hex,
        "passes": {
            "preview": "preview.png",
            "base_neutral": "base_neutral.png",
            "accent_pass": "accent_pass.png",
            "glass_reflection": "glass_reflection.png",
        },
        "passes_linear_exr": {
            "base_neutral": "base_neutral.exr",
            "accent_pass": "accent_pass.exr",
            "glass_reflection": "glass_reflection.exr",
        },
        "ae_script": "build_ae_mockup.jsx",
        "screens": screens_manifest,
    }
    with open(os.path.join(pkg_dir, "mockup.json"), "w", encoding="utf-8") as fw:
        json.dump(manifest, fw, indent=2, ensure_ascii=False)

    # Write After Effects script, Photoshop Master PSD & Collection index
    psd_ae_writer.write_ae_script(pkg_dir, manifest)
    psd_ae_writer.update_collection_manifest(out_base_dir)
    root_dir = os.path.dirname(out_base_dir)
    if os.path.basename(out_base_dir).lower() == "mockup_packages" and root_dir:
        psd_dir = os.path.join(root_dir, "Mockups_PSD")
    else:
        psd_dir = os.path.join(out_base_dir, "Mockups_PSD")
    psd_ae_writer.build_psd_from_package(pkg_dir, os.path.join(psd_dir, f"{slug}.psd"))

    return pkg_dir, manifest
