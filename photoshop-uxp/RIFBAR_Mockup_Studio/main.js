/* RIFBAR Mockup Studio v1.1.0 — Adobe Photoshop 2026 UXP Controller */
/* global require, window, localStorage, document, Image, atob, btoa */

const { app, core, action, constants, imaging } = require("photoshop");
const { batchPlay } = action;
const uxp = require("uxp");
const fs = uxp.storage.localFileSystem;
const formats = uxp.storage.formats;

const RIFBAR_ROOT = "D:/Работа/RIFBAR/2026_3D_MOCKUPS";

const BUILTIN_SCENES = [
  { slug: "01_MacBook_Hero", shortTitle: "01 · MacBook" },
  { slug: "02_Dual_iPhones_Slate_Fissure", shortTitle: "02 · Разлом" },
  { slug: "03_Dual_iPhones_Stone_Pillars", shortTitle: "03 · Колонны" },
  { slug: "04_iPad_Pro_Floating_Macro", shortTitle: "04 · iPad Pro" },
  { slug: "05_MacBook_iPhone_Duo", shortTitle: "05 · Mac + iPhone" },
];

const SWATCH_COLORS = [
  "#FF2107",
  "#FF7A00",
  "#FFB800",
  "#00D67A",
  "#00C8FF",
  "#0A66FF",
  "#7B2CFF",
  "#FFFFFF",
];

const INTENSITY_MAX = 150;
const SHADOW_MIN = -50;
const SHADOW_MAX = 100;
const ZOOM_MIN = 50;
const ZOOM_MAX = 250;
const MAX_DECODED_EDGE = 2400;

const STORAGE_COLLECTIONS_KEY = "rifbar_collections_v2";
const STORAGE_ACTIVE_COL_KEY = "rifbar_active_collection_v2";

const PLACE_INSIDE = constants.ElementPlacement?.PLACEINSIDE ?? constants.ElementPlacement?.INSIDE;
const PLACE_BEFORE = constants.ElementPlacement?.PLACEBEFORE;

const state = {
  collections: [], // [{ id, name, token, rootEntry, psdDirEntry, pkgDirEntry, items: [...] }]
  activeCollectionId: "builtin_rifbar",
  activeSlug: null,
  activeManifest: null,
  activeSlot: 0,
  docSlotState: {}, // docKey -> { [slotIdx]: { fitMode, zoom, rotSteps90, flipH, flipV, photoName } }
  slotSourceCache: {}, // `${docId}_${slotIdx}` -> { width, height, rgba: Uint8Array, comps: 4, fileName }
  cachedRootEntry: null,
  accent: {
    h: 7,
    s: 97,
    intensity: 100,
    shadowToe: 0,
    r: 255,
    g: 33,
    b: 7,
    hex: "#FF2107",
    bleed: false,
  },
  isRifbarDoc: false,
  modalChain: Promise.resolve(),
  accentQueued: false,
  accentApplying: false,
  zoomQueuedSlot: null,
  zoomApplying: false,
};

// ---------------- DOM & Error Helpers ----------------

const $ = (id) => document.getElementById(id);

function formatErr(err) {
  if (!err) return "Неизвестная ошибка";
  if (typeof err === "string") return err;
  if (err.message) return err.message;
  if (err.errorMessage) return err.errorMessage;
  if (err.result && err.result.message) return err.result.message;
  try {
    return JSON.stringify(err);
  } catch (e) {
    return String(err);
  }
}

function checkPlay(results, label) {
  if (!Array.isArray(results)) return results;
  for (const r of results) {
    if (r && r._obj === "error") {
      throw new Error(`${label || "Photoshop"}: ${r.message || r.result || "batchPlay error"}`);
    }
  }
  return results;
}

async function playChecked(descs, label) {
  const res = await batchPlay(descs, {});
  return checkPlay(res, label);
}

function setStatus(text, isError = false) {
  const bar = $("statusBar");
  if (!bar) return;
  bar.textContent = text;
  bar.style.color = isError ? "#FF453A" : "#8E8E93";
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function bindButton(el, onClickAsync) {
  if (!el) return;
  el.addEventListener("pointerdown", () => el.classList.add("is-pressed"));
  const clearPress = () => el.classList.remove("is-pressed");
  el.addEventListener("pointerup", clearPress);
  el.addEventListener("pointercancel", clearPress);
  el.addEventListener("pointerleave", clearPress);

  const trigger = async (e) => {
    if (e) e.stopPropagation();
    el.classList.add("is-busy");
    try {
      await onClickAsync(e);
      el.classList.add("is-done");
      setTimeout(() => el.classList.remove("is-done"), 360);
    } finally {
      el.classList.remove("is-busy");
    }
  };

  el.addEventListener("click", trigger);
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      trigger(e);
    }
  });
}

// ---------------- Robust File & Path Helpers ----------------

async function resolveCachedRoot() {
  if (state.cachedRootEntry) return state.cachedRootEntry;
  try {
    const tok = localStorage.getItem("rifbar_root_token");
    if (tok) {
      const entry = await fs.getEntryForPersistentToken(tok);
      if (entry && entry.isFolder) {
        state.cachedRootEntry = entry;
        return entry;
      }
    }
  } catch (e) {}
  return null;
}

async function getEntryAtPath(winPath) {
  const norm = winPath.replace(/\\/g, "/").replace(/^\/+/, "");
  const candidates = ["file:///" + norm, encodeURI("file:///" + norm), "file:/" + norm];
  for (const url of candidates) {
    try {
      const e = await fs.getEntryWithUrl(url);
      if (e) return e;
    } catch (err) {}
  }

  const rootPrefix = RIFBAR_ROOT.replace(/\\/g, "/").replace(/\/+$/, "") + "/";
  if (norm.toLowerCase().startsWith(rootPrefix.toLowerCase())) {
    const rel = norm.slice(rootPrefix.length);
    const rootEntry = await resolveCachedRoot();
    if (rootEntry) {
      const parts = rel.split("/").filter(Boolean);
      let cur = rootEntry;
      try {
        for (const p of parts) {
          cur = await cur.getEntry(p);
        }
        return cur;
      } catch (e) {}
    }
  }
  return null;
}

async function safeGetSubEntry(folderEntry, name) {
  if (!folderEntry || !folderEntry.isFolder || !name) return null;
  try {
    return await folderEntry.getEntry(name);
  } catch (e) {
    return null;
  }
}

async function readJsonSafe(fileEntry) {
  if (!fileEntry || fileEntry.isFolder) return null;
  try {
    const raw = await fileEntry.read({ format: formats.utf8 });
    return JSON.parse(raw);
  } catch (e) {
    return null;
  }
}

function arrayBufferToBase64(buf) {
  const bytes = new Uint8Array(buf);
  const chunk = 0x8000;
  let bin = "";
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

// ---------------- Color Math ----------------

function hsvToRgb(hDeg, s01, v01 = 1.0) {
  const h = ((hDeg % 360) + 360) % 360;
  const c = v01 * s01;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = v01 - c;
  let r1 = 0, g1 = 0, b1 = 0;
  if (h < 60) { r1 = c; g1 = x; }
  else if (h < 120) { r1 = x; g1 = c; }
  else if (h < 180) { g1 = c; b1 = x; }
  else if (h < 240) { g1 = x; b1 = c; }
  else if (h < 300) { r1 = x; b1 = c; }
  else { r1 = c; b1 = x; }
  return {
    r: Math.round((r1 + m) * 255),
    g: Math.round((g1 + m) * 255),
    b: Math.round((b1 + m) * 255),
  };
}

function rgbToHsv(r255, g255, b255) {
  const r = clamp(r255, 0, 255) / 255;
  const g = clamp(g255, 0, 255) / 255;
  const b = clamp(b255, 0, 255) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  let h = 0;
  if (d > 1e-5) {
    if (max === r) h = 60 * (((g - b) / d) % 6);
    else if (max === g) h = 60 * ((b - r) / d + 2);
    else h = 60 * ((r - g) / d + 4);
  }
  if (h < 0) h += 360;
  const s = max === 0 ? 0 : d / max;
  return { h: Math.round(h), s: Math.round(s * 100), v: Math.round(max * 100) };
}

function rgbToHex(r, g, b) {
  const hex2 = (n) => clamp(Math.round(n), 0, 255).toString(16).padStart(2, "0").toUpperCase();
  return `#${hex2(r)}${hex2(g)}${hex2(b)}`;
}

function parseHex(hexStr) {
  let clean = String(hexStr || "").trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(clean)) {
    clean = clean[0] + clean[0] + clean[1] + clean[1] + clean[2] + clean[2];
  }
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return null;
  return {
    r: parseInt(clean.slice(0, 2), 16),
    g: parseInt(clean.slice(2, 4), 16),
    b: parseInt(clean.slice(4, 6), 16),
    hex: `#${clean.toUpperCase()}`,
  };
}

// ---------------- Serialized Modal Queue ----------------

function runModal(commandName, fn) {
  const task = state.modalChain.then(() =>
    core.executeAsModal(fn, { commandName })
  );
  state.modalChain = task.catch(() => {});
  return task;
}

// ---------------- Layer Lookup Helpers ----------------

function findLayerRecursive(container, name) {
  if (!container || !container.layers) return null;
  for (const lyr of container.layers) {
    if (lyr.name === name) return lyr;
    if (lyr.layers && lyr.layers.length) {
      const hit = findLayerRecursive(lyr, name);
      if (hit) return hit;
    }
  }
  return null;
}

function findLayerPrefixRecursive(container, prefix) {
  if (!container || !container.layers) return null;
  for (const lyr of container.layers) {
    if (lyr.name && lyr.name.startsWith(prefix)) return lyr;
    if (lyr.layers && lyr.layers.length) {
      const hit = findLayerPrefixRecursive(lyr, prefix);
      if (hit) return hit;
    }
  }
  return null;
}

function findLayerById(container, id) {
  if (!container || !container.layers) return null;
  for (const lyr of container.layers) {
    if (lyr.id === id) return lyr;
    if (lyr.layers && lyr.layers.length) {
      const hit = findLayerById(lyr, id);
      if (hit) return hit;
    }
  }
  return null;
}

function isSolidFillLayer(layer) {
  if (!layer) return false;
  const k = String(layer.kind || "").toLowerCase();
  return k === "solidcolor" || k === "solidfill" || layer.kind === constants.LayerKind?.SOLIDFILL;
}

async function selectLayerById(layerId) {
  await playChecked(
    [
      {
        _obj: "select",
        _target: [{ _ref: "layer", _id: layerId }],
        makeVisible: false,
      },
    ],
    "selectLayer"
  );
}

// ---------------- Universal Collection Discovery ----------------

function getBundledManifest(slug) {
  return window.RIFBAR_SCENES_DATA?.scenes?.[slug] || null;
}

