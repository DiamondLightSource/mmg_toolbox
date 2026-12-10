"""
mmg_toolbox tests
Test Mario's ctm4vbl.py simulation file
"""

import os
import numpy as np
import matplotlib.pyplot as plt
from pytest import approx
from mmg_toolbox.xas.ctm4vbl import Ctm4VBL, _load_operators, _dense, _cell, DATA_DIR, get_operators
from . import only_dls_file_system


def test_operators():
    ops_atoms = _load_operators(DATA_DIR)
    ops = ops_atoms['S']
    for name, result in (("Sx", 280), ("Sy", 0), ("Sz", 0), ("Lx", 249.17088), ("Ly", 0), ("Lz",0)):
        nelec = _cell(ops, "Opp" + name + "_i", 4)
        print(name, nelec.shape, nelec.sum())
        assert nelec.shape == (210, 210)
        assert nelec.sum() == approx(result)

    # Ctm4VBL._states() if d0:
    pf = [
        ('OppC20_f_d0', (60, 60), 0.28571),
        ('OppC22_f_d0', (60, 60), 0.0),
        ('OppC2_2_f_d0', (60, 60), 0.0),
        ('OppC40_f_d0', (60, 60), 0.28571),
        ('OppC42_f_d0', (60, 60), 0.18443),
        ('OppC43_f_d0', (60, 60), 0.28172),
        ('OppC44_f_d0', (60, 60), 0.39841),
        ('OppC4_2_f_d0', (60, 60), 0.18443),
        ('OppC4_3_f_d0', (60, 60), 0.28172),
        ('OppC4_4_f_d0', (60, 60), 0.39841),
        ('OppF0pd_f_d0', (60, 60), 5.0),
        ('OppF2pd_f_d0', (60, 60), 0.12122),
        ('OppG1pd_f_d0', (60, 60), 0.28284),
        ('OppG3pd_f_d0', (60, 60), 0.08658),
        ('OppLx_f_d0', (60, 60), 1.22474),
        ('OppLy_f_d0', (60, 60), 1.22474),
        ('OppLz_f_d0', (60, 60), 2.0),
        ('OppSOC_d_f_d0', (60, 60), 1.22474),
        ('OppSOC_p_f_d0', (60, 60), 0.70711),
        ('OppSx_f_d0', (60, 60), 0.5),
        ('OppSy_f_d0', (60, 60), 0.5),
        ('OppSz_f_d0', (60, 60), 0.5),
    ]
    for name, sh, mx in pf:
        h = _dense(ops[name])
        print(name, h.shape, h.max())
        assert h.shape == sh, f"Operator {name} shape {h.shape} != {sh}"
        assert h.max() == approx(mx), f"Operator {name} max {mx} != {mx}"

    T = [_dense(ops["OppT1_1_d0"]), _dense(ops["OppT11_d0"]),
         _dense(ops["OppT10_d0"])]
    for t, result in zip(T, (0.63246, 0.63246, 0.5164)):
        print(t.shape, t.max())
        assert t.shape == (1, 60)
        assert t.max() == approx(result)


@only_dls_file_system
def test_operator_values():
    # Test against mat files
    # mat_file = "/scratch/grp66007/python/xmcd_virtual_beamline/virtual-beamline-matlab-app/OperatorsVBL.mat"
    # mat_file = '/tmp/mmg_tutorial/cmt4VBL/OperatorsVBL.mat'
    mat_file = DATA_DIR / 'ctm4vbl_operators.mat'
    if os.path.isfile(mat_file):
        from scipy.io import loadmat

        ops_mat = loadmat(mat_file)
        # ops_mat = loadmat(mat_file, simplify_cells=True, squeeze_me=True, spmatrix=False)
        ops_npz = get_operators()

        for key in ops_mat:
            if '__' not in key:
                old = ops_mat[key]
                new = ops_npz[key]
                print(key, old.shape, new.shape, type(old), type(new))
                if old.size == 9:
                    for n in range(9):
                        old_n = _dense(old[0, n])
                        new_n = _dense(new[0, n])
                        print('    ', n, old_n.shape, new_n.shape, type(old_n), type(new_n))
                        assert np.allclose(old_n, new_n)
                else:
                    assert np.allclose(_dense(old), _dense(new))


def test_ctm4vbl():
    Kappa = 20
    sim = Ctm4VBL('Fe3+',tenDq = 1.5, L3 = 0.6, L2 = 0.4,
                  Red_F2 =100-Kappa, Container = 1)

    x = np.linspace(690, 750, 100)
    sim.Verbosity = True
    x, tey = sim.tey(x)
    sim.Verbosity = False
    x,fy = sim.fy(x)
    # assert np.argmax(tey) == 27  # TODO: these are correct for the old mat files but fail for npz
    # assert np.argmax(fy) == 27
    # assert fy[27] == approx(0.154418, abs=0.001)
    # assert tey[27] == approx(0.222495, abs=0.001)

    print(f"tey max = {np.argmax(tey)} == {tey[np.argmax(tey)]}")
    print(f"tey max = {np.argmax(fy)} == {fy[np.argmax(fy)]}")

    # figure, ax = plt.subplots()
    # sim.plot_compare(x) # TEY vs FY
    # # plt.savefig('test_ctm4vbl.png')
    # plt.show()

    assert np.argmax(tey) == 26  # TODO: these are correct for the new mat files but fail for npz
    assert np.argmax(fy) == 26
    assert tey[26] == approx(0.222598, abs=0.001)
    assert fy[26] == approx(0.1536499, abs=0.001)
    assert tey[34] == approx(0.039833, abs=0.001)  # slight difference here with npz
    assert fy[34] == approx(0.0547929, abs=0.001)

