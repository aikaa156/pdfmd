"""Package a staged Windows reader with a launcher and no user profile."""
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = 'Colophon Portable/'


def pack(source, launcher, out):
    with zipfile.ZipFile(out, 'x', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(launcher, ROOT + 'Colophon.exe')
        z.write(HERE / 'Portable.cs', ROOT + 'App/PortableLauncher.cs')
        z.write(HERE / 'Readme.txt', ROOT + 'Read me.txt')
        for file in sorted(source.rglob("*")):
            relative = file.relative_to(source)
            if not file.is_file() or "__pycache__" in relative.parts or file.suffix.lower() in (".pyc", ".pdb"):
                continue
            if relative.parts[0] not in ("python", "licences", "runtimes"):
                if len(relative.parts) != 1 or (file.suffix.lower() != ".dll" and
                                                file.name not in ("colophon-win.exe", "colophon-win.exe.config")):
                    continue
            z.write(file, ROOT + "App/" + relative.as_posix())


if __name__ == "__main__":
    import argparse
    import os
    import subprocess
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    for required in ("colophon-win.exe", "python/python.exe", "licences/README.txt"):
        if not (args.stage / required).is_file():
            parser.error("Missing staged file: " + required)
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory() as tmp:
        launcher = Path(tmp) / "Colophon.exe"
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64",
                        "/out:" + str(launcher), str(HERE / "Portable.cs")], check=True)
        pack(args.stage, launcher, args.output)
