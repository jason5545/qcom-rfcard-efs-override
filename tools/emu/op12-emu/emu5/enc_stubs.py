# stand-ins added for the encoders (each one found by running until the code left the image); EX is passed to boot2 as extra
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(next(p for p in _P(__file__).resolve().parents if (p / '_paths.py').is_file()))); import _paths; _paths.setup()  # tools/emu/_paths.py: where inputs and outputs live
EX.update({
    0xc6356e0c: ('alloc', lambda r, regs: r.alloc(regs[1])),        # memory-pool allocation (pool, size) behind the PDU allocator 0xc64c0394
})
EX.update({
    0xc65790e4: ('LTE RRC query 0xc5934234(sub, u16 from the combination, out) from the MRDC encoder (0xc65787cc); answered 1, output left empty', 1),
})
EX.update({
    0xc6375d94: ('0xc51eef6c(handle from the ASN.1 library global at gp+0x13a3c, 0, 0) called by 0xc64c1910 before encoding; non-zero is its error; answered 0', 0),
})
EX.update({
    0xc6356c64: ('alloc', lambda r, regs: r.alloc(regs[1] * regs[2])),   # memory-pool calloc (pool, n, size) -> 0xc51ef030
    0xc63571d4: ('free', 0),                                              # memory-pool free -> 0xc51f1024
})