function renderSkeletonSceneStrip(count = 4) {
  const strip = $("sceneStrip");
  if (!strip) return;
  strip.innerHTML = "";
  for (let i = 0; i < count; i++) {
    const item = document.createElement("div");
    item.className = "scene-item is-skeleton";
    const tw = document.createElement("div");
    tw.className = "scene-thumb-wrap is-loading";
    const sh = document.createElement("div");
    sh.className = "skeleton-shimmer";
    tw.appendChild(sh);
    const nm = document.createElement("div");
    nm.className = "scene-name-skeleton";
    item.appendChild(tw);
    item.appendChild(nm);
    strip.appendChild(item);
  }
}

async function scanCollectionFolder(folderEntry, colId, fallbackName) {
  if (!folderEntry || !folderEntry.isFolder) return null;

  let pkgDirEntry = await safeGetSubEntry(folderEntry, "Mockup_Packages");
  let psdDirEntry = await safeGetSubEntry(folderEntry, "Mockups_PSD");
  const singleJson = await safeGetSubEntry(folderEntry, "mockup.json");
  const rootColJson = await safeGetSubEntry(folderEntry, "collection.json");

  if (!pkgDirEntry && rootColJson) {
    pkgDirEntry = folderEntry;
  }

  let colName = fallbackName || folderEntry.name || "Коллекция";
  const itemsBySlug = new Map();

  if (singleJson) {
    const mf = await readJsonSafe(singleJson);
    if (mf && mf.slug) {
      colName = mf.short_title || mf.slug;
      itemsBySlug.set(mf.slug, {
        slug: mf.slug,
        shortTitle: mf.short_title || mf.slug,
        manifest: mf,
        jsonEntry: singleJson,
        pkgDirEntry: folderEntry,
        psdEntry: await safeGetSubEntry(folderEntry, `${mf.slug}.psd`),
        previewEntry: await safeGetSubEntry(folderEntry, mf.preview || "preview.png"),
        thumbUri: mf.thumb_data_uri || "",
      });
    }
  } else {
    const scanPackagesFrom = pkgDirEntry || folderEntry;
    const colManifest = await readJsonSafe(await safeGetSubEntry(scanPackagesFrom, "collection.json"));
    if (colManifest && colManifest.collection_name) {
      colName = colManifest.collection_name;
    }

    let entries = [];
    try {
      entries = await scanPackagesFrom.getEntries();
    } catch (e) {}

    for (const ent of entries) {
      if (ent.isFolder) {
        const mfEntry = await safeGetSubEntry(ent, "mockup.json");
        if (mfEntry) {
          const mf = await readJsonSafe(mfEntry);
          if (mf && (mf.slug || ent.name)) {
            const slug = mf.slug || ent.name;
            const psdFromPsdDir = psdDirEntry ? await safeGetSubEntry(psdDirEntry, `${slug}.psd`) : null;
            const psdDirect = await safeGetSubEntry(folderEntry, `${slug}.psd`);
            itemsBySlug.set(slug, {
              slug,
              shortTitle: mf.short_title || slug,
              manifest: mf,
              jsonEntry: mfEntry,
              pkgDirEntry: ent,
              psdEntry: psdFromPsdDir || psdDirect,
              previewEntry: await safeGetSubEntry(ent, mf.preview || "preview.png"),
              thumbUri: mf.thumb_data_uri || "",
            });
          }
        }
      } else if (/\.psd$/i.test(ent.name)) {
        const slug = ent.name.replace(/\.psd$/i, "");
        if (!itemsBySlug.has(slug)) {
          itemsBySlug.set(slug, {
            slug,
            shortTitle: slug,
            manifest: null,
            jsonEntry: null,
            pkgDirEntry: null,
            psdEntry: ent,
            previewEntry: null,
            thumbUri: "",
          });
        }
      }
    }

    if (psdDirEntry) {
      try {
        const psdEntries = await psdDirEntry.getEntries();
        for (const pe of psdEntries) {
          if (!pe.isFolder && /\.psd$/i.test(pe.name)) {
            const slug = pe.name.replace(/\.psd$/i, "");
            if (itemsBySlug.has(slug)) {
              const cur = itemsBySlug.get(slug);
              if (!cur.psdEntry) cur.psdEntry = pe;
            } else {
              itemsBySlug.set(slug, {
                slug,
                shortTitle: slug,
                manifest: null,
                jsonEntry: null,
                pkgDirEntry: null,
                psdEntry: pe,
                previewEntry: null,
                thumbUri: "",
              });
            }
          }
        }
      } catch (e) {}
    }
  }

  const items = Array.from(itemsBySlug.values()).sort((a, b) => a.slug.localeCompare(b.slug));
  return {
    id: colId,
    name: colName,
    rootEntry: folderEntry,
    psdDirEntry,
    pkgDirEntry,
    items,
  };
}

function getSavedCollectionMeta() {
  try {
    const raw = localStorage.getItem(STORAGE_COLLECTIONS_KEY);
    const arr = JSON.parse(raw || "[]");
    return Array.isArray(arr) ? arr : [];
  } catch (e) {
    return [];
  }
}

function saveCollectionMeta(list) {
  try {
    localStorage.setItem(STORAGE_COLLECTIONS_KEY, JSON.stringify(list));
  } catch (e) {}
}

async function initCollections() {
  renderSkeletonSceneStrip(4);
  const cols = [];

  // 1. Default Built-in RIFBAR 2026_3D_MOCKUPS Collection
  let builtinCol = null;
  const rootEntry = (await getEntryAtPath(RIFBAR_ROOT)) || (await resolveCachedRoot());
  if (rootEntry && rootEntry.isFolder) {
    builtinCol = await scanCollectionFolder(rootEntry, "builtin_rifbar", "RIFBAR · 2026_3D_MOCKUPS");
  }
  if (!builtinCol) {
    builtinCol = { id: "builtin_rifbar", name: "RIFBAR · 2026_3D_MOCKUPS", rootEntry: null, psdDirEntry: null, pkgDirEntry: null, items: [] };
  }
  const existingSlugs = new Set(builtinCol.items.map((x) => x.slug));
  for (const bs of BUILTIN_SCENES) {
    if (!existingSlugs.has(bs.slug)) {
      const bmf = getBundledManifest(bs.slug);
      builtinCol.items.push({
        slug: bs.slug,
        shortTitle: bmf?.short_title || bs.shortTitle,
        manifest: bmf,
        jsonEntry: null,
        pkgDirEntry: null,
        psdEntry: null,
        previewEntry: null,
        thumbUri: bmf?.thumb_data_uri || "",
      });
    } else {
      const it = builtinCol.items.find((x) => x.slug === bs.slug);
      if (it && !it.thumbUri) {
        it.thumbUri = getBundledManifest(bs.slug)?.thumb_data_uri || "";
      }
      if (it && !it.manifest) {
        it.manifest = getBundledManifest(bs.slug);
      }
    }
  }
  cols.push(builtinCol);

  // 2. User-added external collections
  const saved = getSavedCollectionMeta();
  for (const meta of saved) {
    try {
      const folder = await fs.getEntryForPersistentToken(meta.token);
      if (folder && folder.isFolder) {
        const scanned = await scanCollectionFolder(folder, meta.id, meta.name);
        if (scanned) {
          scanned.token = meta.token;
          cols.push(scanned);
        }
      }
    } catch (e) {}
  }

  state.collections = cols;
  const savedActive = localStorage.getItem(STORAGE_ACTIVE_COL_KEY);
  if (savedActive && cols.some((c) => c.id === savedActive)) {
    state.activeCollectionId = savedActive;
  } else {
    state.activeCollectionId = cols[0].id;
  }

  renderCollectionDropdown();
  renderSceneStrip();
}

function getActiveCollection() {
  return state.collections.find((c) => c.id === state.activeCollectionId) || state.collections[0] || null;
}

function findCollectionItemBySlug(slug) {
  if (!slug) return null;
  const activeCol = getActiveCollection();
  if (activeCol) {
    const hit = activeCol.items.find((it) => it.slug === slug);
    if (hit) return hit;
  }
  for (const col of state.collections) {
    const hit = col.items.find((it) => it.slug === slug);
    if (hit) return hit;
  }
  return null;
}

function renderCollectionDropdown() {
  const sel = $("collectionSelect");
  if (!sel) return;
  sel.innerHTML = "";
  for (const col of state.collections) {
    const opt = document.createElement("option");
    opt.value = col.id;
    opt.textContent = `${col.name} (${col.items.length})`;
    if (col.id === state.activeCollectionId) opt.selected = true;
    sel.appendChild(opt);
  }
}

async function handleAddCollectionFolder() {
  try {
    const folder = await fs.getFolder();
    if (!folder) return;
    renderSkeletonSceneStrip(4);
    setStatus(`Сканирую ${folder.name}…`);
    const tok = await fs.createPersistentToken(folder);
    const colId = `col_${Date.now()}`;
    const scanned = await scanCollectionFolder(folder, colId, folder.name);
    if (!scanned || !scanned.items.length) {
      renderSceneStrip();
      setStatus("В выбранной папке не найдены mockup.json или PSD сцены", true);
      return;
    }
    scanned.token = tok;

    // Deduplicate by exact folder name if re-adding
    const saved = getSavedCollectionMeta().filter((m) => m.name !== scanned.name);
    saved.push({ id: colId, name: scanned.name, token: tok });
    saveCollectionMeta(saved);

    state.collections = state.collections.filter((c) => c.id === "builtin_rifbar" || c.name !== scanned.name);
    state.collections.push(scanned);
    state.activeCollectionId = colId;
    localStorage.setItem(STORAGE_ACTIVE_COL_KEY, colId);

    renderCollectionDropdown();
    renderSceneStrip();
    setStatus(`Коллекция добавлена: ${scanned.name} (${scanned.items.length})`);
  } catch (err) {
    renderSceneStrip();
    setStatus(`Ошибка добавления папки: ${formatErr(err)}`, true);
  }
}

async function handleRescanActiveCollection() {
  const col = getActiveCollection();
  if (!col) return;
  renderSkeletonSceneStrip(Math.max(3, col.items.length || 4));
  if (col.rootEntry) {
    const rescanned = await scanCollectionFolder(col.rootEntry, col.id, col.name);
    if (rescanned) {
      rescanned.token = col.token;
      const idx = state.collections.findIndex((c) => c.id === col.id);
      if (idx >= 0) state.collections[idx] = rescanned;
      renderCollectionDropdown();
      renderSceneStrip();
      setStatus(`Обновлено: ${rescanned.name} (${rescanned.items.length})`);
      return;
    }
  }
  await initCollections();
  setStatus("Коллекция обновлена");
}

