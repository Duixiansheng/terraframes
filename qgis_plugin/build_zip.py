"""Build a QGIS install ZIP without modifying the source or installing dependencies."""
from pathlib import Path
import argparse
import ast
import configparser
import re
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

PACKAGE_SUFFIXES = {".py", ".txt", ".md", ".svg", ".png", ".ui"}
MAX_RELEASE_BYTES = 25_000_000

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "terraframes_qgis"
MODULES = ("batch_processing", "inventory", "temporal", "grid_processing", "scene_core")

def check_release():
    license_path = PACKAGE / "LICENSE"
    if not license_path.is_file() or not license_path.read_text(encoding="utf-8").strip():
        raise SystemExit("Public release blocked: add an owner-approved, GPL-compatible LICENSE.")
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(PACKAGE / "metadata.txt", encoding="utf-8")
    metadata = parser["general"] if parser.has_section("general") else {}
    required = ("name", "description", "about", "version", "qgisMinimumVersion",
                "author", "email", "homepage", "repository", "tracker")
    missing = [key for key in required if not metadata.get(key, "").strip()]
    if missing:
        raise SystemExit("Public release blocked: missing metadata: " + ", ".join(missing))
    if "@" not in metadata["email"]:
        raise SystemExit("Public release blocked: set an owner-approved public contact email.")
    if metadata.get("experimental", "").strip().lower() != "false":
        raise SystemExit("Public release blocked: keep experimental=True until release review is complete.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    if args.release:
        check_release()
    output = args.output or ROOT / ("terraframes_qgis.zip" if args.release else "terraframes_qgis-preview.zip")
    for name in MODULES:
        original = (ROOT.parent / (name + ".py")).read_text(encoding="utf-8")
        expected = re.sub(r"^(from )(batch_processing|inventory|temporal|grid_processing|scene_core)( import )", r"\1.\2\3", original, flags=re.M)
        actual = (PACKAGE / "engine" / (name + ".py")).read_text(encoding="utf-8")
        if actual != expected:
            raise SystemExit("Engine source drift: " + name)
    paths = sorted(p for p in PACKAGE.rglob("*") if p.is_file()
                   and not any(part.startswith(".") or part == "__pycache__"
                               for part in p.relative_to(PACKAGE).parts)
                   and (p.name == "LICENSE" or p.suffix.lower() in PACKAGE_SUFFIXES))
    for path in paths:
        if path.suffix == ".py":
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".terraframes-", suffix=".zip", dir=output.parent,
                            delete=False) as temp_file:
        temporary = Path(temp_file.name)
    try:
        with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
            for path in paths:
                archive.write(path, path.relative_to(ROOT))
        if args.release and temporary.stat().st_size > MAX_RELEASE_BYTES:
            raise SystemExit("Public release blocked: the ZIP exceeds 25 MB.")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    print(output)

if __name__ == "__main__":
    main()
