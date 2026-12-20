"""Run one of the existing scripts with gcard installed, so that a hwid such as 513+a is understood.
usage: g.py <script.py> <args of the script...>"""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, runpy, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gcard; gcard.install()
script = sys.argv[1]; sys.argv = sys.argv[1:]
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), script), run_name='__main__')
