"""Build an experimental QGIS install ZIP; no dependency installation."""
from pathlib import Path
import argparse
import ast
import re
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "terraframes_qgis"
MODULES = ("batch_processing", "inventory", "temporal", "grid_processing", "scene_core")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "terraframes_qgis-preview.zip")
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    if args.release:
        raise SystemExit("Public release blocked: license, contact, QGIS runtime tests and review are pending.")
    for name in MODULES:
        original = (ROOT.parent / (name + ".py")).read_text(encoding="utf-8")
        expected = re.sub(r"^(from )(batch_processing|inventory|temporal|grid_processing|scene_core)( import )", r"\1.\2\3", original, flags=re.M)
        actual = (PACKAGE / "engine" / (name + ".py")).read_text(encoding="utf-8")
        if actual != expected:
            raise SystemExit("Engine source drift: " + name)
    paths = sorted(p for p in PACKAGE.rglob("*") if p.is_file()
                   and "__pycache__" not in p.parts and p.suffix in (".py", ".txt", ".md"))
    for path in paths:
        if path.suffix == ".py":
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, "w", ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(path, path.relative_to(ROOT))
    print(args.output)

if __name__ == "__main__":
    main()
