# RIFBAR Mockup Bridge for Maxon Cinema 4D 2026 & 2027
# Installs into: <C4D User Prefs>/plugins/rifbar_c4d_bridge/

import os
import sys
import c4d
from c4d import gui, plugins, documents, storage

PLUGIN_DIR = os.path.dirname(__file__)
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

import c4d_exporter

ID_BTN_ACCENT = 1001
ID_BTN_SCREEN = 1002
ID_BTN_GLASS  = 1003
ID_BTN_CLEAR  = 1004
ID_EDT_LABEL  = 1005
ID_TXT_SUM    = 1006
ID_EDT_DIR    = 1007
ID_BTN_BROWSE = 1008
ID_COL_ACCENT = 1009
ID_BTN_EXP_2K = 1010
ID_BTN_EXP_4K = 1011


class RifbarC4DDialog(gui.GeDialog):
    def CreateLayout(self):
        self.SetTitle("RIFBAR Mockup Bridge (PS + AE)")

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 1, 0, "1. Разметка сцены")
        self.GroupBorder(c4d.BORDER_GROUP_IN)
        self.GroupBorderSpace(8, 8, 8, 8)

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 2, 0)
        self.AddButton(ID_BTN_ACCENT, c4d.BFH_SCALEFIT, initw=130, inith=24, name="Mark Accent (Свет)")
        self.AddButton(ID_BTN_SCREEN, c4d.BFH_SCALEFIT, initw=130, inith=24, name="Mark Screen (Экран)")
        self.AddButton(ID_BTN_GLASS,  c4d.BFH_SCALEFIT, initw=130, inith=24, name="Mark Glass (Стекло)")
        self.AddButton(ID_BTN_CLEAR,  c4d.BFH_SCALEFIT, initw=130, inith=24, name="Clear Tag (Снять)")
        self.GroupEnd()

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 2, 0)
        self.AddStaticText(0, c4d.BFH_LEFT, initw=95, name="Имя экрана:")
        self.AddEditText(ID_EDT_LABEL, c4d.BFH_SCALEFIT, initw=160)
        self.GroupEnd()

        self.AddStaticText(ID_TXT_SUM, c4d.BFH_SCALEFIT, name="Accents: 0 | Screens: 0 | Glass: 0")
        self.GroupEnd()

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 1, 0, "2. Экспорт (PSD + Linear EXR + AE Script)")
        self.GroupBorder(c4d.BORDER_GROUP_IN)
        self.GroupBorderSpace(8, 8, 8, 8)

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 3, 0)
        self.AddStaticText(0, c4d.BFH_LEFT, initw=60, name="Папка:")
        self.AddEditText(ID_EDT_DIR, c4d.BFH_SCALEFIT, initw=160)
        self.AddButton(ID_BTN_BROWSE, c4d.BFH_RIGHT, initw=40, name="...")
        self.GroupEnd()

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 2, 0)
        self.AddStaticText(0, c4d.BFH_LEFT, initw=120, name="Цвет акцента:")
        self.AddColorField(ID_COL_ACCENT, c4d.BFH_LEFT, initw=80, inith=20)
        self.GroupEnd()

        self.GroupBegin(0, c4d.BFH_SCALEFIT, 2, 0)
        self.AddButton(ID_BTN_EXP_2K, c4d.BFH_SCALEFIT, initw=135, inith=28, name="Export 2K (PS + AE)")
        self.AddButton(ID_BTN_EXP_4K, c4d.BFH_SCALEFIT, initw=135, inith=28, name="Export 4K (PS + AE)")
        self.GroupEnd()

        self.GroupEnd()
        return True

    def InitValues(self):
        doc = documents.GetActiveDocument()
        doc_dir = doc.GetDocumentPath() if doc else ""
        def_out = os.path.join(doc_dir, "Mockup_Packages") if doc_dir else r"D:\Работа\RIFBAR\2026_3D_MOCKUPS\Mockup_Packages"
        self.SetString(ID_EDT_DIR, def_out)
        self.SetColorField(ID_COL_ACCENT, c4d.Vector(1.0, 0.13, 0.03), 1.0, 1.0, 0)
        self.refresh_summary()
        return True

    def refresh_summary(self):
        doc = documents.GetActiveDocument()
        if not doc:
            return
        acc = scr = gls = 0
        for op in c4d_exporter.iter_objects(doc.GetFirstObject()):
            r = c4d_exporter.get_role(op)
            if r == "ACCENT":
                acc += 1
            elif r == "SCREEN":
                scr += 1
            elif r == "GLASS":
                gls += 1
        self.SetString(ID_TXT_SUM, f"Accents: {acc} | Screens: {scr} | Glass: {gls}")

    def Command(self, msg_id, msg):
        doc = documents.GetActiveDocument()
        if not doc:
            return True

        if msg_id in (ID_BTN_ACCENT, ID_BTN_SCREEN, ID_BTN_GLASS, ID_BTN_CLEAR):
            role = {
                ID_BTN_ACCENT: "ACCENT",
                ID_BTN_SCREEN: "SCREEN",
                ID_BTN_GLASS: "GLASS",
                ID_BTN_CLEAR: "NONE",
            }[msg_id]
            sel = doc.GetActiveObjects(c4d.GETACTIVEOBJECTFLAGS_CHILDREN)
            lbl = self.GetString(ID_EDT_LABEL).strip() if role == "SCREEN" else None
            doc.StartUndo()
            for op in sel:
                doc.AddUndo(c4d.UNDOTYPE_CHANGE, op)
                c4d_exporter.set_role(op, role, label=lbl or op.GetName())
            doc.EndUndo()
            c4d.EventAdd()
            self.refresh_summary()

        elif msg_id == ID_BTN_BROWSE:
            folder = storage.LoadDialog(type=c4d.FILESELECTTYPE_ANYTHING, title="Выберите папку Mockup_Packages", flags=c4d.FILESELECT_DIRECTORY)
            if folder:
                self.SetString(ID_EDT_DIR, folder)

        elif msg_id in (ID_BTN_EXP_2K, ID_BTN_EXP_4K):
            scale = 50 if msg_id == ID_BTN_EXP_2K else 100
            out_dir = self.GetString(ID_EDT_DIR).strip()
            col_data = self.GetColorField(ID_COL_ACCENT)
            col_vec = col_data.get("color", c4d.Vector(1.0, 0.13, 0.03)) if isinstance(col_data, dict) else c4d.Vector(1.0, 0.13, 0.03)
            try:
                c4d.StatusSetSpin()
                pkg_dir, _ = c4d_exporter.export_c4d_mockup_package(
                    doc, out_dir, resolution_scale=scale,
                    default_accent_rgb=(col_vec.x, col_vec.y, col_vec.z),
                )
                gui.MessageDialog(f"Готово!\nЭкспортированы PSD, Linear EXR и After Effects скрипт:\n{pkg_dir}")
            except Exception as exc:
                gui.MessageDialog(f"Ошибка экспорта RIFBAR:\n{exc}")
            finally:
                c4d.StatusClear()

        return True


class RifbarC4DCommand(plugins.CommandData):
    _dlg = None

    def Execute(self, doc):
        if self._dlg is None:
            self._dlg = RifbarC4DDialog()
        return self._dlg.Open(dlgtype=c4d.DLG_TYPE_ASYNC, pluginid=c4d_exporter.PLUGIN_ID, defaultw=320, defaulth=290)

    def RestoreLayout(self, sec_ref):
        if self._dlg is None:
            self._dlg = RifbarC4DDialog()
        return self._dlg.Restore(pluginid=c4d_exporter.PLUGIN_ID, secret=sec_ref)


if __name__ == "__main__":
    plugins.RegisterCommandPlugin(
        id=c4d_exporter.PLUGIN_ID,
        str="RIFBAR Mockup Bridge",
        info=0,
        icon=None,
        help="Tag Accent lights, Screens & Glass and export multi-pass PSD + Linear EXR + AE Script",
        dat=RifbarC4DCommand(),
    )
