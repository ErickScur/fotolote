"""F27: the packaging files say what the release process relies on (checked as text)."""

import importlib.util
import re
import tomllib
from pathlib import Path

from PIL import Image

from fotolote import launcher, update

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
SPEC = (PKG / "fotolote.spec").read_text(encoding="utf-8")
ISS = (PKG / "fotolote.iss").read_text(encoding="utf-8-sig")
CI = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
RELEASE = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
APP_ID = "6F3C2A1E-8B54-4D7A-9E10-F07010A1B2C3"


def test_pyinstaller_is_a_dev_tool_only():
    assert any(d.startswith("pyinstaller") for d in PYPROJECT["dependency-groups"]["dev"])
    assert not any("pyinstaller" in d for d in PYPROJECT["project"]["dependencies"])


def test_spec_is_folder_mode_without_console_and_named_fotolote():
    assert "exclude_binaries=True" in SPEC and "COLLECT(" in SPEC  # onedir, not onefile
    assert "console=False" in SPEC
    assert 'name="Fotolote"' in SPEC
    assert "fotolote.ico" in SPEC and "__main_app__.py" in SPEC
    assert '"fotolote/static"' in SPEC
    for package in ("rawpy", "numpy", "tifffile"):
        assert f'"{package}"' in SPEC
    assert "pyproject.toml" in SPEC  # one version, read from there
    assert '"photoqa"' not in SPEC  # export imports it: excluding it breaks the program


def test_icon_has_the_windows_sizes():
    with Image.open(PKG / "fotolote.ico") as icon:
        sizes = {(n, n) for n in (16, 24, 32, 48, 64, 128, 256)}
        assert sizes <= set(icon.info["sizes"])
    assert (PKG / "make_icon.py").is_file()


def test_page_and_program_share_the_icon_the_script_draws():
    """F37: the two blades of the brand, drawn by the script and never edited by hand."""
    spec = importlib.util.spec_from_file_location("make_icon", PKG / "make_icon.py")
    maker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(maker)
    assert (ROOT / "fotolote" / "static" / "icone.ico").read_bytes() == (
        PKG / "fotolote.ico"
    ).read_bytes()
    with Image.open(PKG / "fotolote.ico") as icon:
        for size in maker.SIZES:
            icon.size = (size, size)
            saved, drawn = icon.convert("RGBA"), maker.draw(size)
            # Another Pillow may round an edge differently; another drawing goes far beyond this.
            off = zip(saved.tobytes(), drawn.tobytes(), strict=True)
            assert sum(abs(a - b) for a, b in off) / len(saved.tobytes()) < 1, size
            for (x, y), wanted in SPOTS.items():
                found = saved.getpixel((round(size * x), round(size * y)))
                near = max(abs(a - b) for a, b in zip(found, getattr(maker, wanted), strict=True))
                assert near <= 12, (size, wanted)


SPOTS = {(0.5, 0.5): "TILE", (0.2, 0.42): "DISC"}  # the opening, and the blade beside it


def test_installer_script_is_utf8_with_bom_so_accents_survive():
    assert (PKG / "fotolote.iss").read_bytes().startswith(b"\xef\xbb\xbf")


def test_installer_is_per_user_and_keeps_its_identity():
    assert "PrivilegesRequired=lowest" in ISS
    assert r"DefaultDirName={localappdata}\Programs\Fotolote" in ISS
    assert f"AppId={{{{{APP_ID}}}" in ISS
    assert "AppVersion={#AppVersion}" in ISS and "#error" in ISS  # version comes from /DAppVersion
    assert "OutputBaseFilename=Fotolote-Setup-{#AppVersion}" in ISS
    assert 'brazilianportuguese"; MessagesFile: "compiler:Languages\\BrazilianPortuguese.isl' in ISS
    assert "{autodesktop}" in ISS and "{autoprograms}" in ISS


