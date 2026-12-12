import os
import sys
import tempfile
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB.parent / "src"))

# Base de datos aislada para las pruebas: nunca la de la app.
os.environ.setdefault("CUMPI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pruebas.db"))
os.environ.setdefault("CUMPI_SECRET", "pruebas-pruebas-pruebas")
