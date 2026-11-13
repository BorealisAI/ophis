import os
import subprocess
import sys
from pathlib import Path

import ophis


def test_ophis_is_the_stdlib_copy():
    assert Path(ophis.__file__).resolve().is_relative_to(Path(os.__file__).resolve().parent)


def test_ophis_is_a_stdlib_module_name():
    assert "ophis" in sys.stdlib_module_names


def test_every_module_imports_without_site_packages(tmp_path):
    code = (
        "import importlib, pkgutil, ophis\n"
        "names = [m.name for m in pkgutil.walk_packages(ophis.__path__, 'ophis.')]\n"
        "for n in names:\n"
        "    importlib.import_module(n)\n"
        "print(len(names))\n"
    )
    r = subprocess.run([sys.executable, "-S", "-c", code], cwd=tmp_path,
                       env={}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert int(r.stdout.strip().splitlines()[-1]) >= 40


def test_import_from_foreign_cwd_with_clean_env(tmp_path):
    env = {"PATH": os.environ.get("PATH", "")}
    r = subprocess.run([sys.executable, "-c", "import ophis; print(ophis.__version__)"],
                       cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "0.6.8"
