# PyInstaller recipe for Crown Matcher.exe - used by "Build Crown Matcher.bat".
# One-folder build: starts faster and trips antivirus less often than a single-file exe.
# -*- mode: python -*-

a = Analysis(
    ["crown_matcher_app.py"],
    pathex=["."],
    datas=[("crown_matcher_ui.html", ".")],          # the interface, read from the bundle at run time
    hiddenimports=["tkinter", "tkinter.filedialog"],  # native Browse dialog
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
