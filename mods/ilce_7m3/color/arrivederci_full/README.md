# Arrivederci (full) for ILCE-7M3 4.04

Arrivederci with both layers: the S-Log3 tone curve (EC record 31, as before) and the ARRI Classic colour
matrix. The matrix is applied through a small hook kit in free LIRO tail RAM that rewrites `cc_out`
after each CC_MonLV state function. It only replaces the stock S-Gamut3.Cine matrix, so use it with
PP8 (S-Log3 / S-Gamut3.Cine). RAM only: nothing that Sony's backup saves is written. It refuses with
`color=x` while Film Sims 3D holds table B. Details: `docs/evidence/0873-…`.

    ./build_macos.sh build/mod /path/to/python   # needs ziglang and unicorn in that Python
    python test_arrivederci_full_unicorn.py build/mod
    python ../../pack_v4/build_pack_v4.py ... --arrivederci build/mod/Arrivederci.mod

Log `/tmp_bt/mods/arrivederci.log`: `arrivederci on=N gamma=C color=C …` plus
`arri_cc st=C b=<table-B mask> hits= rep= aux= rev= oth= m0=` (hex counters).
