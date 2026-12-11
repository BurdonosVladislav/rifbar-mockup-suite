# RIFBAR Mockup Suite v1.1.0

Единый профессиональный пайплайн подготовки и редактирования 3D-мокапов (**Blender 5.2**, **Cinema 4D 2026/2027**, **Adobe Photoshop 2026 UXP**, **Adobe After Effects 2026**).

Пайплайн рендерит физически разделённые световые пассы (**Neutral Base**, **Studio AR Glass Reflection**, **Pure-White Accent Light Pass**, **3D UV Screen Masks & Homography Corners**) в **16-bit Half-Float Linear EXR** + **16-bit AgX PNG**, автоматически собирая готовые **Master PSD** для Photoshop и **32-bit Linear композиции** для After Effects.

---

## Состав репозитория и релизов

| Модуль | Папка исходников | Файл релиза (`Releases`) | Назначение |
| :--- | :--- | :--- | :--- |
| **Photoshop Plugin (UXP)** | `photoshop-uxp/RIFBAR_Mockup_Studio/` | `RIFBAR_Photoshop_Studio_v1.1.0.ccx` | Нативная UXP-панель (Apple HIG): универсальный выбор коллекций, бесшовная (zero-flicker) замена экранов с 3D-перспективой в памяти, смена цвета акцентного света и глубины чёрного (`Shadow Toe`). |
| **After Effects Panel** | `after-effects/RIFBAR_AE_Studio.jsx` | `RIFBAR_AfterEffects_Studio_v1.1.0.zip` | Докируемая панель ScriptUI для AE 2025/2026: сканер коллекций, сборка 32-bit Linear EXR композиций в 1 клик, замена экранов на фото/видео с 3D Corner Pin, управление светом и тенями. |
| **Blender 5.2 Add-on** | `blender-addon/rifbar_mockup_bridge.py` | `RIFBAR_Blender_Bridge_v1.1.0.zip` | Разметка ролей (`SCREEN`, `GLASS`, `ACCENT`), изолированный Holdout-рендер чистого студийного блика стекла без шума на фасках, одновременный экспорт пакетов под PS и AE (`EXR` + `PNG` + `mockup.json` + `build_ae_mockup.jsx` + `collection.json`). |
| **Cinema 4D 2026/2027** | `cinema4d-plugin/rifbar_c4d_bridge/` | `RIFBAR_Cinema4D_Bridge_v1.1.0.zip` | Аналогичный мост для Cinema 4D 2026 & 2027 с поддержкой **Redshift** и **Standard / Physical**: теги ролей, расчёт 3D-углов экранов, автономная сборка слоёного `.psd`, Linear `.exr` и `build_ae_mockup.jsx`. |

---

## Установка аддонов

### 1. Adobe Photoshop 2026 (`RIFBAR Mockup Studio`)
1. Дважды кликните по файлу **`RIFBAR_Photoshop_Studio_v1.1.0.ccx`** (откроется установщик Creative Cloud / Unified Plugin Installer) **или** установите через терминал:
   ```powershell
   & "C:\Program Files\Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe" /install "путь\к\RIFBAR_Photoshop_Studio_v1.1.0.ccx"
   ```
2. В Photoshop откройте **Plugins → RIFBAR Mockup Studio → RIFBAR Mockups**.
3. Нажмите **`+ Папка`** и укажите папку с вашей коллекцией мокапов — все сцены появятся в выпадающем списке с превью.

### 2. Adobe After Effects 2026 (`RIFBAR AE Studio`)
1. Скопируйте файл **`RIFBAR_AE_Studio.jsx`** в папку панелей After Effects:
   - Windows: `%APPDATA%\Adobe\After Effects\26.0\Scripts\ScriptUI Panels\` (или в `C:\Program Files\Adobe\Adobe After Effects 2026\Support Files\Scripts\ScriptUI Panels\`).
2. В настройках After Effects (**Edit → Preferences → Scripting & Expressions**) включите галочку **Allow Scripts to Write Files and Access Network**.
3. Откройте панель через **Window → RIFBAR_AE_Studio.jsx** и закрепите её в интерфейсе.
4. *Альтернатива без панели:* в каждой папке рендер-пакета есть готовый скрипт **`build_ae_mockup.jsx`** (**File → Scripts → Run Script File…**).

### 3. Blender 5.2 (`RIFBAR 3D -> PS/AE Mockup Bridge`)
1. В Blender откройте **Edit → Preferences → Add-ons → Install from Disk…** и выберите **`RIFBAR_Blender_Bridge_v1.1.0.zip`**.
2. Откройте боковую панель 3D-вьюпорта (**N → вкладка `RIFBAR`**):
   - Выделите экран устройства → нажмите **Mark SCREEN**;
   - Выделите стекло экрана (если отдельный меш) → **Mark GLASS** (если меш единый, аддон автоматически создаст чистый AR-блик по геометрии экрана);
   - Выделите цветные источники света и светящиеся объекты → **Mark ACCENT**;
   - Нажмите **Export Current Scene** или **Batch Export All Mockup Scenes**.

### 4. Cinema 4D 2026 & 2027 (`RIFBAR C4D -> PS/AE Mockup Bridge`)
1. Распакуйте папку **`rifbar_c4d_bridge`** из **`RIFBAR_Cinema4D_Bridge_v1.1.0.zip`** в папку плагинов Cinema 4D:
   - `%APPDATA%\Maxon\Maxon Cinema 4D 2026_...\plugins\rifbar_c4d_bridge\` (или добавьте путь в **Edit → Preferences → Plugins**).
2. Перезапустите Cinema 4D и откройте **Extensions → RIFBAR Mockup Bridge**.
3. Разметьте объекты кнопками **Tag SCREEN / Tag GLASS / Tag ACCENT** и нажмите **Export Full PS + AE Mockup Package**.

---

## Архитектура цвета (Linear EXR + Shadow Toe)

- **After Effects (32-bit Float Linear EXR):** композиция автоматически переводит проект в `32 bpc`, `sRGB IEC61966-2.1` + `Linearize Working Space = ON` и складывает `base_neutral.exr`, `accent_pass.exr` и `glass_reflection.exr` физическим режимом **`Add`**. Никаких зажатых теней или ручного переключения профилей.
- **Photoshop & AE (`Глубина чёрного / Shadow Toe`):** изолированный контроллер точки чёрного и гаммы глубоких теней работает строго под группой экранов (`RIFBAR_SCREENS_ROOT`), позволяя уплотнять или приподнимать чёрный камень и фоновый свет, не затрагивая контент на экранах устройств.
