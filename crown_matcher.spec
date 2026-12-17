# PyInstaller recipe for Crown Matcher.exe - used by "Build Crown Matcher.bat".
# One-folder build: starts faster and trips antivirus less often than a single-file exe.
# Bundles Tesseract OCR from TESSERACT_DIR when present (only the experimental nesting-report
# reader needs it; the program builds and runs without it).
# -*- mode: python -*-
import glob
import os

tess_dir = os.environ.get("TESSERACT_DIR", r"C:\Program Files\Tesseract-OCR")
tess = []
if os.path.isfile(os.path.join(tess_dir, "tesseract.exe")):
    tess.append((os.path.join(tess_dir, "tesseract.exe"), "tesseract"))
    tess += [(f, "tesseract") for f in glob.glob(os.path.join(tess_dir, "*.dll"))]
    for name in ("eng.traineddata", "osd.traineddata"):
        f = os.path.join(tess_dir, "tessdata", name)
        if os.path.isfile(f):
            tess.append((f, "tesseract/tessdata"))
    if os.path.isdir(os.path.join(tess_dir, "tessdata", "configs")):
        tess.append((os.path.join(tess_dir, "tessdata", "configs"), "tesseract/tessdata/configs"))
else:
    print("NOTE: Tesseract not found in", tess_dir, "- the experimental nesting-report reader will need it installed")

a = Analysis(
    ["crown_matcher_app.py"],
    pathex=["."],
    datas=[("crown_matcher_ui.html", "."), ("fonts/DMSans.ttf", "fonts"), ("fonts/OFL-DMSans.txt", "fonts"),
           ("branding/catalis_logo_dark.png", "branding")] + tess,
    hiddenimports=["tkinter", "tkinter.filedialog", "pypdf", "pygrabber", "pygrabber.dshow_graph", "comtypes", "comtypes.client"],
    excludes=["matplotlib", "pandas", "IPython", "PyQt5", "PyQt6", "PySide2", "PySide6",
              "notebook", "pytest", "sklearn", "skimage", "torch", "tensorflow"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Crown Matcher",
    icon="crown_matcher.ico",
    console=True,        # the small window that keeps the app running; close it to quit
    upx=False,           # UPX compression is a common cause of antivirus false alarms
)
coll = COLLECT(exe, a.binaries, a.datas, name="Crown Matcher", upx=False)