function renderSceneStrip() {
  const strip = $("sceneStrip");
  if (!strip) return;
  strip.innerHTML = "";

  const col = getActiveCollection();
  const items = col?.items || [];
  if (!items.length) {
    const empty = document.createElement("div");
    empty.style.cssText = "font-size:11px;color:#8E8E93;padding:8px 2px;";
    empty.textContent = "Нет сцен. Нажмите «+ Папка» и выберите скачанную коллекцию.";
    strip.appendChild(empty);
    return;
  }

  for (const sc of items) {
    const mf = sc.manifest || getBundledManifest(sc.slug);
    const scrCount = mf?.screens?.length || 1;

    const item = document.createElement("div");
    item.setAttribute("role", "button");
    item.setAttribute("tabindex", "0");
    item.className = "scene-item" + (state.activeSlug === sc.slug ? " active" : "");
    item.dataset.slug = sc.slug;

    const thumbWrap = document.createElement("div");
    thumbWrap.className = "scene-thumb-wrap is-loading";

    const shimmer = document.createElement("div");
    shimmer.className = "skeleton-shimmer";

    const img = document.createElement("img");
    img.className = "scene-thumb";
    img.alt = sc.shortTitle;
    img.onload = () => thumbWrap.classList.remove("is-loading");
    img.onerror = () => thumbWrap.classList.remove("is-loading");
    if (sc.thumbUri) img.src = sc.thumbUri;

    const badge = document.createElement("div");
    badge.className = "scene-scr-tag";
    badge.textContent = `${scrCount} экр.`;

    thumbWrap.appendChild(img);
    thumbWrap.appendChild(shimmer);
    thumbWrap.appendChild(badge);

    const label = document.createElement("div");
    label.className = "scene-name";
    label.textContent = mf?.short_title || sc.shortTitle;

    item.appendChild(thumbWrap);
    item.appendChild(label);
    bindButton(item, () => openCollectionScene(sc));
    strip.appendChild(item);

    // Upgrade preview asynchronously from package preview.png on disk
    (async () => {
      try {
        let pEntry = sc.previewEntry;
        if (!pEntry) {
          pEntry = await getEntryAtPath(`${RIFBAR_ROOT}/Mockup_Packages/${sc.slug}/preview.png`);
        }
        if (pEntry) {
          const buf = await pEntry.read({ format: formats.binary });
          img.src = "data:image/png;base64," + arrayBufferToBase64(buf);
        } else if (!sc.thumbUri) {
          thumbWrap.classList.remove("is-loading");
        }
      } catch (e) {
        thumbWrap.classList.remove("is-loading");
      }
    })();
  }
}

function updateSceneStripActive() {
  const items = document.querySelectorAll(".scene-item");
  for (const el of items) {
    el.classList.toggle("active", el.dataset.slug === state.activeSlug);
  }
}

// ---------------- Document Slug & Manifest Resolution ----------------

function inferSlugFromDoc(doc) {
  if (!doc) return null;
  const metaLyr = findLayerPrefixRecursive(doc, "RIFBAR_META_");
  if (metaLyr) {
    const slugFromMeta = metaLyr.name.slice("RIFBAR_META_".length).trim();
    if (slugFromMeta) return slugFromMeta;
  }
  const cleanTitle = doc.title.replace(/\.(psd|psb)$/i, "");
  for (const col of state.collections) {
    for (const it of col.items) {
      if (cleanTitle.startsWith(it.slug)) return it.slug;
    }
  }
  for (const s of BUILTIN_SCENES) {
    if (cleanTitle.startsWith(s.slug)) return s.slug;
  }
  return cleanTitle || null;
}

async function resolvePackageAssetEntry(slug, relPath) {
  if (!relPath) return null;
  const item = findCollectionItemBySlug(slug);
  if (item?.pkgDirEntry) {
    const ent = await safeGetSubEntry(item.pkgDirEntry, relPath);
    if (ent) return ent;
  }
  if (item?.jsonEntry) {
    try {
      const parent = await item.jsonEntry.getParent();
      const ent = await safeGetSubEntry(parent, relPath);
      if (ent) return ent;
    } catch (e) {}
  }
  return getEntryAtPath(`${RIFBAR_ROOT}/Mockup_Packages/${slug}/${relPath}`);
}

async function loadManifestForSlug(slug) {
  if (!slug) return null;
  const item = findCollectionItemBySlug(slug);
  if (item?.jsonEntry) {
    const live = await readJsonSafe(item.jsonEntry);
    if (live) return live;
  }
  if (item?.manifest) return item.manifest;

  const entry = await getEntryAtPath(`${RIFBAR_ROOT}/Mockup_Packages/${slug}/mockup.json`);
  if (entry) {
    const live = await readJsonSafe(entry);
    if (live) return live;
  }
  return getBundledManifest(slug);
}

function getScaledSlotGeometry(doc, mf, slotIdx) {
  const sc = mf?.screens?.[slotIdx];
  if (!sc || !sc.corners_px || sc.corners_px.length !== 4) return null;
  const sx = mf.width ? doc.width / mf.width : 1;
  const sy = mf.height ? doc.height / mf.height : 1;
  return {
    cw: Number(sc.canvas_width) || 1200,
    ch: Number(sc.canvas_height) || 1200,
    corners: sc.corners_px.map((pt) => [Number(pt[0]) * sx, Number(pt[1]) * sy]),
    defaultImage: sc.default_image || null,
  };
}

async function openCollectionScene(sc) {
  const slug = sc.slug;
  setStatus(`Открываю ${slug}…`);
  try {
    for (const d of app.documents) {
      if (d.title.replace(/\.(psd|psb)$/i, "") === slug) {
        await runModal("Активация документа", async () => {
          app.activeDocument = d;
        });
        await syncFromActiveDocument();
        setStatus(`Активна сцена ${slug}`);
        return;
      }
    }

    let entry = sc.psdEntry || (await getEntryAtPath(`${RIFBAR_ROOT}/Mockups_PSD/${slug}.psd`));
    if (entry) {
      await runModal(`Открытие ${slug}`, async () => {
        await app.open(entry);
      });
      await syncFromActiveDocument();
      setStatus(`Открыта сцена ${slug}`);
      return;
    }

    const jsonEntry = sc.jsonEntry || (await getEntryAtPath(`${RIFBAR_ROOT}/Mockup_Packages/${slug}/mockup.json`));
    if (jsonEntry) {
      await openAndAssembleFromJson(jsonEntry);
      return;
    }

    setStatus("Выберите папку коллекции через «+ Папка» один раз…");
    await handleAddCollectionFolder();
  } catch (err) {
    setStatus(`Ошибка открытия: ${formatErr(err)}`, true);
  }
}

async function openCustomFile() {
  try {
    const file = await fs.getFileForOpening({ types: ["psd", "psb", "json"] });
    if (!file) return;
    if (/\.json$/i.test(file.name)) {
      await openAndAssembleFromJson(file);
    } else {
      await runModal("Открытие PSD", async () => {
        await app.open(file);
      });
      await syncFromActiveDocument();
      setStatus(`Открыт ${file.name}`);
    }
  } catch (err) {
    setStatus(`Не удалось открыть файл: ${formatErr(err)}`, true);
  }
}

// ---------------- Zero-Flicker In-Memory Image Decoder ----------------

function getMimeFromFilename(name) {
  const ext = (String(name || "").split(".").pop() || "").toLowerCase();
  if (ext === "jpg" || ext === "jpeg") return "image/jpeg";
  if (ext === "webp") return "image/webp";
  if (ext === "gif") return "image/gif";
  if (ext === "bmp") return "image/bmp";
  return "image/png";
}

