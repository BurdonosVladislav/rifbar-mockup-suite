# Pure-Python Mockup Package Writer for Cinema 4D 2026 / 2027 (Zero external deps)
# Generates: mockup.json, collection.json, build_ae_mockup.jsx, and layered Master .psd

import os
import json
import math
import struct
import zlib


def load_png_rgb_u8(path):
    """Minimal pure-Python 8-bit/16-bit RGB/RGBA/Grayscale PNG reader -> (W, H, bytearray RGB)."""
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            raise RuntimeError(f"Not a PNG file: {path}")
        width = height = bit_depth = color_type = 0
        idat_chunks = []
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            length, ctype = struct.unpack(">I4s", hdr)
            data = f.read(length)
            f.read(4)  # CRC
            if ctype == b"IHDR":
                width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", data)
                if interlace != 0:
                    raise RuntimeError(f"Interlaced PNG unsupported in pure reader: {path}")
            elif ctype == b"IDAT":
                idat_chunks.append(data)
            elif ctype == b"IEND":
                break

    raw = zlib.decompress(b"".join(idat_chunks))
    chans_map = {0: 1, 2: 3, 4: 2, 6: 4}
    if color_type not in chans_map:
        raise RuntimeError(f"Unsupported PNG color_type={color_type}: {path}")
    chans = chans_map[color_type]
    bps = 2 if bit_depth == 16 else 1
    bpp = chans * bps
    stride = width * bpp

    recon = bytearray(height * stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        pos += 1
        row_start = y * stride
        prev_start = (y - 1) * stride
        for x in range(stride):
            v = raw[pos + x]
            a = recon[row_start + x - bpp] if x >= bpp else 0
            b = recon[prev_start + x] if y > 0 else 0
            c = recon[prev_start + x - bpp] if (y > 0 and x >= bpp) else 0
            if ftype == 0:
                val = v
            elif ftype == 1:
                val = (v + a) & 0xFF
            elif ftype == 2:
                val = (v + b) & 0xFF
            elif ftype == 3:
                val = (v + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                val = (v + pr) & 0xFF
            else:
                raise RuntimeError(f"Unknown PNG filter {ftype}")
            recon[row_start + x] = val
        pos += stride

    rgb = bytearray(width * height * 3)
    out_i = 0
    for y in range(height):
        row = y * stride
        for x in range(width):
            px_i = row + x * bpp
            if chans == 1 or chans == 2:
                g = recon[px_i]
                rgb[out_i] = g
                rgb[out_i + 1] = g
                rgb[out_i + 2] = g
            else:
                rgb[out_i] = recon[px_i]
                rgb[out_i + 1] = recon[px_i + bps]
                rgb[out_i + 2] = recon[px_i + 2 * bps]
            out_i += 3
    return width, height, rgb


def packbits_row(row_bytes):
    n = len(row_bytes)
    out = bytearray()
    i = 0
    while i < n:
        run_len = 1
        while i + run_len < n and run_len < 128 and row_bytes[i + run_len] == row_bytes[i]:
            run_len += 1
        if run_len >= 3:
            out.append((257 - run_len) & 0xFF)
            out.append(row_bytes[i])
            i += run_len
        else:
            lit_start = i
            lit_len = 0
            while i < n and lit_len < 128:
                if i + 2 < n and row_bytes[i] == row_bytes[i + 1] == row_bytes[i + 2]:
                    break
                i += 1
                lit_len += 1
            out.append(lit_len - 1)
            out.extend(row_bytes[lit_start:lit_start + lit_len])
    return bytes(out)


def encode_plane_rle(plane_bytes, w, h):
    cache = {}
    counts = []
    packed = []
    for y in range(h):
        rb = bytes(plane_bytes[y * w:(y + 1) * w])
        pr = cache.get(rb)
        if pr is None:
            pr = packbits_row(rb)
            cache[rb] = pr
        packed.append(pr)
        counts.append(len(pr))
    return struct.pack(">H", 1) + struct.pack(f">{h}H", *counts) + b"".join(packed)


def split_rgb_planes(rgb_bytes, w, h):
    n = w * h
    r = bytearray(n)
    g = bytearray(n)
    b = bytearray(n)
    for i in range(n):
        j = i * 3
        r[i] = rgb_bytes[j]
        g[i] = rgb_bytes[j + 1]
        b[i] = rgb_bytes[j + 2]
    return r, g, b


def solve_homography(src_pts, dst_pts):
    # Pure Python Gaussian elimination 8x8
    n = 8
    M = []
    for (x, y), (u, v) in zip(src_pts, dst_pts):
        M.append([float(x), float(y), 1.0, 0.0, 0.0, 0.0, -u * x, -u * y, float(u)])
        M.append([0.0, 0.0, 0.0, float(x), float(y), 1.0, -v * x, -v * y, float(v)])
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        diag = M[col][col]
        for c in range(col, n + 1):
            M[col][c] /= diag
        for r in range(n):
            if r == col:
                continue
            f = M[r][col]
            if f != 0.0:
                for c in range(col, n + 1):
                    M[r][c] -= f * M[col][c]
    c = [M[i][n] for i in range(n)]
    return [[c[0], c[1], c[2]], [c[3], c[4], c[5]], [c[6], c[7], 1.0]]


def warp_rgb_to_quad(src_rgb, sw, sh, corners_px, out_w, out_h):
    src_pts = [(0.0, 0.0), (float(sw), 0.0), (float(sw), float(sh)), (0.0, float(sh))]
    dst_pts = [(float(p[0]), float(p[1])) for p in corners_px]
    H_inv = solve_homography(dst_pts, src_pts)
    h00, h01, h02 = H_inv[0]
    h10, h11, h12 = H_inv[1]
    h20, h21, h22 = H_inv[2]

    xs = [p[0] for p in dst_pts]
    ys = [p[1] for p in dst_pts]
    x0 = max(0, int(math.floor(min(xs))) - 4)
    x1 = min(out_w, int(math.ceil(max(xs))) + 4)
    y0 = max(0, int(math.floor(min(ys))) - 4)
    y1 = min(out_h, int(math.ceil(max(ys))) + 4)

    n = out_w * out_h
    pr = bytearray(n)
    pg = bytearray(n)
    pb = bytearray(n)
    pa = bytearray(n)

    for y in range(y0, y1):
        gy = y + 0.5
        row_off = y * out_w
        for x in range(x0, x1):
            gx = x + 0.5
            den = h20 * gx + h21 * gy + h22
            if abs(den) < 1e-12:
                den = 1e-12
            su = (h00 * gx + h01 * gy + h02) / den - 0.5
            sv = (h10 * gx + h11 * gy + h12) / den - 0.5
            if -3.0 <= su <= sw + 2.0 and -3.0 <= sv <= sh + 2.0:
                suc = 0.0 if su < 0.0 else (float(sw - 1) if su > sw - 1 else su)
                svc = 0.0 if sv < 0.0 else (float(sh - 1) if sv > sh - 1 else sv)
                u0 = int(suc)
                v0 = int(svc)
                u1 = u0 + 1 if u0 + 1 < sw else u0
                v1 = v0 + 1 if v0 + 1 < sh else v0
                fu = suc - u0
                fv = svc - v0
                w00 = (1.0 - fu) * (1.0 - fv)
                w01 = fu * (1.0 - fv)
                w10 = (1.0 - fu) * fv
                w11 = fu * fv
                i00 = (v0 * sw + u0) * 3
                i01 = (v0 * sw + u1) * 3
                i10 = (v1 * sw + u0) * 3
                i11 = (v1 * sw + u1) * 3
                idx = row_off + x
                pr[idx] = int(round(src_rgb[i00] * w00 + src_rgb[i01] * w01 + src_rgb[i10] * w10 + src_rgb[i11] * w11))
                pg[idx] = int(round(src_rgb[i00 + 1] * w00 + src_rgb[i01 + 1] * w01 + src_rgb[i10 + 1] * w10 + src_rgb[i11 + 1] * w11))
                pb[idx] = int(round(src_rgb[i00 + 2] * w00 + src_rgb[i01 + 2] * w01 + src_rgb[i10 + 2] * w10 + src_rgb[i11 + 2] * w11))
                pa[idx] = 255
    return pr, pg, pb, pa


def _build_layer_record(layer):
    name = layer["name"]
    rect = layer["rect"]
    channels = layer["channels"]
    blend = layer.get("blend", b"norm")
    opacity = layer.get("opacity", 255)
    clipping = layer.get("clipping", 0)
    flags = layer.get("flags", 0x00)
    mask_data = layer.get("mask_data", b"")
    lsct = layer.get("lsct", None)

    rec = bytearray()
    rec.extend(struct.pack(">4i", *rect))
    rec.extend(struct.pack(">H", len(channels)))
    chan_blob = bytearray()
    for ch_id, ch_bytes in channels:
        rec.extend(struct.pack(">hI", ch_id, len(ch_bytes)))
        chan_blob.extend(ch_bytes)

    rec.extend(b"8BIM")
    rec.extend(blend)
    rec.extend(struct.pack(">BBBB", opacity, clipping, flags, 0))

    extra = bytearray()
    if mask_data:
        extra.extend(struct.pack(">I", len(mask_data)))
        extra.extend(mask_data)
    else:
        extra.extend(struct.pack(">I", 0))
    extra.extend(struct.pack(">I", 0))

    ascii_name = name.encode("latin-1", errors="replace")[:255]
    pascal = bytes([len(ascii_name)]) + ascii_name
    pad_len = (4 - (len(pascal) % 4)) % 4
    extra.extend(pascal + (b"\x00" * pad_len))

    u16 = name.encode("utf-16-be")
    luni_body = struct.pack(">I", len(name)) + u16
    if len(luni_body) % 4 != 0:
        luni_body += b"\x00" * (4 - (len(luni_body) % 4))
    extra.extend(b"8BIMluni" + struct.pack(">I", len(luni_body)) + luni_body)

    if lsct is not None:
        extra.extend(b"8BIMlsct" + struct.pack(">I", len(lsct)) + lsct)

    rec.extend(struct.pack(">I", len(extra)))
    rec.extend(extra)
    return bytes(rec), bytes(chan_blob)


def build_psd_from_package(pkg_dir, out_psd_path):
    with open(os.path.join(pkg_dir, "mockup.json"), "r", encoding="utf-8") as fr:
        mf = json.load(fr)

    W, H = int(mf["width"]), int(mf["height"])
    passes = mf["passes"]
    _, _, base_rgb = load_png_rgb_u8(os.path.join(pkg_dir, passes["base_neutral"]))
    _, _, acc_rgb = load_png_rgb_u8(os.path.join(pkg_dir, passes["accent_pass"]))
    _, _, gls_rgb = load_png_rgb_u8(os.path.join(pkg_dir, passes["glass_reflection"]))

    hex_s = mf.get("default_accent_hex", "#FF2107").lstrip("#")
    r0, g0, b0 = int(hex_s[0:2], 16), int(hex_s[2:4], 16), int(hex_s[4:6], 16)

    n = W * H
    opaque_a = b"\xff" * n
    opaque_a_rle = encode_plane_rle(opaque_a, W, H)
    empty_4 = [(-1, b"\x00\x00"), (0, b"\x00\x00"), (1, b"\x00\x00"), (2, b"\x00\x00")]

    base_r, base_g, base_b = split_rgb_planes(base_rgb, W, H)
    acc_r, acc_g, acc_b = split_rgb_planes(acc_rgb, W, H)
    gls_r, gls_g, gls_b = split_rgb_planes(gls_rgb, W, H)

    sol_r = encode_plane_rle(bytes([r0]) * n, W, H)
    sol_g = encode_plane_rle(bytes([g0]) * n, W, H)
    sol_b = encode_plane_rle(bytes([b0]) * n, W, H)
    sol_chans = [(-1, opaque_a_rle), (0, sol_r), (1, sol_g), (2, sol_b)]

    acc_chans = [
        (-1, opaque_a_rle),
        (0, encode_plane_rle(acc_r, W, H)),
        (1, encode_plane_rle(acc_g, W, H)),
        (2, encode_plane_rle(acc_b, W, H)),
    ]

    # Hot core levels 135..255 gamma 0.78
    inv_gamma = 1.0 / 0.78
    lut = [int(round((((max(0, v - 135) / 120.0)) ** inv_gamma) * 255.0)) for v in range(256)]
    core_r = bytes(lut[x] for x in acc_r)
    core_g = bytes(lut[x] for x in acc_g)
    core_b = bytes(lut[x] for x in acc_b)
    core_chans = [
        (-1, opaque_a_rle),
        (0, encode_plane_rle(core_r, W, H)),
        (1, encode_plane_rle(core_g, W, H)),
        (2, encode_plane_rle(core_b, W, H)),
    ]

    slug = mf["slug"]
    layers = [
        {"name": f"RIFBAR_META_{slug}", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 0, "clipping": 0, "flags": 0x02},
        {"name": "RIFBAR_BASE_NEUTRAL", "rect": (0, 0, H, W), "channels": [(-1, opaque_a_rle), (0, encode_plane_rle(base_r, W, H)), (1, encode_plane_rle(base_g, W, H)), (2, encode_plane_rle(base_b, W, H))], "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x00},
        {"name": "</Layer group>", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I", 3)},
        {"name": "RIFBAR_ACCENT_PASS", "rect": (0, 0, H, W), "channels": acc_chans, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x00},
        {"name": "RIFBAR_ACCENT_COLOR", "rect": (0, 0, H, W), "channels": sol_chans, "blend": b"mul ", "opacity": 255, "clipping": 1, "flags": 0x00},
        {"name": "RIFBAR_ACCENT_CORE", "rect": (0, 0, H, W), "channels": core_chans, "blend": b"scrn", "opacity": 61, "clipping": 1, "flags": 0x00},
        {"name": "RIFBAR_ACCENT_GROUP", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"scrn", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I4s4s", 1, b"8BIM", b"scrn")},
        {"name": "</Layer group>", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I", 3)},
    ]

    # Simple float composite for PSD thumbnail/merged preview
    mr = [0.0] * n
    mg = [0.0] * n
    mb = [0.0] * n
    col_r, col_g, col_b = r0 / 255.0, g0 / 255.0, b0 / 255.0
    for i in range(n):
        ar = min(1.0, (acc_r[i] / 255.0) * col_r + (core_r[i] / 255.0) * (61.0 / 255.0))
        ag = min(1.0, (acc_g[i] / 255.0) * col_g + (core_g[i] / 255.0) * (61.0 / 255.0))
        ab = min(1.0, (acc_b[i] / 255.0) * col_b + (core_b[i] / 255.0) * (61.0 / 255.0))
        mr[i] = 1.0 - (1.0 - base_r[i] / 255.0) * (1.0 - ar)
        mg[i] = 1.0 - (1.0 - base_g[i] / 255.0) * (1.0 - ag)
        mb[i] = 1.0 - (1.0 - base_b[i] / 255.0) * (1.0 - ab)

    for s_idx, sc in enumerate(mf["screens"]):
        _, _, mask_rgb = load_png_rgb_u8(os.path.join(pkg_dir, sc["mask_file"]))
        mask_u8 = bytearray(n)
        for i in range(n):
            lum = (0.2126 * mask_rgb[3 * i] + 0.7152 * mask_rgb[3 * i + 1] + 0.0722 * mask_rgb[3 * i + 2]) / 255.0
            c = max(0.0, min(1.0, (lum - (20.0 / 255.0)) / (230.0 / 255.0)))
            mask_u8[i] = int(round(c * 255.0))

        def_rel = sc.get("default_image")
        if def_rel and os.path.isfile(os.path.join(pkg_dir, def_rel)):
            sw, sh, def_rgb = load_png_rgb_u8(os.path.join(pkg_dir, def_rel))
        else:
            sw, sh, def_rgb = 64, 64, bytearray([20] * (64 * 64 * 3))
        sr, sg, sb, sa = warp_rgb_to_quad(def_rgb, sw, sh, sc["corners_px"], W, H)

        layers.append({"name": "</Layer group>", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I", 3)})
        layers.append({"name": f"RIFBAR_SCREEN_DEFAULT_{s_idx}", "rect": (0, 0, H, W), "channels": [(-1, encode_plane_rle(sa, W, H)), (0, encode_plane_rle(sr, W, H)), (1, encode_plane_rle(sg, W, H)), (2, encode_plane_rle(sb, W, H))], "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x00})
        layers.append({"name": f"RIFBAR_SCREEN_SLOT_{s_idx}", "rect": (0, 0, 0, 0), "channels": list(empty_4) + [(-2, encode_plane_rle(mask_u8, W, H))], "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "mask_data": struct.pack(">iiiiBBH", 0, 0, H, W, 0, 0, 0), "lsct": struct.pack(">I4s4s", 1, b"8BIM", b"pass")})

        for i in range(n):
            eff = (sa[i] / 255.0) * (mask_u8[i] / 255.0)
            if eff > 0.0:
                mr[i] = mr[i] * (1.0 - eff) + (sr[i] / 255.0) * eff
                mg[i] = mg[i] * (1.0 - eff) + (sg[i] / 255.0) * eff
                mb[i] = mb[i] * (1.0 - eff) + (sb[i] / 255.0) * eff

    layers.extend([
        {"name": "RIFBAR_SCREENS_ROOT", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I4s4s", 1, b"8BIM", b"pass")},
        {"name": "</Layer group>", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I", 3)},
        {"name": "RIFBAR_GLASS_REFL", "rect": (0, 0, H, W), "channels": [(-1, opaque_a_rle), (0, encode_plane_rle(gls_r, W, H)), (1, encode_plane_rle(gls_g, W, H)), (2, encode_plane_rle(gls_b, W, H))], "blend": b"scrn", "opacity": 217, "clipping": 0, "flags": 0x00},
        {"name": "</Layer group>", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I", 3)},
        {"name": "RIFBAR_BLEED_PASS", "rect": (0, 0, H, W), "channels": acc_chans, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x00},
        {"name": "RIFBAR_BLEED_COLOR", "rect": (0, 0, H, W), "channels": sol_chans, "blend": b"mul ", "opacity": 255, "clipping": 1, "flags": 0x00},
        {"name": "RIFBAR_SCREEN_ACCENT_BLEED", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"scrn", "opacity": 41, "clipping": 0, "flags": 0x1A, "lsct": struct.pack(">I4s4s", 2, b"8BIM", b"scrn")},
        {"name": "RIFBAR_GLASS_GROUP", "rect": (0, 0, 0, 0), "channels": empty_4, "blend": b"norm", "opacity": 255, "clipping": 0, "flags": 0x18, "lsct": struct.pack(">I4s4s", 1, b"8BIM", b"pass")},
    ])

    gop = 217.0 / 255.0
    mr_u8 = bytes(min(255, max(0, int(round((1.0 - (1.0 - mr[i]) * (1.0 - (gls_r[i] / 255.0) * gop)) * 255.0)))) for i in range(n))
    mg_u8 = bytes(min(255, max(0, int(round((1.0 - (1.0 - mg[i]) * (1.0 - (gls_g[i] / 255.0) * gop)) * 255.0)))) for i in range(n))
    mb_u8 = bytes(min(255, max(0, int(round((1.0 - (1.0 - mb[i]) * (1.0 - (gls_b[i] / 255.0) * gop)) * 255.0)))) for i in range(n))

    recs = bytearray()
    chans = bytearray()
    for lyr in layers:
        r_b, c_b = _build_layer_record(lyr)
        recs.extend(r_b)
        chans.extend(c_b)

    libody = bytearray(struct.pack(">h", len(layers))) + recs + chans
    if len(libody) % 4 != 0:
        libody.extend(b"\x00" * (4 - (len(libody) % 4)))
    lam = bytearray(struct.pack(">I", len(libody))) + libody + struct.pack(">I", 0)

    os.makedirs(os.path.dirname(out_psd_path), exist_ok=True)
    with open(out_psd_path, "wb") as fw:
        fw.write(b"8BPS")
        fw.write(struct.pack(">H6sHIIHH", 1, b"\x00" * 6, 3, H, W, 8, 3))
        fw.write(struct.pack(">II", 0, 0))
        fw.write(struct.pack(">I", len(lam)))
        fw.write(lam)

        # Merged composite RLE
        counts = []
        chunks = []
        for plane in (mr_u8, mg_u8, mb_u8):
            for y in range(H):
                pr = packbits_row(plane[y * W:(y + 1) * W])
                chunks.append(pr)
                counts.append(len(pr))
        fw.write(struct.pack(">H", 1))
        fw.write(struct.pack(f">{3 * H}H", *counts))
        fw.write(b"".join(chunks))


def write_ae_script(pkg_dir, manifest):
    manifest_json = json.dumps(manifest, indent=2, ensure_ascii=False)
    ae_jsx = f'''// RIFBAR Mockup Studio — Auto-Generated After Effects Linear 32-bit Builder
(function () {{
    var MF = {manifest_json};
    var pkgFolder = File($.fileName).parent;
    function pkgFile(rel) {{ if (!rel) return null; var f = new File(pkgFolder.fsName + "/" + rel); return f.exists ? f : null; }}
    function hexToNormRGB(hexStr) {{
        var h = String(hexStr || "#FF2107").replace("#", "");
        if (h.length === 3) h = h[0]+h[0]+h[1]+h[1]+h[2]+h[2];
        return [parseInt(h.substring(0,2),16)/255.0, parseInt(h.substring(2,4),16)/255.0, parseInt(h.substring(4,6),16)/255.0];
    }}
    function importAsset(fileObj, tgt) {{ if (!fileObj) return null; var it = app.project.importFile(new ImportOptions(fileObj)); it.parentFolder = tgt; return it; }}
    if (!app.project) app.newProject();
    app.beginUndoGroup("RIFBAR Build: " + MF.slug);
    app.project.bitsPerChannel = 32;
    try {{ app.project.workingSpace = "sRGB IEC61966-2.1"; app.project.linearizeWorkingSpace = true; }} catch (e) {{}}
    var rootF = app.project.items.addFolder("RIFBAR · " + MF.slug);
    var srcF = app.project.items.addFolder("01_Passes_EXR_PNG"); srcF.parentFolder = rootF;
    var scrF = app.project.items.addFolder("02_Screens"); scrF.parentFolder = rootF;
    var W = MF.width, H = MF.height, DUR = 10.0, FPS = 30.0, CTRL_NAME = "CONTROL · RIFBAR STUDIO";
    var exrP = MF.passes_linear_exr || {{}}, pngP = MF.passes || {{}};
    var baseIt = importAsset(pkgFile(exrP.base_neutral) || pkgFile(pngP.base_neutral), srcF);
    var accIt  = importAsset(pkgFile(exrP.accent_pass)  || pkgFile(pngP.accent_pass), srcF);
    var glsIt  = importAsset(pkgFile(exrP.glass_reflection) || pkgFile(pngP.glass_reflection), srcF);
    var lightComp = app.project.items.addComp("[3D_LINEAR_LIGHTING]", W, H, 1.0, DUR, FPS);
    lightComp.parentFolder = rootF;
    if (baseIt) {{ var bL = lightComp.layers.add(baseIt, DUR); bL.name = "RIFBAR_BASE_NEUTRAL"; }}
    if (accIt) {{
        var aL = lightComp.layers.add(accIt, DUR); aL.name = "RIFBAR_ACCENT_PASS"; aL.blendingMode = BlendingMode.ADD;
        var tintFx = aL.property("ADBE Effect Group").addProperty("ADBE Tint");
        tintFx.property("ADBE Tint-0001").setValue([0,0,0,1]);
        tintFx.property("ADBE Tint-0002").expression = 'comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Accent Color")("ADBE Color Control-0001")';
        aL.opacity.expression = 'clamp(comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Accent Intensity %")("ADBE Slider Control-0001"), 0, 400)';
    }}
    var toneAdj = lightComp.layers.addSolid([1,1,1], "TONEMAP_AND_BLACK_FLOOR", W, H, 1.0, DUR);
    toneAdj.adjustmentLayer = true;
    var expFx = toneAdj.property("ADBE Effect Group").addProperty("ADBE Exposure2");
    try {{
        expFx.property("ADBE Exposure2-0004").expression = 'var s = comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Black Floor (Shadow Toe)")("ADBE Slider Control-0001"); -s * 0.0008;';
        expFx.property("ADBE Exposure2-0005").expression = 'var s = comp("' + MF.slug + ' · MASTER").layer("' + CTRL_NAME + '").effect("Black Floor (Shadow Toe)")("ADBE Slider Control-0001"); clamp(1.0 - s * 0.004, 0.75, 1.35);';
    }} catch (e) {{}}
    var masterComp = app.project.items.addComp(MF.slug + " · MASTER", W, H, 1.0, DUR, FPS);
    masterComp.parentFolder = rootF;
    masterComp.layers.add(lightComp, DUR).name = "[3D_LINEAR_LIGHTING]";
    var screens = MF.screens || [];
    for (var i = 0; i < screens.length; i++) {{
        var sc = screens[i], cw = sc.canvas_width || 1200, ch = sc.canvas_height || 1200;
        var scrComp = app.project.items.addComp("SCREEN_" + (i + 1) + " · " + (sc.label || ("Экран " + (i + 1))), cw, ch, 1.0, DUR, FPS);
        scrComp.parentFolder = scrF;
        scrComp.layers.addSolid([0,0,0], "RIFBAR_SCREEN_BG", cw, ch, 1.0, DUR);
        var defIt = importAsset(pkgFile(sc.default_image), scrF);
        if (defIt) {{
            var defL = scrComp.layers.add(defIt, DUR); defL.name = "RIFBAR_PHOTO";
            var cov = Math.max((cw/Math.max(1,defL.width))*100.0, (ch/Math.max(1,defL.height))*100.0);
            defL.transform.scale.setValue([cov, cov]); defL.transform.position.setValue([cw*0.5, ch*0.5]);
        }}
        var compLyr = masterComp.layers.add(scrComp, DUR); compLyr.name = "RIFBAR_SCREEN_SLOT_" + i;
        var cp = compLyr.property("ADBE Effect Group").addProperty("ADBE Corner Pin");
        var c = sc.corners_px; cp.property(1).setValue(c[0]); cp.property(2).setValue(c[1]); cp.property(3).setValue(c[3]); cp.property(4).setValue(c[2]);
        var maskIt = importAsset(pkgFile(sc.mask_file), srcF);
        if (maskIt) {{
            var maskL = masterComp.layers.add(maskIt, DUR); maskL.name = "RIFBAR_SCREEN_MASK_" + i; maskL.enabled = false;
            try {{ compLyr.setTrackMatte(maskL, TrackMatteType.LUMA); }} catch (tm) {{ compLyr.trackMatteType = TrackMatteType.LUMA; }}
        }}
    }}
    if (accIt) {{
        var bL = masterComp.layers.add(accIt, DUR); bL.name = "RIFBAR_SCREEN_ACCENT_BLEED"; bL.blendingMode = BlendingMode.ADD;
        var bt = bL.property("ADBE Effect Group").addProperty("ADBE Tint");
        bt.property("ADBE Tint-0001").setValue([0,0,0,1]);
        bt.property("ADBE Tint-0002").expression = 'thisComp.layer("' + CTRL_NAME + '").effect("Accent Color")("ADBE Color Control-0001")';
        bL.opacity.expression = 'clamp(thisComp.layer("' + CTRL_NAME + '").effect("Glass Accent Bleed %")("ADBE Slider Control-0001"), 0, 100)';
    }}
    if (glsIt) {{
        var gL = masterComp.layers.add(glsIt, DUR); gL.name = "RIFBAR_GLASS_REFL"; gL.blendingMode = BlendingMode.ADD;
        gL.opacity.expression = 'clamp(thisComp.layer("' + CTRL_NAME + '").effect("Glass Reflection %")("ADBE Slider Control-0001"), 0, 200)';
    }}
    var ctrl = masterComp.layers.addNull(DUR); ctrl.name = CTRL_NAME; ctrl.guideLayer = true; ctrl.enabled = false;
    var fx = ctrl.property("ADBE Effect Group");
    var cCol = fx.addProperty("ADBE Color Control"); cCol.name = "Accent Color";
    var rgb = hexToNormRGB(MF.default_accent_hex); cCol.property("ADBE Color Control-0001").setValue([rgb[0], rgb[1], rgb[2], 1.0]);
    var s1 = fx.addProperty("ADBE Slider Control"); s1.name = "Accent Intensity %"; s1.property("ADBE Slider Control-0001").setValue(100);
    var s2 = fx.addProperty("ADBE Slider Control"); s2.name = "Black Floor (Shadow Toe)"; s2.property("ADBE Slider Control-0001").setValue(0);
    var s3 = fx.addProperty("ADBE Slider Control"); s3.name = "Glass Reflection %"; s3.property("ADBE Slider Control-0001").setValue(85);
    var s4 = fx.addProperty("ADBE Slider Control"); s4.name = "Glass Accent Bleed %"; s4.property("ADBE Slider Control-0001").setValue(0);
    masterComp.openInViewer();
    app.endUndoGroup();
}})();
'''
    with open(os.path.join(pkg_dir, "build_ae_mockup.jsx"), "w", encoding="utf-8") as fw:
        fw.write(ae_jsx)


def update_collection_manifest(packages_root):
    entries = []
    if not os.path.isdir(packages_root):
        return
    for name in sorted(os.listdir(packages_root)):
        sub = os.path.join(packages_root, name)
        mfp = os.path.join(sub, "mockup.json")
        if os.path.isdir(sub) and os.path.isfile(mfp):
            try:
                with open(mfp, "r", encoding="utf-8") as fr:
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
    col = {
        "schema": "rifbar-collection/1.0",
        "collection_name": os.path.basename(os.path.dirname(packages_root)) or os.path.basename(packages_root),
        "packages_subdir": os.path.basename(packages_root),
        "psd_subdir": "Mockups_PSD",
        "scenes": entries,
    }
    with open(os.path.join(packages_root, "collection.json"), "w", encoding="utf-8") as fw:
        json.dump(col, fw, indent=2, ensure_ascii=False)
    parent = os.path.dirname(packages_root)
    if parent and os.path.basename(packages_root).lower() == "mockup_packages":
        with open(os.path.join(parent, "collection.json"), "w", encoding="utf-8") as fw:
            json.dump(col, fw, indent=2, ensure_ascii=False)
