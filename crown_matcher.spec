# PyInstaller recipe for Crown Matcher.exe - used by "Build Crown Matcher.bat".
# One-folder build: starts faster and trips antivirus less often than a single-file exe.
# Bundles Tesseract OCR (for Oqcam's picture-only report PDFs) from TESSERACT_DIR.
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
    print("WARNING: Tesseract not found in", tess_dir, "- picture-only Oqcam reports will not be readable")

a = Analysis(
    ["crown_matcher_app.py"],
    pathex=["."],
    datas=[("crown_matcher_ui.html", "."), ("fonts/DMSans.ttf", "fonts"), ("fonts/OFL-DMSans.txt", "fonts")] + tess,
    hiddenimports=["tkinter", "tkinter.filedialog", "pypdf"],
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
