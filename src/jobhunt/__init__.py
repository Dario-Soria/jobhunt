"""Agente local de búsqueda de trabajo (ver openspec/changes/job-hunt-agent)."""
import os
from pathlib import Path

__version__ = "0.1.0"

# Navegadores de Playwright dentro del proyecto: la tarea programada no ve los que se instalan en
# %LOCALAPPDATA%\ms-playwright desde una consola aislada (así fallaron las corridas del 9 y 10/12/2026).
# Se instalan con:  $env:PLAYWRIGHT_BROWSERS_PATH = ".playwright-browsers"; python -m playwright install chromium
_BROWSERS = Path(__file__).resolve().parents[2] / ".playwright-browsers"
if _BROWSERS.is_dir():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_BROWSERS))