function decodeViaHtmlCanvas(fileEntry) {
  return new Promise(async (resolve, reject) => {
    try {
      const buf = await fileEntry.read({ format: formats.binary });
      const b64 = arrayBufferToBase64(buf);
      const mime = getMimeFromFilename(fileEntry.name);
      const img = new Image();
      img.onload = () => {
        try {
          let w = img.naturalWidth || img.width;
          let h = img.naturalHeight || img.height;
          if (!w || !h) {
            reject(new Error("Пустое изображение"));
            return;
          }
          const longest = Math.max(w, h);
          if (longest > MAX_DECODED_EDGE) {
            const sc = MAX_DECODED_EDGE / longest;
            w = Math.max(1, Math.round(w * sc));
            h = Math.max(1, Math.round(h * sc));
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          const idata = ctx.getImageData(0, 0, w, h);
          resolve({
            width: w,
            height: h,
            rgba: new Uint8Array(idata.data.buffer),
            comps: 4,
            fileName: fileEntry.name,
          });
        } catch (err) {
          reject(err);
        }
      };
      img.onerror = () => reject(new Error("HTML5 Canvas не смог декодировать файл"));
      img.src = `data:${mime};base64,${b64}`;
    } catch (err) {
      reject(err);
    }
  });
}

async function decodeImageEntryInMemory(fileEntry) {
  const ext = (String(fileEntry.name || "").split(".").pop() || "").toLowerCase();
  if (["png", "jpg", "jpeg", "webp", "gif", "bmp"].includes(ext)) {
    try {
      return await decodeViaHtmlCanvas(fileEntry);
    } catch (e) {
      // Fallback below for exotic PNG bit depths or corrupted header
    }
  }
  // Fallback for PSD/TIFF: read pixels cleanly via PS open -> imaging.getPixels inside modal
  let out = null;
  await runModal(`Чтение ${fileEntry.name}`, async () => {
    const prevDoc = app.activeDocument;
    const tmpDoc = await app.open(fileEntry);
    let imgData = null;
    try {
      const px = await imaging.getPixels({
        documentID: tmpDoc.id,
        sourceBounds: { left: 0, top: 0, right: tmpDoc.width, bottom: tmpDoc.height },
        colorSpace: "RGB",
        componentSize: 8,
      });
      imgData = px.imageData;
      const comps = imgData.components || 3;
      const raw = new Uint8Array(await imgData.getData());
      let rgba;
      if (comps === 4) {
        rgba = raw;
      } else {
        const pxCount = tmpDoc.width * tmpDoc.height;
        rgba = new Uint8Array(pxCount * 4);
        for (let i = 0; i < pxCount; i++) {
          rgba[i * 4] = raw[i * comps];
          rgba[i * 4 + 1] = raw[i * comps + 1];
          rgba[i * 4 + 2] = raw[i * comps + 2];
          rgba[i * 4 + 3] = 255;
        }
      }
      out = { width: tmpDoc.width, height: tmpDoc.height, rgba, comps: 4, fileName: fileEntry.name };
    } finally {
      if (imgData) { try { imgData.dispose(); } catch (e) {} }
      try { await tmpDoc.closeWithoutSaving(); } catch (e) {}
      if (prevDoc) app.activeDocument = prevDoc;
    }
  });
  return out;
}

// ---------------- 3D Fused 2D-Transform + Projective Homography Engine ----------------

function solveLinear8x8(A, b) {
  const n = 8;
  const M = A.map((row, i) => [...row, b[i]]);
  for (let col = 0; col < n; col++) {
    let pivot = col;
    let maxAbs = Math.abs(M[col][col]);
    for (let r = col + 1; r < n; r++) {
      const v = Math.abs(M[r][col]);
      if (v > maxAbs) {
        maxAbs = v;
        pivot = r;
      }
    }
    if (maxAbs < 1e-12) throw new Error("Вырожденная 3D матрица экрана");
    if (pivot !== col) {
      const tmp = M[col];
      M[col] = M[pivot];
      M[pivot] = tmp;
    }
    const diag = M[col][col];
    for (let c = col; c <= n; c++) M[col][c] /= diag;
    for (let r = 0; r < n; r++) {
      if (r === col) continue;
      const f = M[r][col];
      if (f === 0) continue;
      for (let c = col; c <= n; c++) {
        M[r][c] -= f * M[col][c];
      }
    }
  }
  return M.map((row) => row[n]);
}

function solveHomography(srcPts, dstPts) {
  const A = [];
  const b = [];
  for (let i = 0; i < 4; i++) {
    const [x, y] = srcPts[i];
    const [u, v] = dstPts[i];
    A.push([x, y, 1, 0, 0, 0, -u * x, -u * y]);
    b.push(u);
    A.push([0, 0, 0, x, y, 1, -v * x, -v * y]);
    b.push(v);
  }
  const c = solveLinear8x8(A, b);
  return [
    [c[0], c[1], c[2]],
    [c[3], c[4], c[5]],
    [c[6], c[7], 1.0],
  ];
}

function warpSourceTo3DQuadFused(srcRgba, imgW, imgH, transform, cw, ch, dstCorners, outW, outH, is16Bit = false) {
  const srcPts = [
    [0, 0],
    [cw, 0],
    [cw, ch],
    [0, ch],
  ];
  const dstPts = dstCorners.map((p) => [Number(p[0]), Number(p[1])]);
  const H_inv = solveHomography(dstPts, srcPts);

  const xs = dstPts.map((p) => p[0]);
  const ys = dstPts.map((p) => p[1]);
  const x0 = Math.max(0, Math.floor(Math.min(...xs)) - 4);
  const x1 = Math.min(outW, Math.ceil(Math.max(...xs)) + 4);
  const y0 = Math.max(0, Math.floor(Math.min(...ys)) - 4);
  const y1 = Math.min(outH, Math.ceil(Math.max(...ys)) + 4);
  const bw = Math.max(1, x1 - x0);
  const bh = Math.max(1, y1 - y0);

  const rot = (((transform?.rotSteps90 || 0) % 4) + 4) % 4;
  const flipH = Boolean(transform?.flipH);
  const flipV = Boolean(transform?.flipV);
  const fitMode = transform?.fitMode === "fit" ? "fit" : "fill";
  const zoomFactor = clamp(Number(transform?.zoom) || 100, ZOOM_MIN, ZOOM_MAX) / 100;

  const rw = rot % 2 === 1 ? imgH : imgW;
  const rh = rot % 2 === 1 ? imgW : imgH;
  const sBase = fitMode === "fit" ? Math.min(cw / rw, ch / rh) : Math.max(cw / rw, ch / rh);
  const scale = Math.max(1e-6, sBase * zoomFactor);

  const halfCw = cw * 0.5;
  const halfCh = ch * 0.5;
  const halfRw = rw * 0.5;
  const halfRh = rh * 0.5;
  const halfIw = imgW * 0.5;
  const halfIh = imgH * 0.5;

  const dstBuf = is16Bit ? new Uint16Array(bw * bh * 4) : new Uint8Array(bw * bh * 4);
  const h00 = H_inv[0][0], h01 = H_inv[0][1], h02 = H_inv[0][2];
  const h10 = H_inv[1][0], h11 = H_inv[1][1], h12 = H_inv[1][2];
  const h20 = H_inv[2][0], h21 = H_inv[2][1], h22 = H_inv[2][2];

  const maxIx = imgW - 1;
  const maxIy = imgH - 1;
  const alphaMax = is16Bit ? 32768 : 255;
  const scale16 = 32768 / 255;

  for (let row = 0; row < bh; row++) {
    const gy = y0 + row + 0.5;
    let outIdx = row * bw * 4;
    for (let col = 0; col < bw; col++, outIdx += 4) {
      const gx = x0 + col + 0.5;
      let den = h20 * gx + h21 * gy + h22;
      if (Math.abs(den) < 1e-12) den = 1e-12;
      const su = (h00 * gx + h01 * gy + h02) / den;
      const sv = (h10 * gx + h11 * gy + h12) / den;

      // 3px bleed beyond quad edge avoids dark fringing under screen masks
      if (su < -3.0 || su > cw + 3.0 || sv < -3.0 || sv > ch + 3.0) {
        continue;
      }

      let rx = (su - halfCw) / scale;
      let ry = (sv - halfCh) / scale;

      if (fitMode === "fit" && (rx < -halfRw || rx > halfRw || ry < -halfRh || ry > halfRh)) {
        // Clean dark screen bezel letterbox in Fit mode
        dstBuf[outIdx + 3] = alphaMax;
        continue;
      }

      if (flipH) rx = -rx;
      if (flipV) ry = -ry;

      let ix, iy;
      if (rot === 0) {
        ix = rx + halfIw - 0.5;
        iy = ry + halfIh - 0.5;
      } else if (rot === 1) {
        ix = ry + halfIw - 0.5;
        iy = -rx + halfIh - 0.5;
      } else if (rot === 2) {
        ix = -rx + halfIw - 0.5;
        iy = -ry + halfIh - 0.5;
      } else {
        ix = -ry + halfIw - 0.5;
        iy = rx + halfIh - 0.5;
      }

      const ixc = ix < 0 ? 0 : ix > maxIx ? maxIx : ix;
      const iyc = iy < 0 ? 0 : iy > maxIy ? maxIy : iy;
      const x0i = ixc | 0;
      const y0i = iyc | 0;
      const x1i = x0i < maxIx ? x0i + 1 : maxIx;
      const y1i = y0i < maxIy ? y0i + 1 : maxIy;
      const fx = ixc - x0i;
      const fy = iyc - y0i;
      const w00 = (1 - fx) * (1 - fy);
      const w01 = fx * (1 - fy);
      const w10 = (1 - fx) * fy;
      const w11 = fx * fy;

      const idx00 = (y0i * imgW + x0i) * 4;
      const idx01 = (y0i * imgW + x1i) * 4;
      const idx10 = (y1i * imgW + x0i) * 4;
      const idx11 = (y1i * imgW + x1i) * 4;

      const r = srcRgba[idx00] * w00 + srcRgba[idx01] * w01 + srcRgba[idx10] * w10 + srcRgba[idx11] * w11;
      const g = srcRgba[idx00 + 1] * w00 + srcRgba[idx01 + 1] * w01 + srcRgba[idx10 + 1] * w10 + srcRgba[idx11 + 1] * w11;
      const b = srcRgba[idx00 + 2] * w00 + srcRgba[idx01 + 2] * w01 + srcRgba[idx10 + 2] * w10 + srcRgba[idx11 + 2] * w11;

      if (is16Bit) {
        dstBuf[outIdx] = Math.min(32768, Math.round(r * scale16));
        dstBuf[outIdx + 1] = Math.min(32768, Math.round(g * scale16));
        dstBuf[outIdx + 2] = Math.min(32768, Math.round(b * scale16));
        dstBuf[outIdx + 3] = alphaMax;
      } else {
        dstBuf[outIdx] = Math.round(r);
        dstBuf[outIdx + 1] = Math.round(g);
        dstBuf[outIdx + 2] = Math.round(b);
        dstBuf[outIdx + 3] = 255;
      }
    }
  }

  return { buffer: dstBuf, left: x0, top: y0, right: x0 + bw, bottom: y0 + bh, width: bw, height: bh };
}

// ---------------- Zero-Flicker Layer Writers ----------------

async function createOrReuseRasterLayer(doc, slotGrp, layerName, visible = true) {
  let lyr = findLayerRecursive(slotGrp, layerName);
  if (lyr) {
    lyr.visible = visible;
    return lyr;
  }
  await selectLayerById(slotGrp.id);
  await playChecked([{ _obj: "make", _target: [{ _ref: "layer" }] }], "makeRasterLayer");
  lyr = doc.activeLayers[0];
  lyr.name = layerName;
  if (PLACE_INSIDE) {
    lyr.move(slotGrp, PLACE_INSIDE);
  }
  lyr.visible = visible;
  return lyr;
}

async function putBufferToLayer(doc, lyr, buf, w, h, left, top, is16Bit) {
  // For 16-bit documents, convert Uint8 RGBA source buffers to 16-bit [0..32768] cleanly
  let uploadBuf = buf;
  if (is16Bit && buf instanceof Uint8Array) {
    const u16 = new Uint16Array(buf.length);
    const scale16 = 32768 / 255;
    for (let i = 0; i < buf.length; i++) {
      u16[i] = Math.min(32768, Math.round(buf[i] * scale16));
    }
    uploadBuf = u16;
  }

  let imgData = null;
  try {
    imgData = await imaging.createImageDataFromBuffer(uploadBuf, {
      width: w,
      height: h,
      components: 4,
      chunky: true,
      colorSpace: "RGB",
    });
    await imaging.putPixels({
      documentID: doc.id,
      layerID: lyr.id,
      imageData: imgData,
      targetBounds: { left, top, right: left + w, bottom: top + h },
      replace: true,
    });
  } finally {
    if (imgData) {
      try { imgData.dispose(); } catch (e) {}
    }
  }
}

async function persistSourceBufferInSlot(doc, slotGrp, slotIdx, srcObj) {
  // Store source image at reasonable persistence cap (max 1600px longest edge) inside hidden layer RIFBAR_SCREEN_SRC_<i>
  // so reopening saved PSDs restores full Transform/Rotate/Flip/Zoom capability with ZERO tab opens.
  let pw = srcObj.width;
  let ph = srcObj.height;
  let rgba = srcObj.rgba;
  const maxPersist = 1600;
  if (Math.max(pw, ph) > maxPersist) {
    const scale = maxPersist / Math.max(pw, ph);
    const nw = Math.max(1, Math.round(pw * scale));
    const nh = Math.max(1, Math.round(ph * scale));
    const dst = new Uint8Array(nw * nh * 4);
    for (let y = 0; y < nh; y++) {
      const sy = Math.min(ph - 1, Math.floor((y + 0.5) / scale));
      for (let x = 0; x < nw; x++) {
        const sx = Math.min(pw - 1, Math.floor((x + 0.5) / scale));
        const si = (sy * pw + sx) * 4;
        const di = (y * nw + x) * 4;
        dst[di] = rgba[si];
        dst[di + 1] = rgba[si + 1];
        dst[di + 2] = rgba[si + 2];
        dst[di + 3] = 255;
      }
    }
    pw = nw;
    ph = nh;
    rgba = dst;
  }

  const srcName = `RIFBAR_SCREEN_SRC_${slotIdx}`;
  const oldSrc = findLayerRecursive(slotGrp, srcName);
  if (oldSrc) oldSrc.delete();

  await selectLayerById(slotGrp.id);
  await playChecked([{ _obj: "make", _target: [{ _ref: "layer" }] }], "makeSrcLayer");
  const srcLyr = doc.activeLayers[0];
  srcLyr.name = srcName;
  if (PLACE_INSIDE) srcLyr.move(slotGrp, PLACE_INSIDE);

  const is16Bit = doc.bitsPerChannel === constants.BitsPerChannelType.SIXTEEN;
  await putBufferToLayer(doc, srcLyr, rgba, pw, ph, 0, 0, is16Bit);
  srcLyr.visible = false;
}

async function resolveSlotContext(doc, slotIdx) {
  let mf = state.activeManifest;
  if (!mf && state.activeSlug) {
    mf = await loadManifestForSlug(state.activeSlug);
    state.activeManifest = mf;
  }
  const geom = getScaledSlotGeometry(doc, mf, slotIdx);
  const defLayer = findLayerRecursive(doc, `RIFBAR_SCREEN_DEFAULT_${slotIdx}`);

  let cw = geom?.cw;
  let ch = geom?.ch;
  let corners = geom?.corners;

  if ((!cw || !ch || !corners) && defLayer) {
    const db = defLayer.bounds;
    cw = Math.max(400, Math.round(db.right - db.left));
    ch = Math.max(400, Math.round(db.bottom - db.top));
    corners = [
      [db.left, db.top],
      [db.right, db.top],
      [db.right, db.bottom],
      [db.left, db.bottom],
    ];
  }
  return { cw, ch, corners, defaultImage: geom?.defaultImage || null, defLayer };
}

async function ensureSlotSourceBuffer(doc, slotIdx) {
  const cacheKey = `${doc.id}_${slotIdx}`;
  if (state.slotSourceCache[cacheKey]) {
    return state.slotSourceCache[cacheKey];
  }

  const slotGrp = findLayerRecursive(doc, `RIFBAR_SCREEN_SLOT_${slotIdx}`);
  if (slotGrp) {
    const srcLyr = findLayerRecursive(slotGrp, `RIFBAR_SCREEN_SRC_${slotIdx}`);
    if (srcLyr) {
      let pxImg = null;
      try {
        const res = await imaging.getPixels({
          documentID: doc.id,
          layerID: srcLyr.id,
          colorSpace: "RGB",
          componentSize: 8,
        });
        pxImg = res.imageData;
        const comps = pxImg.components || 4;
        const raw = new Uint8Array(await pxImg.getData());
        const w = pxImg.width;
        const h = pxImg.height;
        const rgba = new Uint8Array(w * h * 4);
        for (let i = 0; i < w * h; i++) {
          rgba[i * 4] = raw[i * comps];
          rgba[i * 4 + 1] = raw[i * comps + 1];
          rgba[i * 4 + 2] = raw[i * comps + 2];
          rgba[i * 4 + 3] = 255;
        }
        const obj = { width: w, height: h, rgba, comps: 4, fileName: "Восстановленное фото" };
        state.slotSourceCache[cacheKey] = obj;
        return obj;
      } catch (e) {
      } finally {
        if (pxImg) { try { pxImg.dispose(); } catch (e) {} }
      }
    }
  }

  const ctx = await resolveSlotContext(doc, slotIdx);
  if (ctx.defaultImage && state.activeSlug) {
    const defEntry = await resolvePackageAssetEntry(state.activeSlug, ctx.defaultImage);
    if (defEntry) {
      const obj = await decodeImageEntryInMemory(defEntry);
      if (obj) {
        state.slotSourceCache[cacheKey] = obj;
        return obj;
      }
    }
  }

  // Last resort: read from RIFBAR_SCREEN_DEFAULT_<i> without opening any tab
  if (ctx.defLayer) {
    let pxImg = null;
    try {
      const res = await imaging.getPixels({
        documentID: doc.id,
        layerID: ctx.defLayer.id,
        colorSpace: "RGB",
        componentSize: 8,
      });
      pxImg = res.imageData;
      const comps = pxImg.components || 4;
      const raw = new Uint8Array(await pxImg.getData());
      const w = pxImg.width;
      const h = pxImg.height;
      const rgba = new Uint8Array(w * h * 4);
      for (let i = 0; i < w * h; i++) {
        rgba[i * 4] = raw[i * comps];
        rgba[i * 4 + 1] = raw[i * comps + 1];
        rgba[i * 4 + 2] = raw[i * comps + 2];
        rgba[i * 4 + 3] = 255;
      }
      const obj = { width: w, height: h, rgba, comps: 4, fileName: "Стандартный макет" };
      state.slotSourceCache[cacheKey] = obj;
      return obj;
    } catch (e) {
    } finally {
      if (pxImg) { try { pxImg.dispose(); } catch (e) {} }
    }
  }

  throw new Error("Сначала загрузите фото на этот экран");
}

async function renderSlotInMemoryToDoc(doc, slotIdx, srcObj, transform, persistSrc = false) {
  const slotGrp = findLayerRecursive(doc, `RIFBAR_SCREEN_SLOT_${slotIdx}`);
  if (!slotGrp) throw new Error(`Группа RIFBAR_SCREEN_SLOT_${slotIdx} не найдена`);

  const ctx = await resolveSlotContext(doc, slotIdx);
  if (!ctx.corners || ctx.corners.length !== 4) {
    throw new Error(`Не найдены 3D-углы экрана ${slotIdx + 1}`);
  }

  const is16Bit = doc.bitsPerChannel === constants.BitsPerChannelType.SIXTEEN;
  const warped = warpSourceTo3DQuadFused(
    srcObj.rgba,
    srcObj.width,
    srcObj.height,
    transform,
    ctx.cw,
    ctx.ch,
    ctx.corners,
    doc.width,
    doc.height,
    is16Bit
  );

  // Hide legacy layers instead of deleting user-safe backup if present
  if (ctx.defLayer) ctx.defLayer.visible = false;
  const oldSo = findLayerRecursive(slotGrp, `RIFBAR_SCREEN_SO_${slotIdx}`);
  if (oldSo) oldSo.visible = false;

  const warpName = `RIFBAR_SCREEN_WARP_${slotIdx}`;
  const warpLyr = await createOrReuseRasterLayer(doc, slotGrp, warpName, true);
  await putBufferToLayer(doc, warpLyr, warped.buffer, warped.width, warped.height, warped.left, warped.top, is16Bit);

  if (persistSrc) {
    await persistSourceBufferInSlot(doc, slotGrp, slotIdx, srcObj);
  }
}

// ---------------- Dynamic Master PSD Builder (Zero-Flicker) ----------------

async function copyImageAsLayerIntoDoc(imgEntry, targetDoc, layerName) {
  const srcDoc = await app.open(imgEntry);
  await playChecked([{ _obj: "selectAll" }, { _obj: "copyEvent" }], "copyPass");
  await srcDoc.closeWithoutSaving();
  app.activeDocument = targetDoc;
  await playChecked([{ _obj: "paste" }], "pastePass");
  const lyr = targetDoc.activeLayers[0];
  lyr.name = layerName;
  const b = lyr.bounds;
  if (b.left !== 0 || b.top !== 0) {
    await lyr.translate(-b.left, -b.top);
  }
  return lyr;
}

async function applyMaskImageToLayer(targetDoc, targetLayer, maskEntry) {
  const mDoc = await app.open(maskEntry);
  await playChecked([{ _obj: "selectAll" }, { _obj: "copyEvent" }], "copyMask");
  await mDoc.closeWithoutSaving();
  app.activeDocument = targetDoc;
  await selectLayerById(targetLayer.id);

  await playChecked(
    [
      {
        _obj: "make",
        new: { _class: "channel" },
        at: { _ref: "channel", _enum: "channel", _value: "mask" },
        using: { _enum: "userMaskEnabled", _value: "revealAll" },
      },
      {
        _obj: "select",
        _target: [{ _ref: "channel", _enum: "channel", _value: "mask" }],
        makeVisible: true,
      },
      { _obj: "paste" },
      { _obj: "set", _target: [{ _ref: "channel", _property: "selection" }], to: { _enum: "ordinal", _value: "none" } },
      {
        _obj: "levels",
        presetKind: { _enum: "presetKindType", _value: "presetKindCustom" },
        adjustment: [
          {
            _obj: "levelsAdjustment",
            channel: { _ref: "channel", _enum: "channel", _value: "composite" },
            input: [20, 250],
            gamma: 1.0,
          },
        ],
      },
      {
        _obj: "select",
        _target: [{ _ref: "channel", _enum: "channel", _value: "RGB" }],
        makeVisible: false,
      },
    ],
    "applyMask"
  );
}

async function createSolidColorFillBatch(name, r, g, b, clipToPrevious, blendModeStr = "MULTIPLY") {
  await playChecked(
    [
      {
        _obj: "make",
        _target: [{ _ref: "contentLayer" }],
        using: {
          _obj: "contentLayer",
          type: {
            _obj: "solidColorLayer",
            color: { _obj: "RGBColor", red: r, grain: g, blue: b },
          },
        },
      },
    ],
    "createSolidColor"
  );
  const lyr = app.activeDocument.activeLayers[0];
  lyr.name = name;
  lyr.blendMode = constants.BlendMode[blendModeStr] || constants.BlendMode.MULTIPLY;
  if (clipToPrevious) lyr.grouped = true;
  return lyr;
}

async function openAndAssembleFromJson(jsonEntry) {
  setStatus("Собираю Master PSD из пакета…");
  const raw = await jsonEntry.read({ format: formats.utf8 });
  const mf = JSON.parse(raw);
  const pkgDir = await jsonEntry.getParent();
  const rgb = parseHex(mf.default_accent_hex || "#FF2107") || { r: 255, g: 33, b: 7 };
  const getPkgFile = async (rel) => pkgDir.getEntry(rel);

  await runModal(`Сборка ${mf.slug}`, async () => {
    const doc = await app.documents.add({
      width: mf.width,
      height: mf.height,
      resolution: 72,
      mode: constants.NewDocumentMode.RGB,
      fill: constants.DocumentFill.TRANSPARENT,
      name: mf.slug || "RIFBAR_Mockup",
    });
    app.activeDocument = doc;

    const baseLyr = await copyImageAsLayerIntoDoc(await getPkgFile(mf.passes.base_neutral), doc, "RIFBAR_BASE_NEUTRAL");
    for (let i = doc.layers.length - 1; i >= 0; i--) {
      if (doc.layers[i].id !== baseLyr.id && doc.layers[i].name === "Layer 1") {
        doc.layers[i].delete();
      }
    }

    const accGrp = await doc.createLayerGroup({ name: "RIFBAR_ACCENT_GROUP" });
    accGrp.blendMode = constants.BlendMode.SCREEN;
    const accPass = await copyImageAsLayerIntoDoc(await getPkgFile(mf.passes.accent_pass), doc, "RIFBAR_ACCENT_PASS");
    accPass.move(accGrp, PLACE_INSIDE);

    await selectLayerById(accPass.id);
    const accColor = await createSolidColorFillBatch("RIFBAR_ACCENT_COLOR", rgb.r, rgb.g, rgb.b, true, "MULTIPLY");

    const accCore = accPass.duplicate();
    accCore.name = "RIFBAR_ACCENT_CORE";
    accCore.move(accColor, PLACE_BEFORE);
    accCore.grouped = true;
    accCore.blendMode = constants.BlendMode.SCREEN;
    accCore.opacity = 24;
    await selectLayerById(accCore.id);
    await playChecked(
      [
        {
          _obj: "levels",
          presetKind: { _enum: "presetKindType", _value: "presetKindCustom" },
          adjustment: [
            {
              _obj: "levelsAdjustment",
              channel: { _ref: "channel", _enum: "channel", _value: "composite" },
              input: [135, 255],
              gamma: 0.78,
            },
          ],
        },
      ],
      "levelsCore"
    );

    const scrRoot = await doc.createLayerGroup({ name: "RIFBAR_SCREENS_ROOT" });
    scrRoot.move(accGrp, PLACE_BEFORE);

    state.activeManifest = mf;
    state.activeSlug = mf.slug;

    for (let s = 0; s < mf.screens.length; s++) {
      const sc = mf.screens[s];
      const slotGrp = await doc.createLayerGroup({ name: `RIFBAR_SCREEN_SLOT_${s}` });
      slotGrp.move(scrRoot, PLACE_INSIDE);

      if (sc.default_image) {
        try {
          const defEntry = await getPkgFile(sc.default_image);
          const srcObj = await decodeImageEntryInMemory(defEntry);
          if (srcObj) {
            state.slotSourceCache[`${doc.id}_${s}`] = srcObj;
            await renderSlotInMemoryToDoc(
              doc,
              s,
              srcObj,
              { fitMode: "fill", zoom: 100, rotSteps90: 0, flipH: false, flipV: false },
              true
            );
          }
        } catch (e) {}
      }
      await applyMaskImageToLayer(doc, slotGrp, await getPkgFile(sc.mask_file));
    }

    const glsGrp = await doc.createLayerGroup({ name: "RIFBAR_GLASS_GROUP" });
    glsGrp.move(scrRoot, PLACE_BEFORE);

    const glsLyr = await copyImageAsLayerIntoDoc(await getPkgFile(mf.passes.glass_reflection), doc, "RIFBAR_GLASS_REFL");
    glsLyr.move(glsGrp, PLACE_INSIDE);
    glsLyr.blendMode = constants.BlendMode.SCREEN;
    glsLyr.opacity = 85;

    const bleedGrp = await doc.createLayerGroup({ name: "RIFBAR_SCREEN_ACCENT_BLEED" });
    bleedGrp.move(glsGrp, PLACE_INSIDE);
    bleedGrp.blendMode = constants.BlendMode.SCREEN;
    bleedGrp.opacity = 16;
    bleedGrp.visible = false;

    const bleedPass = await copyImageAsLayerIntoDoc(await getPkgFile(mf.passes.accent_pass), doc, "RIFBAR_BLEED_PASS");
    bleedPass.move(bleedGrp, PLACE_INSIDE);
    await selectLayerById(bleedPass.id);
    await createSolidColorFillBatch("RIFBAR_BLEED_COLOR", rgb.r, rgb.g, rgb.b, true, "MULTIPLY");

    const metaGrp = await doc.createLayerGroup({ name: `RIFBAR_META_${mf.slug}` });
    metaGrp.visible = false;
  });

  state.activeManifest = mf;
  await syncFromActiveDocument();
  setStatus(`Собран Master PSD для ${mf.slug}`);
}

// ---------------- Accent & Black Floor (Shadow Toe) Engine ----------------

async function readAccentStateFromDoc(doc) {
  const colorLyr = findLayerRecursive(doc, "RIFBAR_ACCENT_COLOR");
  const accGrp = findLayerRecursive(doc, "RIFBAR_ACCENT_GROUP");
  const accCore = findLayerRecursive(doc, "RIFBAR_ACCENT_CORE");
  const bleedGrp = findLayerRecursive(doc, "RIFBAR_SCREEN_ACCENT_BLEED");
  const shadowLyr = findLayerRecursive(doc, "RIFBAR_SHADOW_TOE");

  if (colorLyr && isSolidFillLayer(colorLyr)) {
    try {
      const res = await batchPlay([{ _obj: "get", _target: [{ _ref: "layer", _id: colorLyr.id }] }], {});
      const clr = res?.[0]?.adjustment?.[0]?.color;
      if (clr && typeof clr.red === "number") {
        setAccentFromRgb(clr.red, clr.grain, clr.blue, false);
      }
    } catch (e) {}
  } else if (state.activeManifest?.default_accent_hex) {
    const p = parseHex(state.activeManifest.default_accent_hex);
    if (p) setAccentFromRgb(p.r, p.g, p.b, false);
  }

  if (accGrp) {
    const grpOp = Math.round(accGrp.opacity ?? 100);
    const coreOp = Math.round(accCore?.opacity ?? 24);
    if (grpOp < 100) {
      state.accent.intensity = clamp(grpOp, 0, INTENSITY_MAX);
    } else if (coreOp > 26) {
      state.accent.intensity = clamp(Math.round(100 + (coreOp - 24) / 1.22), 100, INTENSITY_MAX);
    } else {
      state.accent.intensity = 100;
    }
  }

  state.accent.shadowToe = 0;
  if (shadowLyr) {
    try {
      const sres = await batchPlay([{ _obj: "get", _target: [{ _ref: "layer", _id: shadowLyr.id }] }], {});
      const adj = sres?.[0]?.adjustment?.[0];
      if (adj) {
        const inB = Array.isArray(adj.input) ? Number(adj.input[0]) || 0 : 0;
        const outB = Array.isArray(adj.output) ? Number(adj.output[0]) || 0 : 0;
        if (inB > 0) state.accent.shadowToe = clamp(Math.round(inB / 0.32), 0, SHADOW_MAX);
        else if (outB > 0) state.accent.shadowToe = clamp(-Math.round(outB / 0.30), SHADOW_MIN, 0);
      }
    } catch (e) {}
  }

  state.accent.bleed = Boolean(bleedGrp?.visible);
  renderAccentUI();
}

async function ensureSolidColorAndSetRgb(doc, targetName, basePassName, r, g, b, clipFollowingName = null) {
  let lyr = findLayerRecursive(doc, targetName);
  if (!lyr) return;

  if (!isSolidFillLayer(lyr)) {
    const passLyr = findLayerRecursive(doc, basePassName);
    if (!passLyr) return;
    await selectLayerById(passLyr.id);
    const newLyr = await createSolidColorFillBatch(targetName + "_NEW", r, g, b, true, "MULTIPLY");
    lyr.delete();
    newLyr.name = targetName;
    if (clipFollowingName) {
      const follow = findLayerRecursive(doc, clipFollowingName);
      if (follow) {
        follow.move(newLyr, PLACE_BEFORE);
        follow.grouped = true;
      }
    }
    return;
  }

  await selectLayerById(lyr.id);
  await playChecked(
    [
      {
        _obj: "set",
        _target: [{ _ref: "contentLayer", _enum: "ordinal", _value: "targetEnum" }],
        to: {
          _obj: "solidColorLayer",
          color: { _obj: "RGBColor", red: r, grain: g, blue: b },
        },
      },
    ],
    "setSolidColor"
  );
}

async function ensureAndSetShadowToe(doc, shadowVal) {
  const val = clamp(Math.round(shadowVal), SHADOW_MIN, SHADOW_MAX);
  let lyr = findLayerRecursive(doc, "RIFBAR_SHADOW_TOE");

  if (!lyr) {
    if (val === 0) return;
    const accGrp = findLayerRecursive(doc, "RIFBAR_ACCENT_GROUP");
    const baseLyr = findLayerRecursive(doc, "RIFBAR_BASE_NEUTRAL");
    const anchor = accGrp || baseLyr;
    if (!anchor) return;
    await selectLayerById(anchor.id);
    await playChecked(
      [
        {
          _obj: "make",
          _target: [{ _ref: "adjustmentLayer" }],
          using: {
            _obj: "adjustmentLayer",
            type: {
              _obj: "levels",
              presetKind: { _enum: "presetKindType", _value: "presetKindDefault" },
            },
          },
        },
      ],
      "makeShadowToe"
    );
    lyr = doc.activeLayers[0];
    lyr.name = "RIFBAR_SHADOW_TOE";
    if (accGrp && PLACE_BEFORE) {
      lyr.move(accGrp, PLACE_BEFORE);
    }
  }

  const inBlack = val > 0 ? clamp(Math.round(val * 0.32), 0, 32) : 0;
  const outBlack = val < 0 ? clamp(Math.round(-val * 0.30), 0, 18) : 0;
  const gamma = Number(clamp(1.0 - val * 0.0028, 0.72, 1.18).toFixed(2));

  await selectLayerById(lyr.id);
  await playChecked(
    [
      {
        _obj: "set",
        _target: [{ _ref: "adjustmentLayer", _enum: "ordinal", _value: "targetEnum" }],
        to: {
          _obj: "levels",
          presetKind: { _enum: "presetKindType", _value: "presetKindCustom" },
          adjustment: [
            {
              _obj: "levelsAdjustment",
              channel: { _ref: "channel", _enum: "channel", _value: "composite" },
              input: [inBlack, 255],
              gamma,
              output: [outBlack, 255],
            },
          ],
        },
      },
    ],
    "setShadowToe"
  );
  lyr.visible = val !== 0;
}

function scheduleAccentApply() {
  if (!state.isRifbarDoc) return;
  if (state.accentApplying) {
    state.accentQueued = true;
    return;
  }
  state.accentApplying = true;
  const snap = { ...state.accent };

  runModal("Настройка света и теней", async () => {
    const doc = app.activeDocument;
    if (!doc) return;

    await ensureSolidColorAndSetRgb(doc, "RIFBAR_ACCENT_COLOR", "RIFBAR_ACCENT_PASS", snap.r, snap.g, snap.b, "RIFBAR_ACCENT_CORE");
    await ensureSolidColorAndSetRgb(doc, "RIFBAR_BLEED_COLOR", "RIFBAR_BLEED_PASS", snap.r, snap.g, snap.b);

    const accGrp = findLayerRecursive(doc, "RIFBAR_ACCENT_GROUP");
    const accCore = findLayerRecursive(doc, "RIFBAR_ACCENT_CORE");
    const bleedGrp = findLayerRecursive(doc, "RIFBAR_SCREEN_ACCENT_BLEED");

    const intens = clamp(snap.intensity, 0, INTENSITY_MAX);
    if (accGrp) accGrp.opacity = intens <= 100 ? intens : 100;
    if (accCore) {
      accCore.opacity = intens <= 100
        ? Math.round((24 * intens) / 100)
        : clamp(Math.round(24 + (intens - 100) * 1.22), 24, 85);
    }
    if (bleedGrp) bleedGrp.visible = Boolean(snap.bleed);

    await ensureAndSetShadowToe(doc, snap.shadowToe);
  })
    .catch((err) => {
      setStatus(`Ошибка цвета: ${formatErr(err)}`, true);
    })
    .finally(() => {
      state.accentApplying = false;
      if (state.accentQueued) {
        state.accentQueued = false;
        scheduleAccentApply();
      }
    });
}

function setAccentFromHsv(h, s, applyNow = true) {
  state.accent.h = clamp(Math.round(h), 0, 360);
  state.accent.s = clamp(Math.round(s), 0, 100);
  const { r, g, b } = hsvToRgb(state.accent.h, state.accent.s / 100, 1.0);
  state.accent.r = r;
  state.accent.g = g;
  state.accent.b = b;
  state.accent.hex = rgbToHex(r, g, b);
  renderAccentUI();
  if (applyNow) scheduleAccentApply();
}

function setAccentFromRgb(r, g, b, applyNow = true) {
  state.accent.r = clamp(Math.round(r), 0, 255);
  state.accent.g = clamp(Math.round(g), 0, 255);
  state.accent.b = clamp(Math.round(b), 0, 255);
  state.accent.hex = rgbToHex(state.accent.r, state.accent.g, state.accent.b);
  const hsv = rgbToHsv(state.accent.r, state.accent.g, state.accent.b);
  state.accent.h = hsv.h;
  state.accent.s = hsv.s;
  renderAccentUI();
  if (applyNow) scheduleAccentApply();
}

function renderAccentUI() {
  const { h, s, intensity, shadowToe, r, g, b, hex, bleed } = state.accent;

  $("hueThumb").style.left = `${(h / 360) * 100}%`;
  $("hueValLabel").textContent = `${h}°`;

  const pure = hsvToRgb(h, 1.0, 1.0);
  $("satTrack").style.background = `linear-gradient(to right, #FFFFFF, ${rgbToHex(pure.r, pure.g, pure.b)})`;
  $("satThumb").style.left = `${s}%`;
  $("satValLabel").textContent = `${s}%`;

  const intPct = (clamp(intensity, 0, INTENSITY_MAX) / INTENSITY_MAX) * 100;
  $("intFill").style.width = `${intPct}%`;
  $("intThumb").style.left = `${intPct}%`;
  $("intValLabel").textContent = `${intensity}%`;

  const shPct = ((clamp(shadowToe, SHADOW_MIN, SHADOW_MAX) - SHADOW_MIN) / (SHADOW_MAX - SHADOW_MIN)) * 100;
  if ($("shadowFill")) $("shadowFill").style.width = `${shPct}%`;
  if ($("shadowThumb")) $("shadowThumb").style.left = `${shPct}%`;
  if ($("shadowValLabel")) $("shadowValLabel").textContent = shadowToe > 0 ? `+${shadowToe}` : String(shadowToe);

  if (document.activeElement !== $("inputHex")) $("inputHex").value = hex;
  if (document.activeElement !== $("inputR")) $("inputR").value = String(r);
  if (document.activeElement !== $("inputG")) $("inputG").value = String(g);
  if (document.activeElement !== $("inputB")) $("inputB").value = String(b);

  $("accentHexChip").textContent = hex;
  $("accentPreviewPill").style.background = hex;
  $("headerAccentDot").style.background = hex;
  $("headerAccentDot").style.boxShadow = `0 0 8px ${hex}C0`;

  const bleedBtn = $("toggleBleed");
  bleedBtn.classList.toggle("on", bleed);
  bleedBtn.setAttribute("aria-checked", bleed ? "true" : "false");

  for (const el of document.querySelectorAll("#swatchesRow .swatch")) {
    el.classList.toggle("active", el.dataset.hex === hex);
  }
}

// ---------------- Multi-Screen State & Zero-Flicker Manipulation ----------------

function getDocKey() {
  const d = app.activeDocument;
  return d ? `${d.id}_${d.title}` : "_none";
}

function getSlotTransform(slotIdx) {
  const dk = getDocKey();
  if (!state.docSlotState[dk]) state.docSlotState[dk] = {};
  if (!state.docSlotState[dk][slotIdx]) {
    state.docSlotState[dk][slotIdx] = {
      fitMode: "fill",
      zoom: 100,
      rotSteps90: 0,
      flipH: false,
      flipV: false,
      photoName: null,
    };
  }
  return state.docSlotState[dk][slotIdx];
}

function detectScreenSlots(doc) {
  const slots = [];
  let idx = 0;
  while (findLayerRecursive(doc, `RIFBAR_SCREEN_SLOT_${idx}`)) {
    const mfScreen = state.activeManifest?.screens?.[idx];
    const hasMultiple = Boolean(findLayerRecursive(doc, "RIFBAR_SCREEN_SLOT_1"));
    const fallbackName = !hasMultiple ? "Главный экран" : `Экран ${idx + 1}`;
    slots.push({ index: idx, label: mfScreen?.label || fallbackName });
    idx++;
  }
  return slots;
}

function renderScreenSlotsUI(slots) {
  const badge = $("screenCountBadge");
  const listEl = $("screenSlotsList");
  const uploadLbl = $("uploadBtnLabel");

  badge.textContent = slots.length ? `${slots.length} ${slots.length === 1 ? "экран" : "экрана"}` : "—";
  listEl.innerHTML = "";
  if (state.activeSlot >= slots.length) state.activeSlot = 0;

  if (!slots.length) {
    uploadLbl.textContent = "Загрузить фото на экран";
    renderTransformUI();
    return;
  }

  for (const s of slots) {
    const tr = getSlotTransform(s.index);
    const isAct = s.index === state.activeSlot;

    const card = document.createElement("div");
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    card.className = "slot-card" + (isAct ? " active" : "");

    const left = document.createElement("div");
    left.className = "slot-left";

    const num = document.createElement("div");
    num.className = "slot-num";
    num.textContent = String(s.index + 1);

    const meta = document.createElement("div");
    meta.className = "slot-meta";

    const title = document.createElement("div");
    title.className = "slot-title";
    title.textContent = s.label;

    const sub = document.createElement("div");
    sub.className = "slot-sub";
    sub.textContent = tr.photoName ? `Фото: ${tr.photoName}` : "Стандартный макет (нажмите для выбора)";

    meta.appendChild(title);
    meta.appendChild(sub);
    left.appendChild(num);
    left.appendChild(meta);

    const quickUpload = document.createElement("div");
    quickUpload.setAttribute("role", "button");
    quickUpload.setAttribute("tabindex", "0");
    quickUpload.className = "slot-upload-btn";
    quickUpload.textContent = "Фото…";
    bindButton(quickUpload, async () => {
      state.activeSlot = s.index;
      renderScreenSlotsUI(slots);
      await handleUploadPhoto(s.index);
    });

    card.appendChild(left);
    card.appendChild(quickUpload);
    card.addEventListener("pointerdown", () => card.classList.add("is-pressed"));
    const clearCardPress = () => card.classList.remove("is-pressed");
    card.addEventListener("pointerup", clearCardPress);
    card.addEventListener("pointercancel", clearCardPress);
    card.addEventListener("pointerleave", clearCardPress);
    card.addEventListener("click", () => {
      state.activeSlot = s.index;
      renderScreenSlotsUI(slots);
    });
    listEl.appendChild(card);
  }

  const activeObj = slots[state.activeSlot];
  uploadLbl.textContent = slots.length > 1 ? `Загрузить фото · ${activeObj.label}` : "Загрузить фото на экран";
  renderTransformUI();
}

function renderTransformUI() {
  const tr = getSlotTransform(state.activeSlot);
  for (const btn of document.querySelectorAll("#fitSegmented .seg-btn")) {
    btn.classList.toggle("active", btn.dataset.fit === tr.fitMode);
  }
  $("fitModeHint").textContent = tr.fitMode === "fit" ? "целиком с полями" : "без пустых краёв";

  const pct = ((clamp(tr.zoom, ZOOM_MIN, ZOOM_MAX) - ZOOM_MIN) / (ZOOM_MAX - ZOOM_MIN)) * 100;
  $("zoomFill").style.width = `${pct}%`;
  $("zoomThumb").style.left = `${pct}%`;
  $("zoomValLabel").textContent = `${tr.zoom}%`;
}

async function handleUploadPhoto(explicitSlot = null) {
  if (!state.isRifbarDoc) {
    setStatus("Сначала выберите сцену RIFBAR", true);
    return;
  }
  const doc = app.activeDocument;
  if (!doc) return;
  const slotIdx = typeof explicitSlot === "number" ? explicitSlot : state.activeSlot;

  try {
    const file = await fs.getFileForOpening({
      types: ["png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff", "psd"],
    });
    if (!file) return;

    setStatus(`Читаю ${file.name}…`);
    const srcObj = await decodeImageEntryInMemory(file);
    if (!srcObj) throw new Error("Не удалось декодировать изображение");

    state.slotSourceCache[`${doc.id}_${slotIdx}`] = srcObj;
    const tr = getSlotTransform(slotIdx);
    tr.zoom = 100;
    tr.rotSteps90 = 0;
    tr.flipH = false;
    tr.flipV = false;
    tr.photoName = file.name;
    renderScreenSlotsUI(detectScreenSlots(doc));

    setStatus(`Встраиваю ${file.name} на экран ${slotIdx + 1}…`);
    await runModal(`Фото на экран ${slotIdx + 1}`, async () => {
      await renderSlotInMemoryToDoc(doc, slotIdx, srcObj, tr, true);
    });
    setStatus(`Экран ${slotIdx + 1}: загружено ${file.name}`);
  } catch (err) {
    setStatus(`Ошибка загрузки фото: ${formatErr(err)}`, true);
  }
}

async function applyScreenManipulation(kind, arg) {
  if (!state.isRifbarDoc) {
    setStatus("Сначала откройте сцену RIFBAR", true);
    return;
  }
  const doc = app.activeDocument;
  if (!doc) return;
  const slotIdx = state.activeSlot;
  const tr = getSlotTransform(slotIdx);

  if (kind === "reset") {
    tr.fitMode = "fill";
    tr.zoom = 100;
    tr.rotSteps90 = 0;
    tr.flipH = false;
    tr.flipV = false;
  } else if (kind === "rotate") {
    const step = arg < 0 ? -1 : 1;
    tr.rotSteps90 = (((tr.rotSteps90 + step) % 4) + 4) % 4;
  } else if (kind === "flipH") {
    tr.flipH = !tr.flipH;
  } else if (kind === "flipV") {
    tr.flipV = !tr.flipV;
  }

  renderTransformUI();
  setStatus(`Экран ${slotIdx + 1}: обновляю…`);

  try {
    const srcObj = await ensureSlotSourceBuffer(doc, slotIdx);
    await runModal(`Экран ${slotIdx + 1} (${kind})`, async (executionContext) => {
      let sid = null;
      try {
        sid = await executionContext.hostControl.suspendHistory({
          documentID: doc.id,
          name: `Экран ${slotIdx + 1} (${kind})`,
        });
      } catch (e) {}
      try {
        await renderSlotInMemoryToDoc(doc, slotIdx, srcObj, tr, false);
      } finally {
        if (sid !== null) {
          try { await executionContext.hostControl.resumeHistory(sid); } catch (e) {}
        }
      }
    });
    setStatus(`Экран ${slotIdx + 1}: готово`);
  } catch (err) {
    setStatus(`Ошибка трансформации: ${formatErr(err)}`, true);
  }
}

function scheduleZoomApply(slotIdx) {
  if (!state.isRifbarDoc) return;
  if (state.zoomApplying) {
    state.zoomQueuedSlot = slotIdx;
    return;
  }
  const doc = app.activeDocument;
  if (!doc) return;
  state.zoomApplying = true;
  const trSnap = { ...getSlotTransform(slotIdx) };

  ensureSlotSourceBuffer(doc, slotIdx)
    .then((srcObj) =>
      runModal(`Масштаб экрана ${slotIdx + 1}`, async (executionContext) => {
        let sid = null;
        try {
          sid = await executionContext.hostControl.suspendHistory({
            documentID: doc.id,
            name: `Масштаб экрана ${slotIdx + 1}`,
          });
        } catch (e) {}
        try {
          await renderSlotInMemoryToDoc(doc, slotIdx, srcObj, trSnap, false);
        } finally {
          if (sid !== null) {
            try { await executionContext.hostControl.resumeHistory(sid); } catch (e) {}
          }
        }
      })
    )
    .catch((err) => {
      setStatus(`Ошибка масштаба: ${formatErr(err)}`, true);
    })
    .finally(() => {
      state.zoomApplying = false;
      if (state.zoomQueuedSlot !== null) {
        const nextSlot = state.zoomQueuedSlot;
        state.zoomQueuedSlot = null;
        scheduleZoomApply(nextSlot);
      }
    });
}

// ---------------- Quick Export ----------------

async function handleExport(fmt) {
  const doc = app.activeDocument;
  if (!doc) {
    setStatus("Нет открытого документа", true);
    return;
  }
  const baseName = doc.title.replace(/\.(psd|psb)$/i, "");
  const ext = fmt === "jpg" ? "jpg" : "png";

  try {
    const outFile = await fs.getFileForSaving(`${baseName}_render.${ext}`, { types: [ext] });
    if (!outFile) return;

    setStatus(`Экспортирую ${ext.toUpperCase()}…`);
    const tok = fs.createSessionToken(outFile);

    await runModal(`Экспорт ${ext.toUpperCase()}`, async () => {
      const dup = await doc.duplicate(`${baseName}_export_tmp`, true);
      app.activeDocument = dup;
      try {
        if (dup.bitsPerChannel !== constants.BitsPerChannelType.EIGHT) {
          await playChecked([{ _obj: "convertMode", depth: 8, merge: true }], "to8bit");
        }
        if (fmt === "jpg") {
          await playChecked(
            [
              {
                _obj: "save",
                as: {
                  _obj: "JPEG",
                  extendedQuality: 12,
                  matteColor: { _enum: "matteColor", _value: "none" },
                },
                in: { _path: tok, _kind: "local" },
                copy: true,
                lowerCase: true,
              },
            ],
            "saveJPG"
          );
        } else {
          await playChecked(
            [
              {
                _obj: "save",
                as: {
                  _obj: "PNGFormat",
                  method: { _enum: "PNGMethod", _value: "moderate" },
                  PNGInterlaceType: { _enum: "PNGInterlaceType", _value: "PNGInterlaceNone" },
                },
                in: { _path: tok, _kind: "local" },
                copy: true,
                lowerCase: true,
              },
            ],
            "savePNG"
          );
        }
      } finally {
        await dup.closeWithoutSaving();
        app.activeDocument = doc;
      }
    });
    setStatus(`Сохранено: ${outFile.name}`);
  } catch (err) {
    setStatus(`Ошибка экспорта: ${formatErr(err)}`, true);
  }
}

// ---------------- Document Sync ----------------

async function syncFromActiveDocument() {
  const doc = app.activeDocument;
  const label = $("activeDocLabel");
  if (!doc) {
    state.isRifbarDoc = false;
    state.activeSlug = null;
    state.activeManifest = null;
    label.textContent = "Выберите сцену или откройте PSD";
    updateSceneStripActive();
    renderScreenSlotsUI([]);
    return;
  }

  const accColor = findLayerRecursive(doc, "RIFBAR_ACCENT_COLOR");
  const scrRoot = findLayerRecursive(doc, "RIFBAR_SCREENS_ROOT");
  state.isRifbarDoc = Boolean(accColor && scrRoot);
  state.activeSlug = inferSlugFromDoc(doc);
  state.activeManifest = await loadManifestForSlug(state.activeSlug);

  label.textContent = doc.title;
  updateSceneStripActive();

  if (!state.isRifbarDoc) {
    renderScreenSlotsUI([]);
    setStatus("Выберите сцену RIFBAR выше или добавьте папку");
    return;
  }

  const slots = detectScreenSlots(doc);
  renderScreenSlotsUI(slots);
  await readAccentStateFromDoc(doc);
  setStatus(`Готов: ${doc.title}`);
}

// ---------------- Sliders & Event Wiring ----------------

function bindPointerSlider(sliderEl, minVal, maxVal, onInput, onCommit) {
  if (!sliderEl) return;
  let dragging = false;

  const updateFromClientX = (clientX, commit = false) => {
    const rect = sliderEl.getBoundingClientRect();
    if (rect.width <= 0) return;
    const t = clamp((clientX - rect.left) / rect.width, 0, 1);
    const val = minVal + t * (maxVal - minVal);
    onInput(val);
    if (commit && onCommit) onCommit(val);
  };

  sliderEl.addEventListener("pointerdown", (e) => {
    dragging = true;
    try { sliderEl.setPointerCapture(e.pointerId); } catch (err) {}
    updateFromClientX(e.clientX, false);
  });

  sliderEl.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    updateFromClientX(e.clientX, false);
  });

  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    try { sliderEl.releasePointerCapture(e.pointerId); } catch (err) {}
    updateFromClientX(e.clientX, true);
  };

  sliderEl.addEventListener("pointerup", endDrag);
  sliderEl.addEventListener("pointercancel", endDrag);
}

