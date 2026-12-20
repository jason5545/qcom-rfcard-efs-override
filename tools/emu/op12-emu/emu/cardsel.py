"""Any stock card of the firmware the emulated modem image comes from (PJD110 17.0.0.100, modem build 02491 .299), with
its EN-DC and NR-CA tables as the public parser (legacy_rfcard_parser.py) wrote them. vld_ctx.card513() names card 513
of the same firmware by a fixed path; this takes the hardware id as an argument instead."""
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
import json, os, hashlib
S = str(_paths.SCRATCH)
FW = S + '/fw/cn-17.0.0.100'
def card(hwid, fw=FW):
    stem = '%s_0_0' % hwid; path = '%s/files/image/modem_pr/so/%s.mbn' % (fw, stem)
    return path, {'mrdc': json.load(open('%s/parsed/%s_rf_endc.json' % (fw, stem))), 'nrca': json.load(open('%s/parsed/%s_rf_nrca.json' % (fw, stem)))}
def describe(hwid, fw=FW):
    path, t = card(hwid, fw); d = open(path, 'rb').read()
    return '%s sha256 %s, EN-DC %d, NR-CA %d' % (os.path.basename(path), hashlib.sha256(d).hexdigest()[:16], len(t['mrdc']['combinations']), len(t['nrca']['combinations']))
