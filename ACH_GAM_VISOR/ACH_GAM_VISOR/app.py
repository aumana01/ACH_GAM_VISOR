"""Punto de entrada compatible con la ruta configurada en Streamlit Cloud."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path


ROOT_APP = Path(__file__).resolve().parents[2] / "app.py"

if not ROOT_APP.is_file():
    raise FileNotFoundError(f"No se encontró la aplicación principal: {ROOT_APP}")

# runpy ejecuta app.py sin añadir su carpeta a sys.path. Streamlit inicia este
# wrapper desde un directorio más profundo, así que los módulos de la raíz
# (por ejemplo wfs_layers.py) deben quedar disponibles para importación.
root_dir = str(ROOT_APP.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

runpy.run_path(str(ROOT_APP), run_name="__main__")
