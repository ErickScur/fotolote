# PyInstaller spec: folder mode ("onedir"), no console window, name "Fotolote".
#   uv run --frozen pyinstaller packaging/fotolote.spec --noconfirm
# Output: dist/Fotolote/Fotolote(.exe). Everything the program needs is inside that folder.
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).resolve().parent
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
PARTS = tuple(int(n) for n in VERSION.split(".")) + (0,)
ICON = ROOT / "packaging" / "fotolote.ico"

datas = [
    (str(ROOT / "fotolote" / "static"), "fotolote/static"),
    (str(ROOT / "fotolote" / "modelos"), "fotolote/modelos"),  # face model and its licence
]
binaries = []
hiddenimports = collect_submodules("fotolote")

# rawpy carries LibRaw (native library); tifffile is pure Python but has data/metadata.
for package in ("rawpy", "tifffile"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden
# numpy and Pillow: PyInstaller has hooks; make sure their native libraries and data go along.
for package in ("numpy", "PIL"):
    datas += collect_data_files(package, excludes=["**/tests/**", "**/*.pyi"])
    binaries += collect_dynamic_libs(package)
# OpenCV (faces): the Apache 2.0 and third party licences go inside the program.
datas += collect_data_files("cv2", includes=["LICENSE*"])
hiddenimports += ["cv2"]
# `importlib.metadata` is used by the diagnostic package to read library versions.
for dist in ("rawpy", "numpy", "Pillow", "tifffile", "opencv-python-headless"):
    datas += copy_metadata(dist)

version_file = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=PARTS[:4], prodvers=PARTS[:4], mask=0x3F, flags=0x0, OS=0x40004,
                          fileType=0x1, subtype=0x0, date=(0, 0)),
        kids=[
            StringFileInfo([StringTable("041604B0", [
                StringStruct("CompanyName", "Fotolote"),
                StringStruct("FileDescription", "Fotolote - editor de fotos em lote"),
                StringStruct("FileVersion", VERSION),
                StringStruct("InternalName", "Fotolote"),
                StringStruct("OriginalFilename", "Fotolote.exe"),
                StringStruct("ProductName", "Fotolote"),
                StringStruct("ProductVersion", VERSION),
            ])]),
            VarFileInfo([VarStruct("Translation", [0x0416, 1200])]),
        ],
    )
    import tempfile

    # PyInstaller exposes the build folder to the spec as `workpath` (lowercase)
    work = globals().get("workpath") or tempfile.mkdtemp(prefix="fotolote-build-")
    version_file = str(Path(work) / "fotolote_version_info.txt")
    Path(version_file).parent.mkdir(parents=True, exist_ok=True)
    Path(version_file).write_text(str(info), encoding="utf-8")

analysis = Analysis(
    [str(ROOT / "fotolote" / "__main_app__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # tkinter: the folder chooser uses PowerShell/AppleScript, never Tk, so it is left out.
    excludes=["tkinter", "pytest", "ruff", "harness", "matplotlib", "scipy"],
    noarchive=False,
)
archive = PYZ(analysis.pure)
exe = EXE(
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="Fotolote",
    console=False,
    debug=False,
    strip=False,
    upx=False,
    icon=str(ICON) if sys.platform == "win32" else None,
    version=version_file,
)
coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="Fotolote",
)