def test_installer_closes_the_program_and_reopens_it_for_the_updater():
    assert launcher.MUTEX_NAME in ISS
    assert "{param:UPDATE|0}" in ISS and "IsUpdateRun" in ISS
    assert "/UPDATE=1" in update.SILENT_ARGS
    assert all(flag in update.SILENT_ARGS for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES"))
    assert "/NORESTART" in update.SILENT_ARGS


def test_uninstaller_keeps_the_data_unless_asked():
    assert "MB_DEFBUTTON2" in ISS  # the default button is No
    assert "{param:DELETEDATA|0}" in ISS
    data = launcher.resolve_home({"LOCALAPPDATA": "%L%"}, "win32", Path("."))
    assert str(data).replace("\\", "/") == "%L%/Fotolote"
    assert r"{localappdata}\Fotolote" in ISS


def test_ci_runs_windows_and_macos_with_the_frozen_lock():
    assert "windows-latest" in CI and "macos-latest" in CI
    assert "uv sync --frozen" in CI and "harness verify" in CI
    assert "node --test tests/review_ui.test.cjs" in CI
    assert "pull_request_target" not in CI and "pull_request:" in CI
    assert "contents: write" not in CI


def test_release_builds_on_windows_and_checks_the_tag_against_the_version():
    assert 'tags: ["v*"]' in RELEASE and "workflow_dispatch" in RELEASE
    assert "runs-on: windows-latest" in RELEASE
    assert "pyproject.toml" in RELEASE and '$env:REF_NAME -ne "v$version"' in RELEASE
    assert "pyinstaller packaging/fotolote.spec" in RELEASE
    assert RELEASE.count("--selftest") >= 2  # frozen folder and installed copy
    assert "/VERYSILENT" in RELEASE and "unins000.exe" in RELEASE
    assert "Get-FileHash" in RELEASE and ".exe.sha256" in RELEASE
    assert "/DAppVersion=" in RELEASE


def test_release_asset_names_match_what_the_updater_looks_for():
    assert "Fotolote-Setup-$env:VERSION.exe" in RELEASE
    assert update.INSTALLER_RE.fullmatch("Fotolote-Setup-1.2.3.exe")
    # the .sha256 file holds "<hash>  <name>"; the updater reads the first 64 hex digits
    assert '"$hash  $name"' in RELEASE


def test_only_the_publish_job_can_write_and_every_action_is_pinned_by_full_sha():
    assert RELEASE.count("contents: write") == 1
    assert RELEASE.index("contents: write") > RELEASE.index("  publicar:")
    for text in (CI, RELEASE):
        lines = [ln for ln in text.splitlines() if re.search(r"\buses:\s", ln)]
        assert lines
        for line in lines:
            # uses: owner/name@<40 hex>  # vX.Y.Z   (the comment says which version it is)
            assert re.search(r"uses:\s*[\w./-]+@[0-9a-f]{40}\s+#\s*v\d+\.\d+\.\d+\s*$", line), line
        assert "pull_request_target" not in text
    assert "--verify-tag" in RELEASE


def test_inno_setup_version_is_fixed_and_dependabot_watches_the_actions():
    assert re.search(r"choco install innosetup --version=\d+\.\d+\.\d+ ", RELEASE)
    dependabot = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
    assert 'package-ecosystem: "github-actions"' in dependabot
    assert 'interval: "weekly"' in dependabot


def _job(name):
    start = RELEASE.index(f"\n  {name}:\n")
    nxt = re.search(r"\n  \w+:\n", RELEASE[start + 1 :])
    return RELEASE[start : start + 1 + nxt.start()] if nxt else RELEASE[start:]


def test_release_runs_the_full_verification_on_windows_before_building():
    build = _job("instalador")
    assert "harness verify" in build and "node --test tests/review_ui.test.cjs" in build
    assert "tests/test_packaging.py tests/test_preview.py" not in build  # no 6-file subset
    assert build.index("harness verify") < build.index("pyinstaller packaging/fotolote.spec")
    assert "pular_testes" in build and "workflow_dispatch" in build


def test_publishing_needs_a_pushed_tag_on_main_with_a_green_verification_of_the_same_commit():
    publish = _job("publicar")
    assert "if: github.event_name == 'push' && github.ref_type == 'tag'" in publish
    assert "fetch-depth: 0" in publish
    assert "git merge-base --is-ancestor" in publish and "origin/main" in publish
    assert "gh run list" in publish and '--commit "$GITHUB_SHA"' in publish
    assert "--workflow ci.yml" in publish and "--event push" in publish
    assert "conclusion" in publish and "success" in publish
    assert "actions: read" in publish
    checks = publish.index("gh run list")
    assert checks < publish.index("gh release create")
    assert publish.index("git merge-base --is-ancestor") < publish.index("gh release create")


def test_publishing_never_overwrites_an_existing_release():
    publish = _job("publicar")
    assert 'gh release view "$TAG"' in publish
    assert publish.index('gh release view "$TAG"') < publish.index("gh release create")
    assert "--clobber" not in publish and "gh release upload" not in publish
    assert "gh release delete" not in RELEASE


def test_installer_never_kills_its_own_process_tree_and_gives_up_when_silent():
    assert "/T" not in ISS.split("taskkill.exe")[1].split("\n")[0]
    assert "/F /IM {#AppExe}" in ISS
    assert "InstallDelete" in ISS and r"{app}\_internal" in ISS
    assert "Feche-o e clique em Repetir" in ISS and "MB_RETRYCANCEL" in ISS
    # silent runs wait and give up before any call that could force the program to close
    assert ISS.index("if Silent then") < ISS.index("ForceStopProgram();")
    assert ISS.count("ForceStopProgram()") == 2  # the definition and the one asking first


def test_update_repo_is_one_constant_in_owner_slash_name_form():
    assert re.fullmatch(r"[\w.-]+/[\w.-]+", update.UPDATE_REPO)
    sources = [p for p in (ROOT / "fotolote").glob("*.py") if p.name != "update.py"]
    assert not any(update.UPDATE_REPO in p.read_text(encoding="utf-8") for p in sources)


def test_user_and_publisher_guides_exist_and_say_the_key_things():
    install = (ROOT / "docs/instalar-no-windows.md").read_text(encoding="utf-8")
    for phrase in ("O Windows protegeu o computador", "Mais informações", "Executar assim mesmo"):
        assert phrase in install
    assert "pacote de diagnóstico" in install.lower() and "%LOCALAPPDATA%" in install
    publish = (ROOT / "docs/publicar-versao.md").read_text(encoding="utf-8")
    assert "pyproject.toml" in publish and "git tag" in publish and "sha256" in publish.lower()
