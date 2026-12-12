"""Build the BH ELF entry point with the release's embedded CPython."""
import json
from pathlib import Path
import subprocess

here = Path(__file__).resolve().parent
prefix = Path("/work_ssd/software/soft/app/vbaseapp/af3/1.0_eap261211/env")
target = here.parents[1] / "resources/bin/run_alphafold_bh"
target.parent.mkdir(parents=True, exist_ok=True)
source = here.joinpath("launcher.py").read_text(encoding="utf-8")
program = f"""
#include <Python.h>
int main(int argc, char **argv) {{
    char *args[argc + 4];
    args[0] = "{prefix}/bin/python3";
    args[1] = "-I";
    args[2] = "-c";
    args[3] = {json.dumps(source)};
    for (int i = 1; i <= argc; ++i) args[i + 3] = argv[i];
    return Py_BytesMain(argc + 3, args);
}}
"""
subprocess.run([
    "gcc", "-O2", "-x", "c", "-", f"-I{prefix}/include/python3.11",
    f"-L{prefix}/lib", f"-Wl,-rpath,{prefix}/lib", "-lpython3.11",
    "-o", str(target),
], input=program, text=True, check=True)
