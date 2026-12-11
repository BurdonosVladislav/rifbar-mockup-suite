// RIFBAR AE Studio v1.1.0 — Dockable After Effects Panel (AE 2022 - 2026)
// Works docked in Window -> RIFBAR_AE_Studio.jsx or standalone via File -> Scripts -> Run Script File

(function rifbarAEStudio(thisObj) {
    var SETTINGS_SEC = "RIFBAR_AE_Studio";
    var SETTINGS_COLS = "collections_v1";
    var DEFAULT_ROOT = "D:/Работа/RIFBAR/2026_3D_MOCKUPS";

    function readText(fileObj) {
        if (!fileObj || !fileObj.exists) return null;
        fileObj.encoding = "UTF-8";
        fileObj.open("r");
        var s = fileObj.read();
        fileObj.close();
        return s;
    }

    function parseJSONSafe(str) {
        try { return eval("(" + str + ")"); } catch (e) { return null; }
    }

    function hexToNorm(hex) {
        var c = String(hex || "#FF2107").replace("#", "");
        if (c.length === 3) c = c[0]+c[0]+c[1]+c[1]+c[2]+c[2];
        if (!/^[0-9a-fA-F]{6}$/.test(c)) return null;
        return [
            parseInt(c.substring(0, 2), 16) / 255.0,
            parseInt(c.substring(2, 4), 16) / 255.0,
            parseInt(c.substring(4, 6), 16) / 255.0,
            1.0
        ];
    }

    function normToHex(rgba) {
        function b2(v) {
            var n = Math.max(0, Math.min(255, Math.round(v * 255)));
            var s = n.toString(16).toUpperCase();
            return s.length < 2 ? "0" + s : s;
        }
        return "#" + b2(rgba[0]) + b2(rgba[1]) + b2(rgba[2]);
    }

    // ---------- Collections Scanner ----------
    function scanFolderForScenes(rootPath) {
        var f = new Folder(rootPath);
        if (!f.exists) return [];
        var candidates = [];

        var colJson = new File(f.fsName + "/collection.json");
        if (colJson.exists) {
            var parsed = parseJSONSafe(readText(colJson));
            if (parsed && parsed.scenes && parsed.scenes.length) {
                var pkgSub = parsed.packages_subdir || "Mockup_Packages";
                var basePkgDir = new Folder(f.fsName + "/" + pkgSub);
                if (!basePkgDir.exists) basePkgDir = f;
                for (var i = 0; i < parsed.scenes.length; i++) {
                    var sc = parsed.scenes[i];
                    var dirPath = basePkgDir.fsName + "/" + (sc.package_dir || sc.slug);
                    var mfFile = new File(dirPath + "/mockup.json");
                    if (mfFile.exists) {
                        var mf = parseJSONSafe(readText(mfFile));
                        if (mf) { mf._pkgDir = dirPath; candidates.push(mf); }
                    }
                }
                if (candidates.length) return candidates;
            }
        }

        // Scan Mockup_Packages/* or immediate subdirs
        var searchDirs = [new Folder(f.fsName + "/Mockup_Packages"), f];
        for (var d = 0; d < searchDirs.length; d++) {
            var sd = searchDirs[d];
            if (!sd.exists) continue;
            var children = sd.getFiles();
            for (var j = 0; j < children.length; j++) {
                if (!(children[j] instanceof Folder)) continue;
                var mFile = new File(children[j].fsName + "/mockup.json");
                if (mFile.exists) {
                    var mfObj = parseJSONSafe(readText(mFile));
                    if (mfObj) {
                        mfObj._pkgDir = children[j].fsName;
                        candidates.push(mfObj);
                    }
                }
            }
            if (candidates.length) return candidates;
        }
        return candidates;
    }

    function loadSavedCollections() {
        var cols = [];
        try {
            if (app.settings.haveSetting(SETTINGS_SEC, SETTINGS_COLS)) {
                var raw = app.settings.getSetting(SETTINGS_SEC, SETTINGS_COLS);
                var arr = parseJSONSafe(raw);
                if (arr && arr.length) cols = arr;
            }
        } catch (e) {}

        var hasDef = false;
        for (var i = 0; i < cols.length; i++) {
            if (cols[i].path === DEFAULT_ROOT) hasDef = true;
        }
        if (!hasDef && (new Folder(DEFAULT_ROOT)).exists) {
            cols.unshift({ name: "2026_3D_MOCKUPS (По умолчанию)", path: DEFAULT_ROOT });
        }
        return cols;
    }

    function saveCollections(cols) {
        try {
            // Simple JSON serializer for array of {name, path}
            var parts = [];
            for (var i = 0; i < cols.length; i++) {
                var n = String(cols[i].name).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
                var p = String(cols[i].path).replace(/\\/g, "/").replace(/"/g, '\\"');
                parts.push('{"name":"' + n + '","path":"' + p + '"}');
            }
            app.settings.saveSetting(SETTINGS_SEC, SETTINGS_COLS, "[" + parts.join(",") + "]");
        } catch (e) {}
    }

    // ---------- Active RIFBAR Comp Helpers ----------
    function findControlLayer(comp) {
        if (!comp || !(comp instanceof CompItem)) return null;
        try { return comp.layer("CONTROL · RIFBAR STUDIO"); } catch (e) { return null; }
    }

    function getActiveMasterComp() {
        var act = app.project ? app.project.activeItem : null;
        if (act && act instanceof CompItem && findControlLayer(act)) return act;
        // Search open comps
        if (app.project) {
            for (var i = 1; i <= app.project.numItems; i++) {
                var it = app.project.item(i);
                if (it instanceof CompItem && findControlLayer(it)) return it;
            }
        }
        return null;
    }

    function getCompScreenSlots(masterComp) {
        var res = [];
        if (!masterComp) return res;
        for (var i = 1; i <= masterComp.numLayers; i++) {
            var lyr = masterComp.layer(i);
            if (lyr.name.indexOf("RIFBAR_SCREEN_SLOT_") === 0 && lyr.source instanceof CompItem) {
                var idx = parseInt(lyr.name.replace("RIFBAR_SCREEN_SLOT_", ""), 10);
                res.push({ index: idx, comp: lyr.source, name: lyr.source.name });
            }
        }
        res.sort(function (a, b) { return a.index - b.index; });
        return res;
    }

    function getOrFindPhotoLayer(scrComp) {
        if (!scrComp) return null;
        try {
            var p = scrComp.layer("RIFBAR_PHOTO");
            if (p) return p;
        } catch (e) {}
        for (var i = 1; i <= scrComp.numLayers; i++) {
            var l = scrComp.layer(i);
            if (l.name !== "RIFBAR_SCREEN_BG") return l;
        }
        return null;
    }

    function fitLayerInScreenComp(scrComp, lyr, mode) {
        if (!scrComp || !lyr) return;
        var cw = scrComp.width;
        var ch = scrComp.height;
        var lw = Math.max(1, lyr.width);
        var lh = Math.max(1, lyr.height);
        var curScale = lyr.transform.scale.value;
        var sxSign = curScale[0] < 0 ? -1 : 1;
        var sySign = curScale[1] < 0 ? -1 : 1;
        var rot = Math.abs(Math.round(lyr.transform.rotation.value)) % 180;
        var effW = rot === 90 ? lh : lw;
        var effH = rot === 90 ? lw : lh;
        var ratio = mode === "fit" ? Math.min(cw / effW, ch / effH) : Math.max(cw / effW, ch / effH);
        var pct = ratio * 100.0;
        lyr.transform.scale.setValue([pct * sxSign, pct * sySign]);
        lyr.transform.position.setValue([cw * 0.5, ch * 0.5]);
    }

    // ---------- Build ScriptUI ----------
    var win = (thisObj instanceof Panel) ? thisObj : new Window("palette", "RIFBAR AE Studio v1.1", undefined, { resizeable: true });
    win.orientation = "column";
    win.alignChildren = ["fill", "top"];
    win.spacing = 8;
    win.margins = 10;

    // 1. Collection Picker
    var pCol = win.add("panel", undefined, "Коллекция и сцены");
    pCol.orientation = "column";
    pCol.alignChildren = ["fill", "top"];
    pCol.spacing = 6;
    pCol.margins = 10;

    var rowCol = pCol.add("group");
    rowCol.orientation = "row";
    rowCol.alignChildren = ["fill", "center"];
    var ddCol = rowCol.add("dropdownlist", undefined, []);
    ddCol.alignment = ["fill", "center"];
    var btnAddCol = rowCol.add("button", undefined, "+ Папка");
    btnAddCol.preferredSize = [68, 24];

    var ddScene = pCol.add("dropdownlist", undefined, []);
    ddScene.alignment = ["fill", "center"];

    var previewGrp = pCol.add("group");
    previewGrp.orientation = "column";
    previewGrp.alignChildren = ["center", "center"];
    var imgPreview = previewGrp.add("image", undefined, undefined);
    imgPreview.preferredSize = [240, 108];

    var btnBuildScene = pCol.add("button", undefined, "Собрать / Открыть сцену (32-bit Linear EXR)");
    btnBuildScene.preferredSize.height = 28;

    // 2. Multi-Screen Editor
    var pScr = win.add("panel", undefined, "Экраны сцены");
    pScr.orientation = "column";
    pScr.alignChildren = ["fill", "top"];
    pScr.spacing = 6;
    pScr.margins = 10;

    var ddScreen = pScr.add("dropdownlist", undefined, []);
    var btnUploadMedia = pScr.add("button", undefined, "Загрузить фото / видео на экран…");
    btnUploadMedia.preferredSize.height = 28;

    var rowFit = pScr.add("group");
    rowFit.orientation = "row";
    rowFit.alignChildren = ["fill", "center"];
    var btnFill = rowFit.add("button", undefined, "Заполнить (Fill)");
    var btnFit  = rowFit.add("button", undefined, "Вписать (Fit)");

    var rowRot = pScr.add("group");
    rowRot.orientation = "row";
    rowRot.alignChildren = ["fill", "center"];
    var btnRotL  = rowRot.add("button", undefined, "-90°");
    var btnRotR  = rowRot.add("button", undefined, "+90°");
    var btnFlipH = rowRot.add("button", undefined, "Флип Г");
    var btnFlipV = rowRot.add("button", undefined, "Флип В");

    var rowZoom = pScr.add("group");
    rowZoom.orientation = "row";
    rowZoom.add("statictext", undefined, "Масштаб %:");
    var sldZoom = rowZoom.add("slider", undefined, 100, 30, 300);
    sldZoom.alignment = ["fill", "center"];
    var txtZoom = rowZoom.add("statictext", undefined, "100%");
    txtZoom.characters = 5;

    // 3. Accent Light & Shadow Floor
    var pAcc = win.add("panel", undefined, "Акцентный свет и тени");
    pAcc.orientation = "column";
    pAcc.alignChildren = ["fill", "top"];
    pAcc.spacing = 6;
    pAcc.margins = 10;

    var rowHex = pAcc.add("group");
    rowHex.orientation = "row";
    rowHex.add("statictext", undefined, "HEX:");
    var edtHex = rowHex.add("edittext", undefined, "#FF2107");
    edtHex.characters = 8;
    var btnSetHex = rowHex.add("button", undefined, "Применить");

    var rowPresets = pAcc.add("group");
    rowPresets.orientation = "row";
    rowPresets.spacing = 4;
    var presets = [
        ["Red", "#FF2107"], ["Amb", "#FF7A00"], ["Grn", "#00D67A"],
        ["Cyn", "#00C8FF"], ["Blu", "#0A66FF"], ["Vlt", "#7B2CFF"], ["Wht", "#FFFFFF"]
    ];
    for (var p = 0; p < presets.length; p++) {
        (function (lbl, hx) {
            var b = rowPresets.add("button", undefined, lbl);
            b.preferredSize = [34, 22];
            b.onClick = function () {
                edtHex.text = hx;
                applyAccentColorHex(hx);
            };
        })(presets[p][0], presets[p][1]);
    }

    function addSliderRow(parent, label, minV, maxV, defV, onChangeFn) {
        var g = parent.add("group");
        g.orientation = "row";
        g.alignChildren = ["left", "center"];
        var l = g.add("statictext", undefined, label);
        l.preferredSize = [95, 18];
        var s = g.add("slider", undefined, defV, minV, maxV);
        s.alignment = ["fill", "center"];
        var v = g.add("statictext", undefined, String(defV));
        v.characters = 5;
        s.onChanging = function () {
            var val = Math.round(s.value);
            v.text = String(val);
            onChangeFn(val);
        };
        s.onChange = s.onChanging;
        return { slider: s, valLabel: v };
    }

    var uiInt = addSliderRow(pAcc, "Акцент %:", 0, 250, 100, function (val) { setControlSlider("Accent Intensity %", val); });
    var uiBlk = addSliderRow(pAcc, "Чёрный (Тени):", -50, 50, 0, function (val) { setControlSlider("Black Floor (Shadow Toe)", val); });
    var uiGls = addSliderRow(pAcc, "Стекло %:", 0, 150, 85, function (val) { setControlSlider("Glass Reflection %", val); });
    var uiBld = addSliderRow(pAcc, "Отсвет %:", 0, 100, 0, function (val) { setControlSlider("Glass Accent Bleed %", val); });

    var btnSync = win.add("button", undefined, "Обновить связь с активной композицией");
    var lblStatus = win.add("statictext", undefined, "Готов к работе");

    // ---------- State & Actions ----------
    var collections = [];
    var currentScenes = [];
    var currentSlots = [];

    function setControlSlider(fxName, val) {
        var mc = getActiveMasterComp();
        var ctrl = findControlLayer(mc);
        if (!ctrl) return;
        try {
            ctrl.property("ADBE Effect Group").property(fxName).property("ADBE Slider Control-0001").setValue(val);
        } catch (e) {}
    }

    function applyAccentColorHex(hex) {
        var rgba = hexToNorm(hex);
        if (!rgba) return;
        var mc = getActiveMasterComp();
        var ctrl = findControlLayer(mc);
        if (!ctrl) { lblStatus.text = "Нет активной сцены RIFBAR"; return; }
        app.beginUndoGroup("RIFBAR Accent Color");
        try {
            ctrl.property("ADBE Effect Group").property("Accent Color").property("ADBE Color Control-0001").setValue(rgba);
            lblStatus.text = "Цвет акцента: " + hex.toUpperCase();
        } finally {
            app.endUndoGroup();
        }
    }

    function populateCollections() {
        collections = loadSavedCollections();
        ddCol.removeAll();
        for (var i = 0; i < collections.length; i++) {
            ddCol.add("item", collections[i].name);
        }
        if (ddCol.items.length > 0) {
            ddCol.selection = 0;
            loadCollectionAt(0);
        } else {
            lblStatus.text = "Добавьте папку коллекции (+ Папка)";
        }
    }

    function loadCollectionAt(idx) {
        if (idx < 0 || idx >= collections.length) return;
        currentScenes = scanFolderForScenes(collections[idx].path);
        ddScene.removeAll();
        for (var i = 0; i < currentScenes.length; i++) {
            ddScene.add("item", currentScenes[i].scene_name + " (" + (currentScenes[i].screens || []).length + " экр.)");
        }
        if (ddScene.items.length > 0) {
            ddScene.selection = 0;
            updateScenePreview(0);
            lblStatus.text = "Сцен в коллекции: " + currentScenes.length;
        } else {
            lblStatus.text = "В папке не найдены mockup.json";
        }
    }

    function updateScenePreview(idx) {
        if (idx < 0 || idx >= currentScenes.length) return;
        var mf = currentScenes[idx];
        var pv = new File(mf._pkgDir + "/preview.png");
        if (pv.exists) {
            try { imgPreview.image = ScriptUI.newImage(pv); } catch (e) {}
        }
    }

    function syncFromActiveComp() {
        var mc = getActiveMasterComp();
        ddScreen.removeAll();
        currentSlots = getCompScreenSlots(mc);
        for (var i = 0; i < currentSlots.length; i++) {
            ddScreen.add("item", currentSlots[i].name);
        }
        if (ddScreen.items.length > 0) ddScreen.selection = 0;

        var ctrl = findControlLayer(mc);
        if (ctrl) {
            try {
                var fx = ctrl.property("ADBE Effect Group");
                edtHex.text = normToHex(fx.property("Accent Color").property("ADBE Color Control-0001").value);
                var vInt = Math.round(fx.property("Accent Intensity %").property("ADBE Slider Control-0001").value);
                uiInt.slider.value = vInt; uiInt.valLabel.text = String(vInt);
                var vBlk = Math.round(fx.property("Black Floor (Shadow Toe)").property("ADBE Slider Control-0001").value);
                uiBlk.slider.value = vBlk; uiBlk.valLabel.text = String(vBlk);
                var vGls = Math.round(fx.property("Glass Reflection %").property("ADBE Slider Control-0001").value);
                uiGls.slider.value = vGls; uiGls.valLabel.text = String(vGls);
                var vBld = Math.round(fx.property("Glass Accent Bleed %").property("ADBE Slider Control-0001").value);
                uiBld.slider.value = vBld; uiBld.valLabel.text = String(vBld);
            } catch (e) {}
            lblStatus.text = "Активна композиция: " + mc.name;
        } else {
            lblStatus.text = "Откройте или соберите сцену RIFBAR";
        }
    }

    function activeScreenComp() {
        if (!currentSlots.length || !ddScreen.selection) return null;
        return currentSlots[ddScreen.selection.index].comp;
    }

    // ---------- Event Listeners ----------
    ddCol.onChange = function () {
        if (ddCol.selection) loadCollectionAt(ddCol.selection.index);
    };

    ddScene.onChange = function () {
        if (ddScene.selection) updateScenePreview(ddScene.selection.index);
    };

    btnAddCol.onClick = function () {
        var f = Folder.selectDialog("Выберите папку с коллекцией RIFBAR (или Mockup_Packages)");
        if (!f) return;
        var found = scanFolderForScenes(f.fsName);
        if (!found.length) {
            alert("В выбранной папке не найдены файлы mockup.json!");
            return;
        }
        collections.push({ name: f.displayName + " (" + found.length + ")", path: f.fsName.replace(/\\/g, "/") });
        saveCollections(collections);
        populateCollections();
        ddCol.selection = collections.length - 1;
        loadCollectionAt(collections.length - 1);
    };

    btnBuildScene.onClick = function () {
        if (!ddScene.selection) return;
        var mf = currentScenes[ddScene.selection.index];
        var aeFile = new File(mf._pkgDir + "/" + (mf.ae_script || "build_ae_mockup.jsx"));
        if (!aeFile.exists) {
            alert("Скрипт сборки AE не найден:\n" + aeFile.fsName);
            return;
        }
        $.evalFile(aeFile);
        syncFromActiveComp();
    };

    btnUploadMedia.onClick = function () {
        var scComp = activeScreenComp();
        if (!scComp) { alert("Сначала соберите сцену RIFBAR."); return; }
        var mediaFile = File.openDialog("Выберите фото, PSD или видео для экрана", "*.*", false);
        if (!mediaFile) return;

        app.beginUndoGroup("RIFBAR Замена экрана");
        try {
            var old = getOrFindPhotoLayer(scComp);
            if (old) old.remove();
            var io = new ImportOptions(mediaFile);
            var item = app.project.importFile(io);
            item.parentFolder = scComp.parentFolder;
            var lyr = scComp.layers.add(item, scComp.duration);
            lyr.name = "RIFBAR_PHOTO";
            fitLayerInScreenComp(scComp, lyr, "fill");
            sldZoom.value = 100; txtZoom.text = "100%";
            lblStatus.text = "Загружено на экран: " + mediaFile.displayName;
        } catch (err) {
            alert("Ошибка импорта: " + err.toString());
        } finally {
            app.endUndoGroup();
        }
    };

    btnFill.onClick = function () {
        var scComp = activeScreenComp(), lyr = getOrFindPhotoLayer(scComp);
        if (!lyr) return;
        app.beginUndoGroup("RIFBAR Fill"); fitLayerInScreenComp(scComp, lyr, "fill"); sldZoom.value = Math.round(Math.abs(lyr.transform.scale.value[0])); txtZoom.text = sldZoom.value + "%"; app.endUndoGroup();
    };
    btnFit.onClick = function () {
        var scComp = activeScreenComp(), lyr = getOrFindPhotoLayer(scComp);
        if (!lyr) return;
        app.beginUndoGroup("RIFBAR Fit"); fitLayerInScreenComp(scComp, lyr, "fit"); sldZoom.value = Math.round(Math.abs(lyr.transform.scale.value[0])); txtZoom.text = sldZoom.value + "%"; app.endUndoGroup();
    };
    btnRotL.onClick = function () {
        var scComp = activeScreenComp(), lyr = getOrFindPhotoLayer(scComp);
        if (!lyr) return;
        app.beginUndoGroup("RIFBAR Rotate -90"); lyr.transform.rotation.setValue(lyr.transform.rotation.value - 90); fitLayerInScreenComp(scComp, lyr, "fill"); app.endUndoGroup();
    };
    btnRotR.onClick = function () {
        var scComp = activeScreenComp(), lyr = getOrFindPhotoLayer(scComp);
        if (!lyr) return;
        app.beginUndoGroup("RIFBAR Rotate +90"); lyr.transform.rotation.setValue(lyr.transform.rotation.value + 90); fitLayerInScreenComp(scComp, lyr, "fill"); app.endUndoGroup();
    };
    btnFlipH.onClick = function () {
        var lyr = getOrFindPhotoLayer(activeScreenComp());
        if (!lyr) return;
        var s = lyr.transform.scale.value;
        app.beginUndoGroup("RIFBAR Flip H"); lyr.transform.scale.setValue([-s[0], s[1]]); app.endUndoGroup();
    };
    btnFlipV.onClick = function () {
        var lyr = getOrFindPhotoLayer(activeScreenComp());
        if (!lyr) return;
        var s = lyr.transform.scale.value;
        app.beginUndoGroup("RIFBAR Flip V"); lyr.transform.scale.setValue([s[0], -s[1]]); app.endUndoGroup();
    };
    sldZoom.onChanging = function () {
        var z = Math.round(sldZoom.value);
        txtZoom.text = z + "%";
        var scComp = activeScreenComp(), lyr = getOrFindPhotoLayer(scComp);
        if (!lyr) return;
        var s = lyr.transform.scale.value;
        lyr.transform.scale.setValue([(s[0] < 0 ? -1 : 1) * z, (s[1] < 0 ? -1 : 1) * z]);
    };

    btnSetHex.onClick = function () { applyAccentColorHex(edtHex.text); };
    btnSync.onClick = function () { syncFromActiveComp(); };

    win.onResizing = win.onResize = function () { win.layout.resize(); };
    populateCollections();
    syncFromActiveComp();

    if (win instanceof Window) {
        win.center();
        win.show();
    } else {
        win.layout.layout(true);
    }
})(this);