function buildSwatches() {
  const row = $("swatchesRow");
  row.innerHTML = "";
  for (const hex of SWATCH_COLORS) {
    const btn = document.createElement("div");
    btn.setAttribute("role", "button");
    btn.setAttribute("tabindex", "0");
    btn.className = "swatch" + (hex === state.accent.hex ? " active" : "");
    btn.dataset.hex = hex;
    btn.style.background = hex;
    btn.title = hex;
    bindButton(btn, () => {
      const rgb = parseHex(hex);
      if (rgb) setAccentFromRgb(rgb.r, rgb.g, rgb.b, true);
    });
    row.appendChild(btn);
  }
}

function wireEvents() {
  bindButton($("btnRefresh"), () => syncFromActiveDocument());
  bindButton($("btnOpenCustom"), () => openCustomFile());
  bindButton($("btnAddCollection"), () => handleAddCollectionFolder());
  bindButton($("btnRescanCollection"), () => handleRescanActiveCollection());

  if ($("collectionSelect")) {
    $("collectionSelect").addEventListener("change", (e) => {
      state.activeCollectionId = e.target.value;
      localStorage.setItem(STORAGE_ACTIVE_COL_KEY, state.activeCollectionId);
      renderSceneStrip();
      const col = getActiveCollection();
      if (col) setStatus(`Коллекция: ${col.name}`);
    });
  }

  bindButton($("btnUploadPhoto"), () => handleUploadPhoto());

  for (const btn of document.querySelectorAll("#fitSegmented .seg-btn")) {
    bindButton(btn, async () => {
      const tr = getSlotTransform(state.activeSlot);
      tr.fitMode = btn.dataset.fit === "fit" ? "fit" : "fill";
      renderTransformUI();
      await applyScreenManipulation("fit");
    });
  }

  bindButton($("btnRotLeft"), () => applyScreenManipulation("rotate", -90));
  bindButton($("btnRotRight"), () => applyScreenManipulation("rotate", 90));
  bindButton($("btnFlipH"), () => applyScreenManipulation("flipH"));
  bindButton($("btnFlipV"), () => applyScreenManipulation("flipV"));
  bindButton($("btnResetTransform"), () => applyScreenManipulation("reset"));

  bindPointerSlider(
    $("zoomSlider"),
    ZOOM_MIN,
    ZOOM_MAX,
    (v) => {
      const tr = getSlotTransform(state.activeSlot);
      tr.zoom = Math.round(v);
      renderTransformUI();
      scheduleZoomApply(state.activeSlot);
    },
    () => scheduleZoomApply(state.activeSlot)
  );

  bindPointerSlider(
    $("hueSlider"),
    0,
    360,
    (v) => setAccentFromHsv(v, state.accent.s, true),
    (v) => setAccentFromHsv(v, state.accent.s, true)
  );

  bindPointerSlider(
    $("satSlider"),
    0,
    100,
    (v) => setAccentFromHsv(state.accent.h, v, true),
    (v) => setAccentFromHsv(state.accent.h, v, true)
  );

  bindPointerSlider(
    $("intSlider"),
    0,
    INTENSITY_MAX,
    (v) => {
      state.accent.intensity = Math.round(v);
      renderAccentUI();
      scheduleAccentApply();
    },
    (v) => {
      state.accent.intensity = Math.round(v);
      renderAccentUI();
      scheduleAccentApply();
    }
  );

  bindPointerSlider(
    $("shadowSlider"),
    SHADOW_MIN,
    SHADOW_MAX,
    (v) => {
      state.accent.shadowToe = Math.round(v);
      renderAccentUI();
      scheduleAccentApply();
    },
    (v) => {
      state.accent.shadowToe = Math.round(v);
      renderAccentUI();
      scheduleAccentApply();
    }
  );

  bindButton($("btnResetShadow"), () => {
    state.accent.shadowToe = 0;
    renderAccentUI();
    scheduleAccentApply();
  });

  const commitHex = () => {
    const parsed = parseHex($("inputHex").value);
    if (parsed) setAccentFromRgb(parsed.r, parsed.g, parsed.b, true);
    else renderAccentUI();
  };
  $("inputHex").addEventListener("change", commitHex);
  $("inputHex").addEventListener("keydown", (e) => {
    if (e.key === "Enter") commitHex();
  });

  const commitRgb = () => {
    const r = Number($("inputR").value);
    const g = Number($("inputG").value);
    const b = Number($("inputB").value);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      setAccentFromRgb(r, g, b, true);
    }
  };
  $("inputR").addEventListener("change", commitRgb);
  $("inputG").addEventListener("change", commitRgb);
  $("inputB").addEventListener("change", commitRgb);

  bindButton($("toggleBleed"), () => {
    state.accent.bleed = !state.accent.bleed;
    renderAccentUI();
    scheduleAccentApply();
  });

  bindButton($("btnExportPng"), () => handleExport("png"));
  bindButton($("btnExportJpg"), () => handleExport("jpg"));

  try {
    action.addNotificationListener(["open", "close", "select", "save"], () => {
      syncFromActiveDocument();
    });
  } catch (e) {}
}

async function init() {
  buildSwatches();
  renderAccentUI();
  renderTransformUI();
  wireEvents();
  await initCollections();
  await syncFromActiveDocument();
}

init();
