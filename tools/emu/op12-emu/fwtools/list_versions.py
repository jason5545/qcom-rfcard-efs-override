import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import sys, json
sys.path.insert(0, str(_paths.RESEARCH) + "/arb")
from fetch_firmware import get_springer_versions
res = get_springer_versions("12", sys.argv[1])
versions, name = res
print(name, len(versions))
json.dump(versions, open(sys.argv[2], "w"), ensure_ascii=False, indent=0)
for i, v in enumerate(versions): print(i, v)
