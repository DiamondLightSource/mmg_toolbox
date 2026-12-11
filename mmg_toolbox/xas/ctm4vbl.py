"""Crystal-field multiplet simulation of 3d transition-metal L2,3 edges.

Python version of the MATLAB ``ctm4VBL`` function/class: total-electron-yield
(TEY) and fluorescence-yield (FY) L2,3-edge XAS, and the 2p3d RIXS plane
from the Kramers-Heisenberg (KH) formula, for use in Jupyter notebooks.

The whole model lives in one class, `Ctm4VBL`; every option is a keyword
of its constructor and a settable attribute afterwards.  ``help(Ctm4VBL)``
(or ``Ctm4VBL?`` in a notebook) lists them all, with units and defaults.

Notes
-----
Ground and RIXS-final states are the 3d^n multiplet, intermediate states
2p^5 3d^(n+1).  The Hamiltonians are built from the same
``OperatorsVBL.mat`` / ``AtomicParameters.mat`` files as the MATLAB code
and contain, for each configuration,

* the 3d-3d (F2, F4) and, in the core-excited state, 2p-3d (F2, G1, G3)
  Slater integrals, each scaled by a percentage reduction factor;
* the 3d and 2p spin-orbit couplings;
* a crystal field in Oh/D4h, D3d or rhombic form (``Sym``), optionally
  rotated with Wigner D matrices (``Zaxis`` / ``CFRot``);
* a Zeeman term (L + 2S).B on the 3d shell (``MagField``, ``Bdir``);
* a mean exchange field Hx Sx + Hy Sy + Hz Sz on the 3d spin
  (``ExchField``).

The KH sum over the intermediate states is coherent by default
(overlapping multiplet resonances interfere).  Model attributes, derived
properties and method names mirror the MATLAB ``cm4VBL`` class one to one.
No charge transfer here; only the 2p3d radiative channel is counted, and
self-absorption/saturation of the fluorescence is not included.

Module contents:

* `Ctm4VBL` -- the model: spectra, plots, eigenstates.
* `sticks2band` -- pseudo-Voigt broadening of a stick spectrum
  (MATLAB ``Sticks2Band``).
* `weight_rules` -- piecewise-cubic energy profile (MATLAB
  ``WeightRules_``); drives the ``WidthProfile`` option.
* `wigner_d_small`, `wigner_D` -- rotation matrices for the crystal field.

Docstrings follow the NumPy convention: plain text that reads as is in
``help()`` and in a notebook's ``?``, and that Sphinx renders as a web
page (``sphinx.ext.napoleon``; see ``docs/``).

Examples
--------
>>> import numpy as np
>>> from mmg_toolbox.xas.ctm4vbl import Ctm4VBL
>>> sim = Ctm4VBL('Ni2+', tenDq=1.1)
>>> x, tey = sim.tey()                 # default axis from AtomicParameters
>>> x, fy = sim.fy(x)
>>> sim.plot_compare()                 # doctest: +SKIP
>>> eloss, cut, out = sim.rixs(np.arange(0, 6, 0.02))   # cut at the L3 edge
"""

from __future__ import annotations

import copy as _copy
import os
import time as _time

import numpy as np
import scipy.io
import scipy.sparse

from .absorption_edges import get_atomic_parameters, DATA_DIR

__all__ = ["Ctm4VBL", "sticks2band", "weight_rules"]

_trapz = getattr(np, "trapezoid", 'trapz')

# OppSy/OppLy are stored as -i times the operator, so the .mat files stay
# strictly real.  The factor is applied where the Hamiltonian is built.
_YFAC = (1.0, 1j, 1.0) # the Sy/Ly require to be imaginary

_KB = 8.61733035e-5          # eV / K
_TESLA = 5.7883818012e-5     # eV / T

# (Z, [3d counts], [rows in AtomicParameters]) - same table as the MATLAB side
_ION_TABLE = [
    (22, [2, 1, 0], [1, 2, 3]),
    (23, [0, 1, 2, 3], [4, 5, 6, 7]),
    (24, [0, 1, 2, 3, 4, 5], [8, 9, 10, 11, 12, 13]),
    (25, [0, 1, 2, 3, 4, 5, 6], [14, 15, 16, 17, 18, 19, 20]),
    (26, [4, 5, 6, 7], [21, 22, 23, 24]),
    (27, [5, 6, 7, 8], [25, 26, 27, 28]),
    (28, [7, 8, 9], [29, 30, 31]),
    (29, [8, 9], [32, 33]),
]

_EDGES = {"L23"}
_LINES = {"3d"}
# Named in the class docstring as reserved; _check_channel reads them.
_FUTURE_EDGES = {"K"}
_FUTURE_LINES = {"Kalpha"}

_PARAMS = {
    "NAt": 28, "Nelec": 8,
    "Red_F2": 100.0, "Red_F4": 100.0, "RedZd": 100.0,
    "Red_F2pd": 100.0, "Red_G1pd": 100.0, "Red_G3pd": 100.0,
    "tenDq": 0.0, "Ds": 0.0, "Dt": 0.0, "Du": 0.0, "Dv": 0.0,
    "Sym": 1,
    "MagField": 0.0, "Temp": 300.0, "PolAngl": 0.0,
    "ExchField": (0.0, 0.0, 0.0),
    "Pol": "iso", "PolOut": "iso",
    "RIXSArm": False, "RIXSArmPol": "lh + lv", "TwoTheta": None,
    "L3": 0.3, "L2": 0.6, "Gauss": 0.2,
    "SplitE": None, "Gap": 0.0,
    "UseProfile": False, "WidthProfile": None, "WPEnergyRange": None,
    "ShiftE": 0.0, "Str_x": 1.0,
    "Wf": 0.1, "GaussF": None, "EinGauss": 0.0,
    "Interference": True, "LifetimeYield": True,
    "TolBoltz": 0.01, "Tol": 1e-10, "StickTol": 1e-3,
    "FastFY": "auto",
    "PolVec": None, "PolOutVec": None,
    "Zaxis": None, "CFRot": None, "Bdir": None,
    "CacheFile": "", "QuantField": 1e-6,
    "MaxCacheMB": 4096, "Container": 1,
    "Edge": "L23", "EmissionLine": "3d",
    "Verbosity": False,
}

# Hamiltonian parameters: changing one of these triggers re-diagonalisation
_HAM_PARAMS = {
    "NAt", "Nelec", "Red_F2", "Red_F4", "RedZd", "Red_F2pd", "Red_G1pd",
    "Red_G3pd", "tenDq", "Ds", "Dt", "Du", "Dv", "Sym", "MagField", "PolAngl",
    "Zaxis", "CFRot", "Bdir", "QuantField", "ExchField",
}

# Operators filename
_OPERATORS_FILE = DATA_DIR / 'ctm4vbl_operators.npz'


def get_operators() -> dict[str, np.ndarray]:
    """
    Read operators .npz file.
    The ctm4vbl_operators.npz file has been converted from
    ctm4vbl_operators.mat
    """
    if not _OPERATORS_FILE.is_file():
        raise FileNotFoundError("ctm4vbl_operators.npz file not found")
    with np.load(_OPERATORS_FILE, allow_pickle=True) as f:
        return {name: array for name, array in f.items()}


def wigner_d_small(k, beta_deg):
    """Small Wigner matrix d^k_{m'm}(beta).

    Parameters
    ----------
    k : int
        Rank of the tensor (2 and 4 for a d-shell crystal field).
    beta_deg : float
        Rotation angle about y, in degrees.

    Returns
    -------
    ndarray, shape (2k+1, 2k+1)
        Rows m' = -k..k, columns m = -k..k (Wigner's explicit sum).
    """
    from math import factorial
    beta = np.deg2rad(beta_deg)
    m = np.arange(-k, k + 1)
    d = np.zeros((2 * k + 1, 2 * k + 1))
    cb, sb = np.cos(beta / 2.0), np.sin(beta / 2.0)
    for i, mp in enumerate(m):
        for j, mm in enumerate(m):
            pref = np.sqrt(factorial(k + mp) * factorial(k - mp)
                           * factorial(k + mm) * factorial(k - mm))
            acc = 0.0
            for sidx in range(max(0, mm - mp), min(k + mm, k - mp) + 1):
                num = ((-1.0) ** (mp - mm + sidx)
                       * cb ** (2 * k - 2 * sidx + mm - mp)
                       * sb ** (mp - mm + 2 * sidx))
                den = (factorial(k + mm - sidx) * factorial(sidx)
                       * factorial(mp - mm + sidx) * factorial(k - mp - sidx))
                acc += num / den
            d[i, j] = pref * acc
    return d


def wigner_D(k, euler_deg):
    """Wigner matrix D^k_{m'm}(alpha, beta, gamma), zyz active rotation.

    Parameters
    ----------
    k : int
        Rank of the tensor.
    euler_deg : sequence of 3 floats
        Euler angles (alpha, beta, gamma) in degrees, z-y-z convention.

    Returns
    -------
    ndarray of complex, shape (2k+1, 2k+1)
        exp(-i m' alpha) d^k_{m'm}(beta) exp(-i m gamma); rows m' and
        columns m run from -k to k.  ``wigner_D(k, e) @ B`` rotates the
        crystal-field coefficients B_km of rank k.
    """
    al, be, ga = (np.deg2rad(a) for a in euler_deg)
    d = wigner_d_small(k, np.rad2deg(be))
    m = np.arange(-k, k + 1)
    return np.exp(-1j * m[:, None] * al) * d * np.exp(-1j * m[None, :] * ga)

_operator_cache: dict[str, dict] = {}

"""New version"""
def _load_operators(data_dir):
    if data_dir not in _operator_cache:
        ops = get_operators()
        ap = get_atomic_parameters()
        _operator_cache[data_dir] = {
            "S": ops,
            "AP": np.array(list(ap.values()), dtype=float),
            "labels": list(ap.keys()),
        }
    return _operator_cache[data_dir]

"""Old version"""
# def _load_operators(data_dir):
#     print('***using Old .mat files***')
#     if data_dir not in _operator_cache:
#         ops = scipy.io.loadmat(os.path.join(data_dir, "ctm4vbl_operators.mat"))
#         ap = scipy.io.loadmat(os.path.join(data_dir, "ctm4vbl_atomic_parameters.mat"))
#         labels = [str(v[0]) for v in ap["AtomicSystem"].ravel()]
#         _operator_cache[data_dir] = {
#             "S": ops,
#             "AP": np.asarray(ap["AtomicParameters"], dtype=float),
#             "labels": labels,
#         }
#     return _operator_cache[data_dir]


# def _dense(m):
#     return m.toarray() if scipy.sparse.issparse(m) else np.asarray(m)

def _dense(arr):
    """De-compress sparse arrays"""
    if scipy.sparse.issparse(arr):
        return arr.toarray()

    if isinstance(arr, np.ndarray) and arr.dtype == object:
        if arr.size == 1:
            return _dense(arr.item())
        # else:
        #     return np.array([_dense(obj.item()) for obj in arr])

    return np.asarray(arr)


def _cell(store, name, nelec):
    """Element nelec (1-based) of a MATLAB cell array of operators."""
    if name not in store:
        raise KeyError(name)
    return _dense(store[name][0, nelec - 1])


def sticks2band(x, E, f, min_w, max_w, split, gap, shape,
                wp_range=None, wp_widths=None):
    """Pseudo-Voigt broadening of a stick spectrum (MATLAB ``Sticks2Band``).

    Each stick (E_i, f_i) becomes an area-normalised pseudo-Voigt of
    half width W_i, so the band integrates to ``sum(f)``.

    Parameters
    ----------
    x : array_like
        Energy axis [eV] on which the band is evaluated.
    E, f : array_like
        Stick energies [eV] and strengths.
    min_w, max_w : float
        Half widths (HWHM) [eV] below and above ``split`` -- the L3 and L2
        lifetime widths in `Ctm4VBL`.
    split : float
        Energy [eV] where the width switches from ``min_w`` to ``max_w``.
    gap : float
        If > 0, the width ramps linearly from ``min_w`` at ``split`` to
        ``max_w`` at ``split + gap`` instead of jumping.
    shape : float
        Gaussian fraction of the pseudo-Voigt: 0 = Lorentzian,
        1 = Gaussian, both of the same HWHM.
    wp_range, wp_widths : array_like, optional
        Width profile (the ``WPEnergyRange`` / ``WidthProfile`` options of
        `Ctm4VBL`): energy windows [E1a, E1b, E2a, E2b, ...] [eV] and the
        HWHM [w1a, w1b, w2a, w2b, ...] [eV] at their edges.  Inside each
        window the width follows `weight_rules`; outside, the
        ``min_w``/``max_w`` rule above still applies.

    Returns
    -------
    ndarray
        The broadened spectrum on ``x``.

    See Also
    --------
    weight_rules : the profile used for ``wp_range`` / ``wp_widths``.
    """
    x = np.asarray(x, dtype=float)
    E = np.atleast_1d(np.asarray(E, dtype=float))
    f = np.atleast_1d(np.asarray(f, dtype=float))
    W = _widths(E, min_w, max_w, split, gap)
    if wp_range is not None:
        W = weight_rules(E, wp_range, wp_widths,
                         base=lambda e: _widths(e, min_w, max_w, split, gap))
    return (f[:, None] * _pseudo_voigt(x[None, :], E[:, None], W[:, None],
                                       shape)).sum(axis=0)


def weight_rules(x, L, W2, base=1.0):
    """Piecewise-cubic energy profile (port of MATLAB ``WeightRules_.m``).

    ``L`` lists energy windows as pairs and ``W2`` the profile value at
    each window edge.  Inside window i the profile runs from ``W2[2i]``
    at ``L[2i]`` to ``W2[2i+1]`` at ``L[2i+1]``; outside every window it
    equals ``base``.  The knots are those of ``WeightRules_.m``: each edge
    is flanked by a baseline knot 1e-5 * abs(E) away (1e-6 eV at E = 0), the
    whole list is padded with baseline knots 1, 10 and 20 eV beyond the
    first and last edge, and the curve through them is a shape-preserving
    piecewise-cubic Hermite interpolant (MATLAB ``pchip``), so it never
    overshoots the values it is given.

    Parameters
    ----------
    x : array_like
        Energies [eV] at which the profile is evaluated.
    L : array_like
        Window edges [E1a, E1b, E2a, E2b, ...] [eV]: an even number of
        strictly increasing values; windows must not touch or overlap.
    W2 : array_like
        Profile values at the edges, same length as ``L``.
    base : float or callable, default 1.0
        Value outside the windows.  1 (the default) is ``WeightRules_.m``
        exactly: a multiplicative weight that leaves everything outside
        the windows unchanged.  A callable ``base(E) -> ndarray`` gives an
        energy-dependent baseline -- `Ctm4VBL` passes its L3/L2 width rule
        here, so a width profile replaces the default widths only inside
        the windows.

    Returns
    -------
    ndarray
        The profile at ``x`` (same shape).

    Raises
    ------
    ValueError
        If ``L`` is empty or odd-length, ``W2`` has a different length,
        a value is not finite, or the windows are not increasing and
        disjoint.

    Examples
    --------
    Weight 2 rising to 3 across 850-852 eV, 1 elsewhere:

    >>> weight_rules([849.0, 850.0, 851.0, 852.0, 853.0], [850, 852],
    ...              [2, 3]).round(4)
    array([1.    , 2.    , 2.8703, 3.    , 1.    ])
    """
    from scipy.interpolate import PchipInterpolator
    x = np.asarray(x, dtype=float)
    L = np.atleast_1d(np.asarray(L, dtype=float)).ravel()
    W2 = np.atleast_1d(np.asarray(W2, dtype=float)).ravel()
    if L.size == 0 or L.size % 2:
        raise ValueError("the energy windows come in pairs "
                         "[E1a, E1b, E2a, E2b, ...]; got "
                         f"{L.size} value(s)")
    if W2.size != L.size:
        raise ValueError(f"{W2.size} profile value(s) for {L.size} window "
                         "edges: give one value per edge")
    if not (np.all(np.isfinite(L)) and np.all(np.isfinite(W2))):
        raise ValueError("window edges and profile values must be finite")
    if callable(base):
        rule = base
    else:
        b = float(base)

        def rule(e):
            return np.full(np.shape(e), b)

    def step(e):            # WeightRules_.m: 1e-5 relative, 0.1/1e5 at E = 0
        return (abs(e) if e != 0 else 0.1) / 1e5

    knots = [L[0] - 20.0, L[0] - 10.0, L[0] - 1.0]
    given = [np.nan] * 3            # nan marks a baseline knot
    windows = []
    for a, b_, wa, wb in zip(L[0::2], L[1::2], W2[0::2], W2[1::2]):
        lo, hi = a - step(a), b_ + step(b_)
        knots += [lo, a, b_, hi]
        given += [np.nan, wa, wb, np.nan]
        windows.append((lo, hi))
    knots += [L[-1] + 1.0, L[-1] + 10.0, L[-1] + 20.0]
    given += [np.nan] * 3
    knots, given = np.array(knots), np.array(given)
    if np.any(np.diff(knots) <= 0):
        raise ValueError("energy windows must be increasing (E1a < E1b < "
                         "E2a < ...), non-empty, and must not touch or "
                         f"overlap; got {L.tolist()}")
    vals = np.where(np.isnan(given), np.asarray(rule(knots), float), given)
    P = PchipInterpolator(knots, vals)(x)
    # The baseline is exact outside the windows, whatever pchip makes of an
    # energy-dependent one between knots; for a constant base the two agree.
    inside = np.zeros(x.shape, dtype=bool)
    for lo, hi in windows:
        inside |= (x >= lo) & (x <= hi)
    return np.where(inside, P, np.asarray(rule(x), dtype=float))


def _pseudo_voigt(x, E, W, shape):
    """Area-normalised pseudo-Voigt, HWHM convention of Sticks2Band."""
    d = x - E
    P = (1.0 - shape) / (np.pi * W * (1.0 + (d / W) ** 2))
    if shape != 0.0:
        sg = W / np.sqrt(2.0 * np.log(2.0))
        P = P + shape / (sg * np.sqrt(2.0 * np.pi)) * np.exp(-d ** 2 / (2.0 * sg ** 2))
    return P


def _widths(E, min_w, max_w, split, gap):
    """The L3/L2 width rule of Sticks2Band at the energies E."""
    W = np.full_like(np.asarray(E, dtype=float), max_w)
    W[E <= split] = min_w
    if gap > 0:
        m = (E > split) & (E <= split + gap)
        W[m] = min_w + (max_w - min_w) * (E[m] - split) / gap
    return W


_ELEMENTS = ("Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu")
_ROMAN = ("0", "I", "II", "III", "IV", "V", "VI", "VII", "VIII")


def _ion_name(nat, nelec):
    """'Ni(II)' from Z and the 3d count: for a 3d metal the formal oxidation
    state is Z - 18 - n."""
    s = _ELEMENTS[int(nat) - 22] if 22 <= nat <= 29 else f"Z={nat:g}"
    ox = int(nat) - 18 - int(nelec)
    return f"{s}({_ROMAN[ox]})" if 0 <= ox < len(_ROMAN) else s


def _sym_name(sym):
    """Which crystal-field form Sym selects (see _cf_coeffs)."""
    return {1: "Oh/Td/D4h/C4v (C44 form)",
            2: "D3d/C3v/D3h (C43 form)",
            3: "rhombic (C44 form + Du, Dv)"}.get(int(sym), f"Sym = {sym:g}")


def _pol_name(p):
    """The polarisation as the user gave it, in words."""
    if isinstance(p, str):
        return {"iso": "isotropic (x, y, z averaged)",
                "isotropic": "isotropic (x, y, z averaged)",
                "r": "circular + (eR)", "l": "circular - (eL)",
                "h": "linear horizontal", "v": "linear vertical"}.get(
                    p.strip().lower(), p)
    if np.isscalar(p):
        return {1: "circular + (eR)", 2: "circular - (eL)",
                3: "linear horizontal", 4: "linear vertical",
                5: "isotropic (x, y, z averaged)",
                6: "self-defined (PolVec)"}.get(int(round(float(p))), f"{p:g}")
    return "[" + " ".join(f"{v:g}" for v in np.ravel(p)) + "]"


def _on_off(tf):
    return "on" if tf else "off"


def _pl(n, one, many):
    """Singular or plural, so a one-state report does not read "1 states"."""
    return one if n == 1 else many


class Ctm4VBL:
    """One 3d transition-metal ion in a ligand field: L2,3 XAS and 2p3d RIXS.

    Every option below is both a constructor keyword and an attribute
    that can be set later (``sim.tenDq = 1.2``).  Changing a Hamiltonian
    option (marked [H]) discards the eigenstates, and the next spectrum
    re-diagonalises; every other option acts after the diagonalisation
    and costs only a re-broadening or a new KH sum.

    Parameters
    ----------
    ion : str, optional
        Ion label, case-insensitive: one of Ti2+ Ti3+ Ti4+, V2+..V5+,
        Cr1+..Cr6+, Mn1+..Mn7+, Fe1+..Fe4+, Co1+..Co4+, Ni1+..Ni3+,
        Cu2+ Cu3+ (the ``AtomicSystem`` list of ``AtomicParameters.mat``).
        Sets ``NAt`` and ``Nelec``.  Omit it to give ``NAt``/``Nelec``
        directly; the default is Ni2+.
    data_dir : str, optional
        Folder holding ``OperatorsVBL.mat`` and ``AtomicParameters.mat``.
        By default the current directory, then this file's folder and its
        parent are searched.

    NAt : int, default 28  [H]
        Atomic number Z, 22 (Ti) to 29 (Cu).
    Nelec : int, default 8  [H]
        Number of 3d electrons n of the ground configuration 3d^n; the
        intermediate configuration is 2p^5 3d^(n+1).
    Red_F2, Red_F4 : float, default 100  [H]
        3d-3d Slater integrals F2(dd), F4(dd) in percent of the tabulated
        Hartree-Fock values, for both configurations.  The monopole F0 is
        set internally to 2/63 (F2 + F4).
    Red_F2pd, Red_G1pd, Red_G3pd : float, default 100  [H]
        2p-3d direct (F2) and exchange (G1, G3) integrals in percent, for
        the core-excited configuration.  F0(pd) = G1/15 + 3 G3/70.
    RedZd : float, default 100  [H]
        3d spin-orbit coupling zeta_3d in percent (both configurations).
        For a 3d^0 ion it also scales the 2p spin-orbit coupling (the
        historical d^0 convention of ctm4VBL.m).
    tenDq : float, default 0  [H]
        Cubic crystal-field splitting 10Dq [eV].  Positive is octahedral;
        a tetrahedral site has the opposite sign.
    Ds, Dt : float, default 0  [H]
        Axial distortion parameters [eV] along the local z axis:
        tetragonal (D4h) for ``Sym`` 1 and 3, trigonal for ``Sym`` 2.
    Du, Dv : float, default 0  [H]
        Rhombic distortion parameters [eV]; used only with ``Sym = 3``.
    Sym : {1, 2, 3}, default 1  [H]
        Form of the crystal field.  1: Oh/Td/D4h/C4v, cubic axes along
        x, y, z (C40 + C44 form).  2: D3d/C3v/D3h, z along a threefold
        axis (C40 + C43 form).  3: rhombic, form 1 plus ``Du``, ``Dv``.
    Zaxis : (theta, phi) or None, default None  [H]
        Tilts the local crystal-field z axis to polar angle theta from z
        and azimuth phi from x [deg].  Implemented as the Euler rotation
        (phi, theta, 0) of the crystal-field coefficients.
    CFRot : (alpha, beta, gamma) or None, default None  [H]
        General zyz Euler rotation of the crystal field [deg].  Give
        either ``Zaxis`` or ``CFRot``, not both.  Rotations about z (and
        those that map the field onto itself) work with the current
        operator set; general tilts need C(k, +-1) operators that
        ``OperatorsVBL.mat`` does not provide (NotImplementedError).
    MagField : float, default 0  [H]
        Magnetic field [T].  Adds the Zeeman term mu_B (L + 2S).B, with
        L and S of the 3d shell, to both configurations.
    Bdir : (theta, phi) or None, default None  [H]
        Direction of the field [deg] in crystal axes.  None puts it along
        the beam, which then follows ``PolAngl``.
    ExchField : (Hx, Hy, Hz), default (0, 0, 0)  [H]
        Mean exchange field [eV] felt by the 3d spin, a real vector in
        crystal axes.  Adds Hex = Hx Sx + Hy Sy + Hz Sz to both the 3d^n
        and 2p^5 3d^(n+1) Hamiltonians.  It acts on the 3d spin only -- no
        orbital part and no action on the 2p hole -- so it splits the
        spin multiplets without the orbital Zeeman term.  The sign follows
        the Zeeman term: Hz > 0 lowers the states with <Sz> < 0, as a
        field B along +z would with Hex = 2 mu_B B on the spin.
    QuantField : float, default 1e-6  [H]
        Infinitesimal Zeeman seed along z [T], used only when
        ``MagField == 0``.  It lifts exactly degenerate levels so the
        eigenvectors come back in the textbook frame (z-aligned, where Ms
        and Ml are good quantum numbers).  0 disables it.
    Temp : float, default 300
        Temperature [K] for the Boltzmann population of the 3d^n states.
        0 or below keeps only the lowest state.
    TolBoltz : float, default 0.01
        Boltzmann cut-off: only states with weight exp(-(E - E0)/kT) of at
        least ``TolBoltz`` are treated as initial states.
    PolAngl : float, default 0  [H]
        Angle of incidence [deg]: the beam travels along
        k = (sin a, 0, cos a) in crystal axes; linear horizontal
        polarisation is e_h = (cos a, 0, -sin a), vertical e_v = (0, 1, 0).
        A Hamiltonian option only because a field along the beam follows it.
    Pol : str, int or 3-vector, default 'iso'
        Incoming polarisation.  ``'iso'`` (x, y, z averaged, incoherent),
        ``'r'`` / ``'l'`` circular e_R = (e_h - i e_v)/sqrt(2) and
        e_L = -(e_h + i e_v)/sqrt(2), ``'h'`` / ``'v'`` linear e_h / e_v;
        or the codes 1 e_R, 2 e_L, 3 e_h, 4 e_v, 5 iso, 6 self-defined
        (``PolVec``); or a 3-vector [ex, ey, ez] in crystal axes, complex
        allowed, used as given (not normalised).
    PolOut : str, int or 3-vector, default 'iso'
        Outgoing (emitted) polarisation for FY and RIXS, same choices.
        Note that 'h' / 'v' are e_h / e_v of the *incident* beam.
        ``'iso'`` sums x, y and z: the emission averaged over all
        directions (a 4 pi detector).  For a spectrometer at a given
        scattering angle use ``RIXSArm``.
    PolVec, PolOutVec : 3-vector or float, default None
        Self-defined polarisation for ``Pol`` / ``PolOut = 6``: a vector
        [ex, ey, ez] in crystal axes, or a scalar angle chi [deg] for
        cos(chi) e_h + sin(chi) e_v.
    RIXSArm : bool, default False
        Collect the emission at a spectrometer arm, as in a RIXS
        experiment, in `rixs`, `map` and `xes` (FY keeps ``PolOut``, a photodiode readout).
        The arm turns the emitted beam away from the incident one by
        ``TwoTheta``, within the scattering plane -- the crystal xz plane,
        which holds the incident beam and e_h -- so it leaves at
        b = PolAngl + TwoTheta from z; specular reflection is
        TwoTheta = 180 - 2 PolAngl.  ``PolOut`` / ``PolOutVec`` are not
        used there while it is on.
    RIXSArmPol : {'lh + lv', 'lh', 'lv'}, default 'lh + lv'
        Emitted polarisations counted at the arm: lh' = (cos b, 0, -sin b)
        in the scattering plane (e_h turned by ``TwoTheta``) and
        lv = (0, 1, 0) normal to it.  'lh + lv' adds the two intensities:
        a CCD without polarisation analysis.  'lh' or 'lv' alone: a CCD
        behind a polarimeter.  Case and spaces do not matter.
    TwoTheta : float, default None
        Scattering angle 2theta [deg] between the incident and the
        emitted beam, i.e. the arm position; needed when ``RIXSArm`` is
        on.  The in-plane momentum transfer is
        q_par = k [sin(PolAngl + TwoTheta) - sin(PolAngl)],
        k = E / 1973.27 [1/A, E in eV]; zero at specular.
    L3, L2 : float, default 0.3, 0.6
        Core-hole lifetime half widths (HWHM) [eV] below and above
        ``SplitE``.  In FY and RIXS they are the Gamma of the KH
        denominator, not a broadening applied afterwards.
    SplitE : float or None, default None
        Energy [eV] where the width switches from ``L3`` to ``L2``, on the
        resonance scale (``ShiftE`` included).  None takes the midpoint
        (EL3 + EL2)/2 + ShiftE.
    Gap : float, default 0
        If > 0, the width ramps linearly from ``L3`` at ``SplitE`` to
        ``L2`` at ``SplitE + Gap`` [eV] instead of jumping.
    UseProfile : bool, default False
        Switch on the energy-dependent width profile given by
        ``WidthProfile`` and ``WPEnergyRange``.  In TEY and FY (`tey`,
        `fy`, `fy_sticks`) the profile replaces the L3/L2 core-hole width
        inside its windows; in RIXS mode (`rixs`, `map`, `xes`) it
        replaces the final-state width ``Wf`` instead, as a function of
        energy loss, and the core-hole widths keep the L3/L2 rule.
    WPEnergyRange : sequence of float, default None
        Energy windows of the profile, as pairs
        [E1a, E1b, E2a, E2b, ...] [eV], increasing and disjoint.  For TEY
        and FY these are resonance energies on the same scale as
        ``SplitE``; for RIXS they are energy losses.
    WidthProfile : sequence of float, default None
        HWHM [eV] at each window edge, same length as ``WPEnergyRange``:
        inside window i the width runs from ``WidthProfile[2i]`` to
        ``WidthProfile[2i+1]`` along a shape-preserving cubic, exactly as
        the weights of ``WeightRules_.m`` (see `weight_rules`); outside the
        windows the default widths apply.  All values must be > 0.
    Gauss : float, default 0.2
        Gaussian fraction of the pseudo-Voigt line shape (0 Lorentzian,
        1 Gaussian, same HWHM) of the TEY sticks and of the incoherent
        (``Interference=False``) KH resonances.  The coherent KH sum is
        Lorentzian by construction; use ``EinGauss`` for resolution.
    ShiftE : float, default 0
        Rigid shift [eV] of all resonance energies (incident energy).
        RIXS energy losses do not move.
    Str_x : float, default 1
        Linear stretch of the measured incident axis about EAve: the
        photon energy is EAve + (x - EAve) * Str_x, the old-beamline
        monochromator calibration.  Spectra are returned on x itself.
    Wf : float, default 0.1
        Half width (HWHM) [eV] of the final-state (energy-loss) line
        shape in `rixs`, `map` and `xes` -- the RIXS resolution.
    GaussF : float or None, default None
        Gaussian fraction of the final-state line shape; None uses
        ``Gauss``.
    EinGauss : float, default 0
        FWHM [eV] of an extra Gaussian along the incident-energy axis
        (beamline resolution) in `fy`, `rixs` (several energies), `map`
        and `xes`.  Not applied to TEY, whose sticks carry ``Gauss``.
    Interference : bool, default True
        True sums the KH amplitudes coherently over the intermediate
        states (overlapping resonances interfere); False adds the
        resonances incoherently.
    LifetimeYield : bool, default True
        True keeps the 1/(Omega - E + i Gamma) amplitude, so a resonance
        integrates to pi/Gamma: short-lived states fluoresce less.
        False area-normalises each resonance, so its weight does not
        depend on its width.
    FastFY : {'auto', True, False}, default 'auto'
        Which of the two exact FY engines `fy` uses: True the closed form
        (a Lorentzian + dispersive pair per intermediate state, from the
        Gram matrix of the emission dipoles), False the explicit KH loop.
        'auto' takes the cheaper by a cost model.  Only with
        ``Interference=True``; the incoherent sum always loops.
    Tol : float, default 1e-10
        Relative cut-off of the KH sum: intermediate states with
        ``|<m|T|g>|^2 <= Tol * max`` are skipped.
    StickTol : float, default 1e-3
        Energy-loss sticks returned by `rixs` that lie closer than
        ``StickTol`` [eV] are merged (intensity-weighted mean energy).
    CacheFile : str, default ''
        '' keeps the eigenstates in memory only.  A ``.mat`` path keeps
        each diagonalisation on disk between sessions, in the format of
        ctm4VBL.m, so MATLAB/Octave and Python can share it.
    Container : int, default 1
        1-based slot of ``CacheFile`` used by this model.  A slot holds
        one diagonalisation and is overwritten when the parameters change;
        give different models different slots.
    MaxCacheMB : float, default 4096
        Warn when ``CacheFile`` grows beyond this size [MB].
    Edge, EmissionLine : str, default 'L23', '3d'
        Absorption edge and emission channel; only 'L23' / '3d' exist
        today ('K', 'Kalpha', ... are reserved).
    Verbosity : bool, default False
        True prints a report with every spectrum: model summary, cache
        verdict, the lowest multiplets with <S>, <L>, <J> and populations,
        and the timing of each stage.

    Attributes
    ----------
    ion : str
        Label of the current (NAt, Nelec) pair, e.g. 'Ni2+'.
    EAve, EL3, EL2 : float
        Average 2p^5 3d^(n+1) energy and the bare L3 / L2 positions
        (EAve - zeta_2p/2, EAve + zeta_2p) [eV], from AtomicParameters.
    xdefault : ndarray
        Default incident axis: EL3 - 5 to EL2 + 5 eV in 0.1 eV steps,
        shifted by ``ShiftE`` and de-stretched by ``Str_x``.
    Ei, Ef : ndarray
        Eigenvalues [eV] of the 3d^n and 2p^5 3d^(n+1) Hamiltonians, the
        latter on the absolute photon-energy scale (without ``ShiftE``).
    CCi : ndarray
        3d^n eigenvectors (columns), for ground-state analysis.
    wB : ndarray
        Boltzmann factors of the 3d^n states relative to the lowest.
    Sk, Lk, Jk : ndarray
        <S.k>, <L.k>, <J.k> of each 3d^n state along the beam.
    Ssq, Lsq, Jsq : ndarray
        <S^2>, <L^2>, <J^2> of each 3d^n state (term labels).
    sticks : (ndarray, ndarray)
        Absorption sticks (E, f) for the current ``Pol`` and ``Temp``.

    Methods
    -------
    tey(x=None, norm='auto')
        TEY absorption spectrum.
    fy(x=None, norm='auto')
        Fluorescence-yield spectrum (KH, 2p3d channel).
    rixs(eloss=None, ein='L3', norm='auto')
        RIXS spectrum at one or several excitation energies.
    map(x=None, eloss=None, norm='none')
        RIXS plane over an incident axis.
    xes(x=None, eloss=None, norm='none')
        Emission integrated over the incident axis.
    fy_sticks(), fy_from_sticks(x, S, ein_gauss=0)
        FY in closed form, and its re-evaluation on any axis.
    calibrate(x)
        Measured axis to the simulation's energy scale.
    sticks_table(), copy()
        Absorption sticks as a dict; independent copy of the model.
    plot_tey, plot_fy, plot_compare, plot_rixs, plot_map, plot_xes
        The spectra above drawn with matplotlib.

    See Also
    --------
    sticks2band : TEY broadening.
    weight_rules : the window profile behind ``WidthProfile``.

    Notes
    -----
    Energy scales.  Resonances are on the absolute photon-energy scale of
    AtomicParameters plus ``ShiftE``; ``SplitE``, ``WPEnergyRange`` (TEY,
    FY) and a numeric ``ein`` of `rixs` are given on that scale.  The
    incident axes ``x`` of `tey`, `fy`, `map` and `xes` are measured axes,
    mapped onto it through ``Str_x`` (see `calibrate`).

    Caching.  The eigenstates are kept until a [H] option changes.  The
    TEY and FY stick lists are memoised separately, so fits that move only
    widths, shifts, temperature or polarisation never re-diagonalise.
    """

    # -------------------------------- memory cache
    def __init__(self, ion=None, data_dir=None, **params):
        object.__setattr__(self, "_cache", None)
        object.__setattr__(self, "_gram", None)
        object.__setattr__(self, "_xasmem", None)
        object.__setattr__(self, "_fymem", None)
        object.__setattr__(self, "_verb_sticks", False)
        object.__setattr__(self, "_verb_depth", 0)
        object.__setattr__(self, "_data_dir", DATA_DIR)
        for k, v in _PARAMS.items():
            object.__setattr__(self, k, v)
        if ion is not None:
            if isinstance(ion, str):
                self.NAt, self.Nelec = self._ion_to_numbers(ion)
            else:
                raise TypeError("pass the ion as a label ('Ni2+') or set "
                                "NAt=/Nelec= keywords")
        for k, v in params.items():
            if k not in _PARAMS:
                raise TypeError(f"unknown parameter {k!r}")
            setattr(self, k, v)
        self._val_index()          # validate the (NAt, Nelec) pair early

    def __setattr__(self, name, value):
        # The stick memos below carry their own keys, so correctness never
        # depends on this - dropping them with the eigenstates is only there
        # to keep one model from holding a Hamiltonian's worth of memory it
        # can no longer use.
        if name in _HAM_PARAMS:
            object.__setattr__(self, "_cache", None)
            object.__setattr__(self, "_gram", None)
            object.__setattr__(self, "_xasmem", None)
            object.__setattr__(self, "_fymem", None)
        if name in ("PolOut", "PolOutVec"):
            object.__setattr__(self, "_gram", None)
            object.__setattr__(self, "_fymem", None)
        object.__setattr__(self, name, value)

    def copy(self):
        """Independent copy of the model (shares nothing mutable).

        All options are copied; the eigenstates are not, so the copy
        diagonalises again on its first spectrum (or reads ``CacheFile``).

        Returns
        -------
        Ctm4VBL
        """
        new = Ctm4VBL(data_dir=self._data_dir)
        for k in _PARAMS:
            object.__setattr__(new, k, _copy.deepcopy(getattr(self, k)))
        object.__setattr__(new, "_cache", None)
        object.__setattr__(new, "_gram", None)
        object.__setattr__(new, "_xasmem", None)
        object.__setattr__(new, "_fymem", None)
        return new

    def __repr__(self):
        try:
            h = self._exch_field()
            hex_ = (f", Hex=[{h[0]:g} {h[1]:g} {h[2]:g}] eV" if np.any(h)
                    else "")
        except ValueError:          # shown as given; the spectra will raise
            hex_ = f", ExchField={self.ExchField!r}"
        return (f"Ctm4VBL({self.ion}: Z={self.NAt}, 3d^{self.Nelec}, "
                f"10Dq={self.tenDq:g}, Sym={self.Sym}, T={self.Temp:g} K, "
                f"B={self.MagField:g} T{hex_}, "
                f"edge={self.Edge}/{self.EmissionLine})")

    # ---------------------------------------------------------- ion table
    def _store(self):
        return _load_operators(self._data_dir)

    def _ion_to_numbers(self, label):
        labels = self._store()["labels"]
        low = [s.lower() for s in labels]
        if label.strip().lower() not in low:
            raise ValueError(f"unknown ion {label!r}; known: {', '.join(labels)}")
        row = low.index(label.strip().lower()) + 1
        for z, counts, rows in _ION_TABLE:
            if row in rows:
                return z, counts[rows.index(row)]
        raise ValueError(f"ion {label!r} has no operator set")

    def _val_index(self):
        for z, counts, rows in _ION_TABLE:
            if z == self.NAt:
                if self.Nelec in counts:
                    return rows[counts.index(self.Nelec)]
                raise ValueError(f"3d^{self.Nelec} is not tabulated for Z={self.NAt}")
        raise ValueError(f"atomic number {self.NAt} is not tabulated (22..29)")

    # ------------------------------------------------------------ properties
    @property
    def ion(self):
        """Label of the current (NAt, Nelec) pair, e.g. 'Ni2+'."""
        return self._store()["labels"][self._val_index() - 1]

    @property
    def _zeta_p_tab(self):
        return float(self._store()["AP"][self._val_index() - 1, 1])

    @property
    def EAve(self):
        """Average 2p^5 3d^(n+1) energy (AtomicParameters col 1 - zeta_p/2)."""
        ap1 = float(self._store()["AP"][self._val_index() - 1, 0])
        return ap1 - self._zeta_p_tab / 2.0

    @property
    def EL3(self):
        """Bare L3 position EAve - zeta_2p/2 [eV] (no multiplet, no ShiftE)."""
        return self.EAve - self._zeta_p_tab / 2.0

    @property
    def EL2(self):
        """Bare L2 position EAve + zeta_2p [eV] (no multiplet, no ShiftE)."""
        return self.EAve + self._zeta_p_tab

    @property
    def xdefault(self):
        """Default measured axis: (EL3-5 : 0.1 : EL2+5) + ShiftE, de-stretched.

        floor, not round: MATLAB's colon operator stops at or below its end
        point, so round() gave this axis one point more than ctm4VBL.m's
        whenever the span was not a whole number of steps (273 vs 274 for
        Ni2+, overshooting the end by 0.04 eV).  The tests never caught it
        because they all pass an explicit axis.
        """
        n = int(np.floor((self.EL2 + 5 - (self.EL3 - 5)) / 0.1 + 1e-9))
        v = self.EL3 - 5 + 0.1 * np.arange(n + 1) + self.ShiftE
        return self.EAve + (v - self.EAve) / self.Str_x

    @property
    def CCi(self):
        """3d^n eigenvectors (columns, in the OperatorsVBL basis), for
        ground-state analysis."""
        return self._states()["CCi"].copy()

    @property
    def Ei(self):
        """3d^n eigenvalues [eV], ascending."""
        return self._states()["Ei"].copy()

    @property
    def Ef(self):
        """2p^5 3d^(n+1) eigenvalues [eV] on the absolute photon-energy
        scale (``ShiftE`` not included), ascending."""
        return self._states()["Ef"].copy()

    @property
    def wB(self):
        """Boltzmann factors exp(-(Ei - Ei[0])/kT) of the 3d^n states, not
        normalised; [1, 0, 0, ...] for ``Temp <= 0``."""
        C = self._states()
        Ei = C["Ei"]
        if self.Temp <= 0:
            w = np.zeros_like(Ei)
            w[0] = 1.0
            return w
        return np.exp(-(Ei - Ei[0]) / (_KB * self.Temp))

    @property
    def Sk(self):
        """<S.k> of the 3d^n states along the beam (empty for 3d^0)."""
        return self._project(0)

    @property
    def Lk(self):
        """<L.k> of the 3d^n states along the beam (empty for 3d^0)."""
        return self._project(3)

    @property
    def Jk(self):
        """<J.k> = <S.k> + <L.k> along the beam (empty for 3d^0)."""
        sk = self.Sk
        return sk if sk.size == 0 else sk + self.Lk

    def _project(self, col):
        sl = self._states()["SLd"]
        if sl.size == 0:
            return np.zeros(0)
        a = np.deg2rad(self.PolAngl)
        return sl[:, col:col + 3] @ np.array([np.sin(a), 0.0, np.cos(a)])

    @property
    def Ssq(self):
        """<S^2> of the 3d^n states (term label; empty for 3d^0)."""
        return np.asarray(self._states().get("S2d", np.zeros(0))).ravel().copy()

    @property
    def Lsq(self):
        """<L^2> of the 3d^n states (term label; empty for 3d^0)."""
        return np.asarray(self._states().get("L2d", np.zeros(0))).ravel().copy()

    @property
    def Jsq(self):
        """<J^2> of the 3d^n states (term label; empty for 3d^0)."""
        return np.asarray(self._states().get("J2d", np.zeros(0))).ravel().copy()

    @property
    def sticks(self):
        """Absorption lines (E, f) for the current Pol / Temp.

        E [eV] includes ``ShiftE``; lines closer than 0.01 eV are merged.
        """
        E, f, _ = self._xas_sticks()
        return E, f

    def sticks_table(self):
        """Absorption sticks with the bare edge positions.

        Returns
        -------
        dict
            ``'E'``, ``'f'`` (as `sticks`), ``'EL3'``, ``'EL2'`` [eV].
        """
        E, f = self.sticks
        return {"E": E, "f": f, "EL3": self.EL3, "EL2": self.EL2}

    # ------------------------------------------------------------ eigenstates
    def _check_channel(self):
        if self.Edge not in _EDGES:
            extra = " (reserved, not implemented yet)" if self.Edge in _FUTURE_EDGES else ""
            raise NotImplementedError(
                f"Edge {self.Edge!r}{extra} - available: L23")
        if self.EmissionLine not in _LINES:
            extra = (" (reserved, not implemented yet)"
                     if self.EmissionLine in _FUTURE_LINES else "")
            raise NotImplementedError(
                f"EmissionLine {self.EmissionLine!r}{extra} - available: 3d")

    def _split_e(self):
        if self.SplitE is None:
            return (self.EL3 + self.EL2) / 2.0 + self.ShiftE
        return float(self.SplitE)

    def _gauss_f(self):
        return self.Gauss if self.GaussF is None else float(self.GaussF)

    def _width_profile(self):
        """(WPEnergyRange, WidthProfile) as arrays when UseProfile is on."""
        if not self.UseProfile:
            return None
        if self.WPEnergyRange is None or self.WidthProfile is None:
            raise ValueError("UseProfile needs both WPEnergyRange (window "
                             "edges, eV) and WidthProfile (HWHM at each "
                             "edge, eV)")
        L = np.atleast_1d(np.asarray(self.WPEnergyRange, dtype=float)).ravel()
        W = np.atleast_1d(np.asarray(self.WidthProfile, dtype=float)).ravel()
        if np.any(W <= 0):
            raise ValueError("WidthProfile holds half widths and must be "
                             f"> 0 eV; got {W.tolist()}")
        return L, W

    def _core_widths(self, E, split=None, profile=True):
        """Core-hole HWHM at the resonance energies E (ShiftE included).

        The L3/L2 rule of Sticks2Band, replaced inside the WPEnergyRange
        windows by the WidthProfile when UseProfile is on and profile is
        True.  RIXS mode passes profile=False: there the profile is Wf's.
        """
        split = self._split_e() if split is None else split

        def rule(e):
            return _widths(e, self.L3, self.L2, split, self.Gap)

        prof = self._width_profile() if profile else None
        if prof is None:
            return rule(E)
        return weight_rules(E, prof[0], prof[1], base=rule)

    def _final_widths(self, eloss):
        """Final-state HWHM at the energy losses eloss: Wf, or the
        WidthProfile inside its windows when UseProfile is on."""
        prof = self._width_profile()
        if prof is None:
            return np.full(np.shape(eloss), float(self.Wf))
        return weight_rules(eloss, prof[0], prof[1], base=float(self.Wf))

    def _exch_field(self):
        """ExchField as a real 3-vector [Hx, Hy, Hz] in eV."""
        h = self.ExchField
        if h is None:
            return np.zeros(3)
        h = np.asarray(h)
        if h.size != 3:
            raise ValueError("ExchField is a 3-vector (Hx, Hy, Hz) in eV; "
                             f"got {h.size} value(s)")
        if np.iscomplexobj(h):
            if np.any(h.imag):
                raise ValueError("ExchField components are real energies "
                                 "(eV); the i of Sy is applied internally")
            h = h.real
        return h.astype(float).ravel()

    def _quant_axis(self):
        """Unit vector the 3d^n states are quantised along: B when there is
        a field, else the exchange field, else z (the QuantField seed)."""
        if self.MagField == 0:
            h = self._exch_field()
            if np.any(h):
                return h / np.linalg.norm(h)
        B = np.real(np.asarray(self._b_field(), dtype=float))
        return B / np.linalg.norm(B) if np.any(B) else np.array([0.0, 0.0, 1.0])

    def _b_field(self):
        if self.MagField == 0 and self.QuantField > 0:
            # Quantisation seed.  LAPACK returns an ARBITRARY orthonormal
            # basis inside an exactly degenerate subspace, so a round-off
            # change re-rotates the eigenvectors and degenerate stick
            # intensities wobble at ~1e-4.  An infinitesimal Zeeman term
            # along z fixes the frame.  Along z, never along the beam: a
            # beam-following seed would rotate the states with PolAngl and
            # drag PolAngl into the cache identity.  z-only also avoids the
            # mis-sized OppLx_f_d0 for 3d^0.
            return np.array([0.0, 0.0, self.QuantField * _TESLA])
        b = self.MagField * _TESLA
        if self.Bdir is not None:
            th, ph = np.deg2rad(np.asarray(self.Bdir, dtype=float))
            return b * np.array([np.sin(th) * np.cos(ph),
                                 np.sin(th) * np.sin(ph), np.cos(th)])
        a = np.deg2rad(self.PolAngl)
        return b * np.array([np.sin(a), 0.0, np.cos(a)])

    def _euler(self):
        if self.Zaxis is not None and self.CFRot is not None:
            raise ValueError("give either Zaxis or CFRot, not both")
        if self.Zaxis is not None:
            th, ph = np.asarray(self.Zaxis, dtype=float)
            return (ph, th, 0.0)
        if self.CFRot is not None:
            a, b, g = np.asarray(self.CFRot, dtype=float)
            return (a, b, g)
        return None

    def _cf_coeffs(self):
        """V = sum_km B_km C_km in the local frame; B2[m+2], B4[m+4]."""
        B2 = np.zeros(5, dtype=complex)
        B4 = np.zeros(9, dtype=complex)
        B2[0 + 2] = -7.0 * self.Ds
        if self.Sym in (1, 3):
            B4[0 + 4] = 2.1 * self.tenDq - 21.0 * self.Dt
            B4[4 + 4] = 2.1 * np.sqrt(5.0 / 14.0) * self.tenDq
            B4[-4 + 4] = 2.1 * np.sqrt(5.0 / 14.0) * self.tenDq
        else:
            B4[0 + 4] = -1.4 * self.tenDq - 21.0 * self.Dt
            B4[3 + 4] = 1.4 * np.sqrt(10.0 / 7.0) * self.tenDq
            B4[-3 + 4] = -1.4 * np.sqrt(10.0 / 7.0) * self.tenDq
        if self.Sym == 3:
            B2[2 + 2] = B2[-2 + 2] = (np.sqrt(6.0) / 2.0 * self.Du
                                      - 2.0 * np.sqrt(2.0) * self.Dv)
            B4[2 + 4] = B4[-2 + 4] = (3.0 * np.sqrt(2.0 / 5.0) * self.Du
                                      + 3.0 * np.sqrt(6.0 / 5.0) * self.Dv)
        return B2, B4

    def _cf_ham_rotated(self, pre, euler):
        """Crystal-field Hamiltonian from rotated C_km coefficients."""
        B2, B4 = self._cf_coeffs()
        B2 = wigner_D(2, euler) @ B2
        B4 = wigner_D(4, euler) @ B4
        tol = 1e-12 * max(1.0, np.abs(B2).max(), np.abs(B4).max())
        H = None
        for k, Bk in ((2, B2), (4, B4)):
            for m in range(-k, k + 1):
                c = Bk[m + k]
                if abs(c) <= tol:
                    continue
                nm = f"{k}_{-m}" if m < 0 else f"{k}{m}"
                try:
                    O = pre("OppC" + nm)
                except KeyError:
                    raise NotImplementedError(
                        f"the rotated crystal field needs OppC{nm}, which "
                        "OperatorsVBL.mat does not provide; rotations about z "
                        "work with the current set, general tilts need the "
                        "C_(k,+-1) operators") from None
                H = c * O if H is None else H + c * O
        if H is None:
            H = 0.0 * pre("OppC20")
        return (H + H.conj().T) / 2.0

    # ------------------------------------------------- shared disk cache
    #  Same layout as ctm4VBL.m: one MAT v7 file holding a cell/array ContVBL
    #  indexed by Container, rewritten whole.  A diagonalisation cached from
    #  MATLAB or Octave is reusable from a notebook and vice versa.

    def _id_vector(self):
        e = self._euler()
        rot = (1.0, *e) if e is not None else (0.0, 0.0, 0.0, 0.0)
        if self.Bdir is not None:
            bt, bp = np.asarray(self.Bdir, dtype=float)
            bv = (1.0, bt, bp)
        else:
            bv = (0.0, 0.0, 0.0)
        # Appended only when non-zero: an exchange-free Id keeps the length
        # ctm4VBL.m writes, so its cache files stay readable, and any field
        # changes the length, so it can never match an entry made without.
        h = self._exch_field()
        hv = tuple(h) if np.any(h) else ()
        return np.array([
            self.NAt, self.Nelec, self.Red_F2, self.Red_F4, self.RedZd,
            self.Red_F2pd, self.Red_G1pd, self.Red_G3pd, self.tenDq,
            self.Ds, self.Dt, self.MagField, self.Sym, self.Du, self.Dv,
            self.PolAngl * (self.MagField != 0), *rot, *bv,
            self.QuantField * (self.MagField == 0), *hv], dtype=float)

    def _cache_path(self):
        spec = self.CacheFile
        if not spec or str(spec).lower() == "none":
            return None
        return str(spec)

    _NEED = ("Id", "Ei", "Ef", "Dx", "Dy", "Dz", "SLd", "CCi")

    @staticmethod
    def _entry_field(P, name):
        v = P[name][0, 0]
        if scipy.sparse.issparse(v):
            v = v.toarray()
        return np.asarray(v)

    def _disk_read(self, Id):
        path = self._cache_path()
        if path is None or not os.path.isfile(path):
            return None
        try:
            raw = scipy.io.loadmat(path)
        except Exception:
            return None
        if "ContVBL" not in raw:
            return None
        cells = raw["ContVBL"].ravel()
        k = self.Container - 1
        if k < 0 or k >= cells.size:
            return None
        P = cells[k]
        try:
            if not all(n in P.dtype.names for n in self._NEED):
                return None
            stored = self._entry_field(P, "Id").ravel()
            if stored.size != Id.size or not np.allclose(stored, Id, rtol=0, atol=0):
                return None
            C = {n: self._entry_field(P, n) for n in ("Ei", "Ef", "Dx", "Dy",
                                                      "Dz", "SLd", "CCi")}
           
            for n in ("S2d", "L2d", "J2d"):
                if n in P.dtype.names:
                    C[n] = self._entry_field(P, n).ravel()
        except (TypeError, ValueError, KeyError):
            return None
        C["Ei"] = C["Ei"].ravel()
        C["Ef"] = C["Ef"].ravel()
        return C

    def _disk_write(self, Id, C):
        import warnings
        path = self._cache_path()
        if path is None:
            return
        entry = {"Id": Id, "Ei": C["Ei"], "Ef": C["Ef"], "SLd": C["SLd"],
                 "Dx": C["Dx"], "Dy": C["Dy"], "Dz": C["Dz"], "CCi": C["CCi"],
                
                 "S2d": C["S2d"], "L2d": C["L2d"], "J2d": C["J2d"]}
        cells = []
        if os.path.isfile(path):
            try:
                raw = scipy.io.loadmat(path)
                if "ContVBL" in raw:
                    cells = list(raw["ContVBL"].ravel())
            except Exception:
                cells = []
        while len(cells) < self.Container:
            cells.append(np.zeros((0, 0)))
        cells[self.Container - 1] = entry
        obj = np.empty((1, len(cells)), dtype=object)
        for i, c in enumerate(cells):
            obj[0, i] = c
        try:
            scipy.io.savemat(path, {"ContVBL": obj}, do_compression=True)
        except Exception as exc:
            warnings.warn(f"could not write cache file {path!r}: {exc}")
            return
        fsz = os.path.getsize(path) / 1e6
        if fsz > self.MaxCacheMB:
            warnings.warn(
                f"{path} has grown to {fsz:.0f} MB (MaxCacheMB = "
                f"{self.MaxCacheMB}); entries are only replaced when their "
                "Container is reused - delete the file or use per-project "
                "CacheFile names to keep it bounded")

    def _states(self):
        if self._cache is not None:
            return self._cache
        self._check_channel()
        Id = self._id_vector()
        C = self._disk_read(Id)
        if C is not None:
            object.__setattr__(self, "_cache", C)
            return C
        store, S = self._store(), self._store()["S"]
        AP = store["AP"]
        v = self._val_index() - 1
        ne = self.Nelec
        B = self._b_field()
        d0 = ne == 0

        euler = self._euler()

        def cf_ops(pre, dq_names, ds_name, dt_name, du_names=None):
            """Crystal-field Hamiltonian for one configuration."""
            if euler is not None:
                return self._cf_ham_rotated(pre, euler)
            C40, C44, C4_4, C43, C4_3, C20 = dq_names
            if self.Sym in (1, 3):
                dq = 2.1 * (pre(C40) + np.sqrt(5.0 / 14.0) * (pre(C4_4) + pre(C44)))
            else:
                dq = -1.4 * (pre(C40) + np.sqrt(10.0 / 7.0) * (pre(C4_3) - pre(C43)))
            H = dq * self.tenDq - 7.0 * pre(C20) * self.Ds - 21.0 * pre(C40) * self.Dt
            if self.Sym == 3:
                C22, C2_2, C42, C4_2 = du_names
                du = (np.sqrt(6.0) / 2.0 * (pre(C22) + pre(C2_2))
                      + 3.0 * np.sqrt(2.0 / 5.0) * (pre(C42) + pre(C4_2)))
                dv = (-2.0 * np.sqrt(2.0) * (pre(C22) + pre(C2_2))
                      + 3.0 * np.sqrt(6.0 / 5.0) * (pre(C42) + pre(C4_2)))
                H = H + du * self.Du + dv * self.Dv
            return H

        def zeeman(pre, names):
            """(2S + L).B.

            OppSy/OppLy are stored as -i times the operator, so that every
            matrix in OperatorsVBL.mat is strictly real.  The 1j belongs here,
            at the build site: _YFAC[1] restores the Hermitian operator and
            with it [Jx, Jy] = i Jz.  Get it wrong and the y term is not wrong
            but gone - the eigensolver Hermitianises with (H + H')/2, which
            annihilates an anti-Hermitian term exactly.
            """
            Sx, Sy, Sz, Lx, Ly, Lz = names
            n = pre(Sx).shape[0]
            Z = np.zeros((n, n), dtype=complex if B[1] else float)
            comps = [(Sx, Lx), (Sy, Ly), (Sz, Lz)]
            for c, (sn, ln) in enumerate(comps):
                if B[c] == 0:
                    continue
                Sm, Lm = pre(sn), pre(ln)
                if Lm.shape == Sm.shape:
                    Z = Z + _YFAC[c] * (2.0 * Sm + Lm) * B[c]
                else:          
                    import warnings
                    warnings.warn("orbital Zeeman term dropped for one "
                                  "component: operator size mismatch in "
                                  "OperatorsVBL.mat")
                    Z = Z + _YFAC[c] * 2.0 * Sm * B[c]
            return Z

        Hex = self._exch_field()

        def exchange(pre):
            """Hex.S = Hx Sx + Hy Sy + Hz Sz, the mean exchange field.

            OppS*_i and OppS*_f are 3d-shell operators (they vanish on
            2p^5 3d^10), so the field acts on the 3d spin and not on the
            2p hole.  Sy carries the stored -i: _YFAC[1] restores it, for
            the same reason as in zeeman().
            """
            n = pre("OppSx").shape[0]
            X = np.zeros((n, n), dtype=complex if Hex[1] else float)
            for c, sn in enumerate(("OppSx", "OppSy", "OppSz")):
                if Hex[c]:
                    X = X + _YFAC[c] * pre(sn) * Hex[c]
            return X

        # ---------------- initial states: 3d^n
        if d0:
            Ei = np.zeros(1)
            CCi = np.ones((1, 1))
        else:
            def pi(name):
                return _cell(S, name + "_i", ne)
            zd = AP[v, 10] * self.RedZd / 100.0
            F2 = AP[v, 3] * self.Red_F2 / 100.0 
            F4 = AP[v, 4] * self.Red_F4 / 100.0
            F0 = 2.0 / 63.0 * F2 + 2.0 / 63.0 * F4
            H = cf_ops(pi, ("OppC40", "OppC44", "OppC4_4", "OppC43", "OppC4_3",
                            "OppC20"), None, None,
                       ("OppC22", "OppC2_2", "OppC42", "OppC4_2"))
            H = H + pi("OppSOC_d") * zd + pi("OppF0dd") * F0 \
                  + pi("OppF2dd") * F2 + pi("OppF4dd") * F4
            H = H + zeeman(pi, ("OppSx", "OppSy", "OppSz",
                                "OppLx", "OppLy", "OppLz"))
            if Hex.any():
                H = H + exchange(pi)
            if self.Verbosity:
                print(f"Diagonalisation of the 3d^{ne:g} Hamiltonian "
                      f"({H.shape[0]:g} x {H.shape[1]:g})...")
                _t = _time.perf_counter()
            Ei, CCi = np.linalg.eigh((H + H.conj().T) / 2.0)
            if self.Verbosity:
                print(f"   ... done ({_time.perf_counter() - _t:.1f} s).")

        # ---------------- intermediate states: 2p^5 3d^(n+1)
        F2pd = AP[v, 7] * self.Red_F2pd / 100.0 
        G1pd = AP[v, 8] * self.Red_G1pd / 100.0 
        G3pd = AP[v, 9] * self.Red_G3pd / 100.0 
        zdf = AP[v, 11] * self.RedZd / 100.0
        F0pd = G1pd / 15.0 + 3.0 / 70.0 * G3pd
        if d0:
            def pf(name):
                return _dense(S[name + "_f_d0"])
            zp = AP[v, 1] * self.RedZd / 100     # historical d0 convention
            H = cf_ops(pf, ("OppC40", "OppC44", "OppC4_4", "OppC43", "OppC4_3",
                            "OppC20"), None, None,
                       ("OppC22", "OppC2_2", "OppC42", "OppC4_2"))
            H = H + pf("OppSOC_d") * zdf + pf("OppSOC_p") * zp
            H = H + pf("OppF0pd") * F0pd + pf("OppF2pd") * F2pd \
                  + pf("OppG1pd") * G1pd + pf("OppG3pd") * G3pd
            H = H + zeeman(pf, ("OppSx", "OppSy", "OppSz",
                                "OppLx", "OppLy", "OppLz"))
            if Hex.any():
                H = H + exchange(pf)
            T = [_dense(S["OppT1_1_d0"]), _dense(S["OppT11_d0"]),
                 _dense(S["OppT10_d0"])]
        else:
            def pf(name):
                return _cell(S, name + "_f", ne)
            F2f = AP[v, 5] * self.Red_F2 / 100.0 
            F4f = AP[v, 6] * self.Red_F4 / 100.0 
            F0f = 2.0 / 63.0 * F2f + 2.0 / 63.0 * F4f
            zp = AP[v, 1]                          # historical convention
            H = cf_ops(pf, ("OppC40", "OppC44", "OppC4_4", "OppC43", "OppC4_3",
                            "OppC20"), None, None,
                       ("OppC22", "OppC2_2", "OppC42", "OppC4_2"))
            H = H + pf("OppSOC_d") * zdf + pf("OppSOC_p") * zp
            H = H + pf("OppF0pd") * F0pd + pf("OppF2pd") * F2pd \
                  + pf("OppG1pd") * G1pd + pf("OppG3pd") * G3pd
            H = H + pf("OppF0dd") * F0f + pf("OppF2dd") * F2f + pf("OppF4dd") * F4f
            H = H + zeeman(pf, ("OppSx", "OppSy", "OppSz",
                                "OppLx", "OppLy", "OppLz"))
            if Hex.any():
                H = H + exchange(pf)
            T = [_cell(S, "OppT1_1", ne), _cell(S, "OppT11", ne),
                 _cell(S, "OppT10", ne)]
        if self.Verbosity:
            # The one that costs: n_f is 6*(the 3d^(n+1) count), so this is
            # where a call spends its seconds.
            print(f"Diagonalisation of the 2p^5 3d^{ne + 1:g} Hamiltonian "
                  f"({H.shape[0]:g} x {H.shape[1]:g})...")
            _t = _time.perf_counter()
        Ef, CCf = np.linalg.eigh((H + H.conj().T) / 2.0)
        if self.Verbosity:
            print(f"   ... done ({_time.perf_counter() - _t:.1f} s).")
        Ef = Ef + AP[v, 0] - 0.5 * AP[v, 1]

        if self.Verbosity:
            print(f"Transition dipoles in the eigenbasis ({Ei.size:g} x "
                  f"{Ef.size:g}, three Cartesian)...")
            _t = _time.perf_counter()
        Tx = (T[0] - T[1]) / np.sqrt(2.0)
        Ty = 1j * (T[0] + T[1]) / np.sqrt(2.0)
        Tz = T[2]
        # <S>,<L> component diagonals of the 3d^n states: all Sk/Lk (and the
        # shared cache file) ever need
        if d0:
            SLd = np.zeros((1, 0))
            S2d = np.zeros(0)
            L2d = np.zeros(0)
            J2d = np.zeros(0)
        else:
            # The 1j on the y operators is the storage convention, exactly
            # as in zeeman() - without it these two columns come out zero.
            ops = [f * _cell(S, "Opp" + n + "_i", ne)
                   for f, n in zip(_YFAC + _YFAC,
                                   ("Sx", "Sy", "Sz", "Lx", "Ly", "Lz"))]
            SLd = np.column_stack(
                [np.real(np.einsum("ij,jk,ki->i", CCi.conj().T, o, CCi))
                 for o in ops])
            
            ov = [_cell(S, "Opp" + n + "_i", ne) @ CCi
                  for n in ("Sx", "Sy", "Sz", "Lx", "Ly", "Lz")]
            q = [np.real(np.sum(np.abs(m) ** 2, axis=0)) for m in ov]
            j = [np.real(np.sum(np.abs(ov[a] + ov[a + 3]) ** 2, axis=0))
                 for a in (0, 1, 2)]
            S2d = q[0] + q[1] + q[2]
            L2d = q[3] + q[4] + q[5]
            J2d = j[0] + j[1] + j[2]
        if self.Verbosity:
            print(f"   ... done ({_time.perf_counter() - _t:.1f} s).")
        C = {
            "Ei": Ei, "Ef": Ef,
            "Dx": CCi.conj().T @ (Tx @ CCf),
            "Dy": CCi.conj().T @ (Ty @ CCf),
            "Dz": CCi.conj().T @ (Tz @ CCf),
            "SLd": SLd, "S2d": S2d, "L2d": L2d, "J2d": J2d,
            
            "CCi": CCi,
        }
        self._disk_write(Id, C)
        object.__setattr__(self, "_cache", C)
        return C

    # ------------------------------------------------------------- report
    #  'Verbosity',1: 
    def _report_open(self, mode, x=None, norm="auto"):
        """Header, cache verdict and the lowest levels."""
        if not self.Verbosity or self._verb_depth:
            return None                     # xes() runs through map(): one report
        object.__setattr__(self, "_verb_depth", 1)
        object.__setattr__(self, "_verb_sticks", False)
        t0 = _time.perf_counter()
        cold = self._cache is None
        cch = f', cache file "{self.CacheFile}"' if self.CacheFile else ""
        print()
        print("===== ctm4VBL ===================================================")
        print(f"Ion          : {_ion_name(self.NAt, self.Nelec)} 3d^{self.Nelec:g} "
              f"(Z = {self.NAt:g}, AtomicParameters row {self._val_index():g})")
        print(f"Mode         : {mode}, container {self.Container:g}{cch}")
        line = (f"Ligand field : {_sym_name(self.Sym)}, 10Dq = {self.tenDq:g}, "
                f"Ds = {self.Ds:g}, Dt = {self.Dt:g} eV")
        if self.Sym == 3:
            line += f", Du = {self.Du:g}, Dv = {self.Dv:g} eV"
        print(line)
        euler = self._euler()
        if euler is not None:
            e = np.ravel(euler)
            print(f"CF rotation  : zyz Euler [{e[0]:g} {e[1]:g} {e[2]:g}] deg "
                  "(local z off the crystal z)")
        print(f"Reductions   : F2dd {self.Red_F2:g}%, F4dd {self.Red_F4:g}%, "
              f"F2pd {self.Red_F2pd:g}%, G1pd {self.Red_G1pd:g}%, "
              f"G3pd {self.Red_G3pd:g}%, zeta_3d {self.RedZd:g}%")
        if self.MagField:
            B = np.real(np.asarray(self._b_field(), dtype=float))
            nb = np.linalg.norm(B)
            u = B / nb if nb else B
            print(f"Field        : {self.MagField:g} T along "
                  f"[{u[0]:.3f} {u[1]:.3f} {u[2]:.3f}], T = {self.Temp:g} K")
        else:
            print(f"Field        : none, quantisation seed {self.QuantField:g} T "
                  f"along z, T = {self.Temp:g} K")
        h = self._exch_field()
        if np.any(h):
            print(f"Exchange     : Hex = [{h[0]:g} {h[1]:g} {h[2]:g}] eV on the "
                  f"3d spin (|Hex| = {np.linalg.norm(h):g} eV)")
        pol = f"Polarisation : in {_pol_name(self.Pol)}"
        if mode in ("RIXS", "MAP", "XES") and self.RIXSArm:
            ch = self._arm_channels()
            what = ("lh' + lv, no polarimeter" if len(ch) == 2
                    else ("lh'" if ch[0] == "lh" else "lv") + " only, polarimeter")
            tt = ("unset" if self.TwoTheta is None
                  else f"{float(self.TwoTheta):g} deg")
            pol += f", out at the arm, 2theta = {tt} ({what})"
        elif mode != "TEY":
            pol += f", out {_pol_name(self.PolOut)}"
        print(pol + f", incidence {self.PolAngl:g} deg")
        if mode != "RIXS" and x is not None:
            xs = self._stretch(np.atleast_1d(np.asarray(x, dtype=float)))
            print(f"Incident axis: {xs.min():.2f} .. {xs.max():.2f} eV, "
                  f"{xs.size:g} points (Str_x = {self.Str_x:g}, "
                  f"ShiftE = {self.ShiftE:g} eV)")
        print(f"Edges        : EAve = {self.EAve:.2f}, L3 = {self.EL3:.2f}, "
              f"L2 = {self.EL2:.2f} eV")
        print(f"Broadening   : hwhm L3 {self.L3:g} / L2 {self.L2:g} eV, "
              f"split at {self._split_e():g} eV, shape {self.Gauss:g}, "
              f"gap {self.Gap:g}")
        prof = self._width_profile()
        if prof is not None:
            what = ("core-hole hwhm vs resonance energy" if mode in ("TEY", "FY")
                    else "loss hwhm (Wf) vs energy loss")
            print(f"Width profile: {what}, eV:")
            for a, b, wa, wb in zip(prof[0][0::2], prof[0][1::2],
                                    prof[1][0::2], prof[1][1::2]):
                print(f"               [{a:g}, {b:g}]: {wa:g} -> {wb:g}")
        if mode != "TEY":
            print(f"KH options   : interference {_on_off(self.Interference)}, "
                  f"lifetime yield {_on_off(self.LifetimeYield)}, "
                  f"loss hwhm {self.Wf:g}, loss shape {self._gauss_f():g}")
        how = norm
        if how == "auto":
            how = {"TEY": "sticks", "FY": "area", "RIXS": "area"}.get(mode, "none")
        print(f"Normalisation: {how}")
        print("-----------------------------------------------------------------")
        if cold:
            print("Eigenstates  : nothing cached for these parameters -- "
                  "diagonalising.")
        else:
            # only the Hamiltonian parameters key this
            # cache, so a call that changed nothing but Temp, a width, ShiftE,
            # Str_x, the polarisation or an axis is meant to land here.
            print(f"Eigenstates  : from memory (container {self.Container:g}) -- "
                  "no diagonalisation,")
            print("               nothing that keys the cache moved.")
        self._report_levels(self._states())
        return t0

    def _report_levels(self, C, nlev=2):
        """The lowest few LEVELS, microstate by microstate, each summed.

        The per-microstate "pop" is that state's share of the thermal
        population, so a 3-fold degenerate ground level shows 0.333 three
        times and 1 on its summary line - the Boltzmann partition as it is
        usually written.  <S^2>/<L^2>/<J^2> name the term and survive a
        rotation of the basis the eigensolver returns inside a degenerate
        level; the projections do not, which is what QuantField exists to
        pin down.  They are taken along the axis that does the pinning - B
        when MagField != 0, otherwise the exchange field when there is one,
        otherwise the seed's z - because any other axis mixes the
        substates; the header names it whenever it is not z.
        '--' means the number is not available: a 3d^0 ion has no moments,
        and a cache written before <S^2> (or before <J^2>) has none either.
        """
        Ei = np.asarray(C["Ei"]).ravel()
        ng, w = self._ground_selection()
        print(f"Population   : {ng:g} of {Ei.size:g} 3d^n states above the "
              f"{self.TolBoltz:g} cut-off at {self.Temp:g} K.")
        n = Ei.size
        if n < 1:
            return
        # The axis the states are quantised along; z when there is none.
        nq = self._quant_axis()

        tol, maxrows, tolq, toldeg = 1e-3, 30, 1e-2, 2e-4
        sl = np.asarray(C.get("SLd", np.zeros((1, 0))))
        s2 = np.asarray(C.get("S2d", np.zeros(0))).ravel()
        l2 = np.asarray(C.get("L2d", np.zeros(0))).ravel()
        j2 = np.asarray(C.get("J2d", np.zeros(0))).ravel()
        qn = [q for q in (s2, l2, j2) if q.size == n]
        qn = np.column_stack(qn) if qn else None
        lev = np.ones(n, dtype=int)
        i0, k = 0, 1
        for i in range(1, n):
            de = Ei[i] - Ei[i0]
            split = de > tol
            if not split and de > toldeg and qn is not None:
                split = float(np.max(np.abs(qn[i] - qn[i0]))) > tolq
            if split:
                k += 1
                i0 = i
            lev[i] = k
        last = int(np.nonzero(lev <= nlev)[0][-1]) + 1
        shown = min(last, maxrows)
        wsum = float(w[:ng].sum()) or 1.0
        nl = int(lev[shown - 1])
        print(f"Lowest {nl:g} {_pl(nl, 'multiplet', 'multiplets')} of the 3d^n "
              "configuration, microstate by microstate:")
        if np.array_equal(nq, np.array([0.0, 0.0, 1.0])):
            print("    #   E - E1 (eV)       pop      <Sz>      <Lz>      <Jz>"
                  "     <S^2>     <L^2>     <J^2>")
        else:
            print("   (projections along the quantisation axis k = "
                  f"[{nq[0]:.3f} {nq[1]:.3f} {nq[2]:.3f}])")
            print("    #   E - E1 (eV)       pop     <S_k>     <L_k>     <J_k>"
                  "     <S^2>     <L^2>     <J^2>")
        for i in range(shown):
            v = [None] * 6
            if sl.size:
                v[0] = float(sl[i, 0:3] @ nq)
                v[1] = float(sl[i, 3:6] @ nq)
                v[2] = v[0] + v[1]           # <J.k> = <S.k> + <L.k>
            if s2.size:
                v[3], v[4] = float(s2[i]), float(l2[i])
            if j2.size:
                v[5] = float(j2[i])
            row = f"{i + 1:5g} {Ei[i] - Ei[0]:13.3f} {w[i] / wsum:9.3g}"
            for q in v:
                row += f" {'--':>9}" if q is None else f" {q:9.3f}"
            print(row)
            if i == shown - 1 or lev[i + 1] != lev[i]:
                # Over the states the walk put in this level, not a window
                # around this one, and over all of them so a level cut short
                # by maxrows is still summed in full.
                m = lev == lev[i]
                extra = ""
                if i == shown - 1 and m[:shown].sum() < m.sum():
                    extra = (f" ({m.sum() - m[:shown].sum():g} more microstates "
                             "not listed)")
                print(f"      -- multiplet {lev[i]:g}: {m.sum():g}-fold, "
                      f"population {w[m].sum() / wsum:.4g}{extra}")

    def _report_axes(self, Om, eloss, mode):
        if not self.Verbosity:
            return
        if mode == "RIXS":
            if Om.size <= 8:
                print("Excitation   : "
                      + " ".join(f"{v:.2f}" for v in np.ravel(Om)) + " eV")
            else:
                print(f"Excitation   : {Om.size:g} energies, "
                      f"{Om.min():.2f} .. {Om.max():.2f} eV")
        if eloss is not None and np.size(eloss):
            e = np.ravel(eloss)
            print(f"Loss axis    : {e.min():.2f} .. {e.max():.2f} eV, "
                  f"{e.size:g} points.")

    def _report_kh(self, ng, nin, nout, nf, nOm, nL):
        if not self.Verbosity:
            return None
        plane = (f", onto a {nL:g}-point loss axis" if nL
                 else " (integrated, no loss grid)")
        print(f"Kramers-Heisenberg: {ng:g} ground {_pl(ng, 'state', 'states')} x "
              f"{nin:g} in x {nout:g} out {_pl(nin * nout, 'channel', 'channels')} "
              f"over {nf:g}\n               intermediate states and {nOm:g} "
              f"incident {_pl(nOm, 'energy', 'energies')}{plane}...")
        return _time.perf_counter()

    def _report_close(self, t0):
        if t0 is None:
            return
        object.__setattr__(self, "_verb_depth", 0)
        print(f"ctm4VBL done ({_time.perf_counter() - t0:.1f} s in total).")
        print()

    # -------------------------------------------------------- polarisation
    def _pol_vectors(self, pol):
        a = np.deg2rad(self.PolAngl)
        e_v = np.array([0.0, 1.0, 0.0])
        e_h = np.array([np.cos(a), 0.0, -np.sin(a)])
        eR = (e_h - 1j * e_v) / np.sqrt(2.0)
        eL = -(e_h + 1j * e_v) / np.sqrt(2.0)
        if isinstance(pol, str):
            key = pol.lower()
            if key in ("iso", "isotropic", "unpol", "unpolarised", "unpolarized"):
                return [np.eye(3)[i] for i in range(3)], np.full(3, 1.0 / 3.0)
            table = {"r": eR, "er": eR, "c+": eR, "l": eL, "el": eL, "c-": eL,
                     "h": e_h, "eh": e_h, "pi": e_h,
                     "v": e_v, "ev": e_v, "sigma": e_v}
            if key in table:
                return [table[key]], np.ones(1)
            raise ValueError(f"unknown polarisation {pol!r}")
        pol_arr = np.asarray(pol)
        if pol_arr.size == 3:
            return [pol_arr.astype(complex).ravel()], np.ones(1)
        code = int(pol_arr)
        if code == 1:
            return [eR], np.ones(1)
        if code == 2:
            return [eL], np.ones(1)
        if code == 3:
            return [e_h], np.ones(1)
        if code == 4:
            return [e_v], np.ones(1)
        if code == 5:
            return [np.eye(3)[i] for i in range(3)], np.full(3, 1.0 / 3.0)
        if code == 6:
            raise ValueError("Pol = 6 is the self-defined polarisation: set "
                             "PolVec (3-vector in crystal axes, or a scalar "
                             "angle chi for cos(chi)*e_h + sin(chi)*e_v)")
        raise ValueError(
            f"Pol = {code} is not defined (1 eR, 2 eL, 3 e_h, 4 e_v, 5 iso, "
            "6 self-defined via PolVec; the historical coherent [1 1 1] "
            "option 5 was removed)")

    def _self_pol(self, v, name):
        if v is None:
            raise ValueError(f"Pol = 6 (self-defined) needs {name}")
        v = np.asarray(v)
        if v.size == 1:
            chi = np.deg2rad(float(v))
            a = np.deg2rad(self.PolAngl)
            e_h = np.array([np.cos(a), 0.0, -np.sin(a)])
            e_v = np.array([0.0, 1.0, 0.0])
            return np.cos(chi) * e_h + np.sin(chi) * e_v
        if v.size != 3:
            raise ValueError(f"{name} must be a scalar angle or a 3-vector")
        return v.astype(complex).ravel()

    def _pol_in(self):
        p = self.Pol
        if isinstance(p, (int, float)) and not isinstance(p, bool) and p == 6:
            p = self._self_pol(self.PolVec, "PolVec")
        return self._pol_vectors(p)

    def _pol_out(self):
        p = self.PolOut
        if isinstance(p, (int, float)) and not isinstance(p, bool) and p == 6:
            p = self._self_pol(self.PolOutVec, "PolOutVec")
        return self._pol_vectors(p)

    def _arm_channels(self):
        """RIXSArmPol as the arm channels it counts: ('lh', 'lv'), ..."""
        key = str(self.RIXSArmPol).replace(" ", "").replace("'", "").lower()
        ch = {"lh+lv": ("lh", "lv"), "lv+lh": ("lh", "lv"),
              "lh": ("lh",), "lv": ("lv",)}.get(key)
        if ch is None:
            raise ValueError("RIXSArmPol is 'lh + lv' (CCD), 'lh' or 'lv' "
                             f"(CCD behind a polarimeter), not {self.RIXSArmPol!r}")
        return ch

    def _pol_out_rixs(self):
        """Outgoing channels of rixs/map/xes: the spectrometer arm when
        RIXSArm is on, PolOut otherwise.

        The arm turns the emitted beam away from the incident one by
        TwoTheta about y, within the scattering plane xz (the plane of k_in
        and e_h), so it leaves at b = PolAngl + TwoTheta from z.  lv = y is
        normal to that plane and lh' = (cos b, 0, -sin b) lies in it: the
        two polarisations a photon along k_out can carry.  A CCD counts
        both, so their intensities add with weight 1 each - unlike 'iso',
        whose x, y, z also count a channel along k_out.
        """
        if not self.RIXSArm:
            return self._pol_out()
        if self.TwoTheta is None:
            raise ValueError("RIXSArm needs TwoTheta, the scattering angle "
                             "2theta [deg] between incident and emitted beam")
        b = np.deg2rad(self.PolAngl + float(self.TwoTheta))
        vec = {"lh": np.array([np.cos(b), 0.0, -np.sin(b)]),
               "lv": np.array([0.0, 1.0, 0.0])}
        ch = self._arm_channels()
        return [vec[c] for c in ch], np.ones(len(ch))

    @staticmethod
    def _pol_key(ev, w):
        """Channel weights and vectors flattened: what keys the stick memos."""
        return np.concatenate([np.asarray(w, float).ravel()]
                              + [np.asarray(e, complex).view(float).ravel()
                                 for e in ev])

    def _dipole(self, C, e):
        return C["Dx"] * e[0] + C["Dy"] * e[1] + C["Dz"] * e[2]

    def _dipole_rows(self, C, e, n):
        """The first n rows of _dipole, for the populated ground states only.

        <m|T_in|g> is read one g at a time everywhere it is used.
        """
        return (C["Dx"][:n, :] * e[0] + C["Dy"][:n, :] * e[1]
                + C["Dz"][:n, :] * e[2])

    def _ground_selection(self):
        w = self.wB
        below = np.nonzero(w < self.TolBoltz)[0]
        ng = below[0] if below.size else w.size
        return max(int(ng), 1), w

    # -------------------------------------------------------------- sticks
    def _xas_sticks(self):
        """Absorption sticks, memoised on everything they depend on.

        That list is: the Hamiltonian, the incoming polarisation and
        the Boltzmann weights - and ShiftE, but only as a rigid translation,
        added on the way out.  L3, L2, Gauss, SplitE, Gap and the axis are
        NOT in it, because for TEY they act entirely in sticks2band, outside
        any amplitude.  So with the Hamiltonian frozen a whole relaxation
        fit - scale, shift, both widths, the lineshape - reuses one stick
        list and only re-broadens it.
        """
        C = self._states()
        ng, w = self._ground_selection()
        ein, win = self._pol_in()
        key = (self._id_vector(), self._pol_key(ein, win), w[:ng].copy())
        got = self._xasmem
        if got is not None and all(np.array_equal(a, b)
                                   for a, b in zip(got[0], key)):
            E, f = got[1]
            self._say_sticks(f, True)
            return E + self.ShiftE, f, float(f.sum())
        E_list, f_list = [], []
        for g in range(ng):
            Sg = np.zeros(C["Ef"].size)
            for e, wgt in zip(ein, win):
                # ONE ROW of the dipole, not the whole (n_i x n_f) matrix:
                # building it here only to read a single row wastes a factor
                # of n_i, and this loop is >90% of a tey() call.
                d = (C["Dx"][g, :] * e[0] + C["Dy"][g, :] * e[1]
                     + C["Dz"][g, :] * e[2])
                Sg = Sg + wgt * np.abs(d) ** 2
            Sg = Sg * w[g]
            idx = Sg > 1e-5
            f_list.append(Sg[idx])
            E_list.append(np.round((C["Ef"][idx] - C["Ei"][g]) * 100.0) / 100.0)
        E_all = np.concatenate(E_list) if E_list else np.zeros(0)
        f_all = np.concatenate(f_list) if f_list else np.zeros(0)
        E, back = np.unique(E_all, return_inverse=True)      # bincount, not a
        f = np.bincount(back, weights=f_all, minlength=E.size)  # quadratic scan
        object.__setattr__(self, "_xasmem", (key, (E, f)))
        self._say_sticks(f, False)
        
        return E + self.ShiftE, f, float(f.sum())

    def _say_sticks(self, f, from_mem):
        """The stick line, once per public call - not once per _xas_sticks():
        fy() and rixs() both ask for the sticks again on their way out."""
        if self.Verbosity and not self._verb_sticks:
            object.__setattr__(self, "_verb_sticks", True)
            print(f"Sticks       : {f.size:g} absorption lines, "
                  f"total strength {f.sum():.4g}"
                  f"{' (from memory)' if from_mem else ''}.")

    # ---------------------------------------------------------- KH engine
    def _kh_ground(self, C, g, Om, Din, win, Dou, wout, w, split, profile):
        """Ig(final state, Omega) for one thermally populated ground state.

        profile: whether a WidthProfile sets the core-hole widths - True
        for FY, False in RIXS mode, where the profile belongs to Wf.
        """
        Ei, Ef = C["Ei"], C["Ef"]
        dEm = Ef - Ei[g] + self.ShiftE
        Wm = self._core_widths(dEm, split, profile)
        Ig = np.zeros((Ei.size, Om.size))
        for a, wa in enumerate(win):
            amp = Din[a][g, :]
            p = np.abs(amp) ** 2
            if not p.any():
                continue
            keep = p > self.Tol * p.max()
            ak, dk, Wk = amp[keep], dEm[keep], Wm[keep]
            if self.Interference and not self.LifetimeYield:
                ak = ak * np.sqrt(Wk / np.pi)   # area-normalise each resonance
            for b, wb in enumerate(wout):
                Dk = np.conj(Dou[b][:, keep])
                wt = w[g] * wa * wb
                if self.Interference:
                    G = ak[:, None] / ((Om[None, :] - dk[:, None])
                                       + 1j * Wk[:, None])
                    Ig += wt * np.abs(Dk @ G) ** 2
                else:
                    P = _pseudo_voigt(Om[None, :], dk[:, None],
                                      Wk[:, None], self.Gauss)
                    if self.LifetimeYield:
                        P = (np.pi / Wk[:, None]) * P
                    Ig += wt * ((np.abs(Dk) ** 2)
                                @ ((np.abs(ak) ** 2)[:, None] * P))
        return Ig

    # ------------------------------------------------- FY 
    # FY(Omega) = SUM_f I(f,Omega) needs no f resolution, and SUM_f is exactly
    # a Hermitian form in the intermediate states,
    #
    #     SUM_f |SUM_m D*_fm G_m|^2 = SUM_mm' N_mm' G_m G*_m',   N = D^H D,
    #
    # so the final-state dimension can be summed once into the Gram N instead
    # of being carried through the Omega loop.  

    def _fy_gram(self):
        """N = SUM_q w_q D_q^H D_q, cached against the eigenstates."""
        key = self._id_vector()
        eout, wout = self._pol_out()
        pol = np.concatenate([np.asarray(wout, float).ravel()]
                             + [np.asarray(e, complex).view(float).ravel()
                                for e in eout])
        got = self._gram
        if got is not None and np.array_equal(got[0], key) \
                and np.array_equal(got[1], pol):
            return got[2]
        C = self._states()
        N = None
        for b, wb in enumerate(wout):
            A = self._dipole(C, eout[b])
            # OperatorsVBL.mat is real and the Hamiltonian real symmetric, so
            # Dx/Dz come out real and Dy purely imaginary (the stored -i).
            # A^H A is then a real product: four times fewer flops, half the
            # memory of forcing it complex.
            if not np.any(A.imag):
                G = A.real.T @ A.real
            elif not np.any(A.real):
                G = A.imag.T @ A.imag
            else:
                G = A.conj().T @ A
            N = wb * G if N is None else N + wb * G
        if np.iscomplexobj(N) and not np.any(N.imag):
            N = np.ascontiguousarray(N.real)
        object.__setattr__(self, "_gram", (key, pol, N))
        return N

    def _fy_width_groups(self, C, ng):
        """Populated ground states sharing one core-hole width vector.

        W depends on the ground state only through which side of SplitE each
        resonance energy falls on, and the populated states span ~kT, so they
        normally give one vector and the kernel below is built once.  A
        WidthProfile is a smooth function of the resonance energy, so with
        UseProfile each distinct ground-state energy is its own group.
        """
        Ei, Ef = C["Ei"], C["Ef"]
        split = self._split_e()
        groups = []
        for g in range(ng):
            W = self._core_widths(Ef - Ei[g] + self.ShiftE, split)
            for gl, W0 in groups:
                if np.array_equal(W0, W):
                    gl.append(g)
                    break
            else:
                groups.append(([g], W))
        return groups

    def _fy_sticks(self):
        """The stick list on the caller's energy scale (ShiftE applied)."""
        S, _ = self._fy_sticks_mem()
        return {**S, "E": S["E"] + self.ShiftE,
                "Str_x": float(self.Str_x), "EAve": float(self.EAve)}

    def _fy_sticks_mem(self):
        """FY as a Lorentzian + dispersive pair per intermediate state.

        FY(Om) = SUM_k [aD_k*(Om-E_k) + aL_k*W_k] / [(Om-E_k)^2 + W_k^2]

        with aD = 2*Re(c), aL = 2*Im(c) and
        c_k = a_k * SUM_k' N_kk' conj(a_k') / z_kk'.  Ei(g) and ShiftE cancel
        in E_k - E_k', so the kernel depends on the ground state only through
        W.  
        """
        C = self._states()
        ng, w = self._ground_selection()
        ein, win = self._pol_in()
        eout, wout = self._pol_out()
        groups = self._fy_width_groups(C, ng)
        key = (self._id_vector(), self._pol_key(ein, win),
               self._pol_key(eout, wout),
               np.concatenate([np.asarray(gl, float) for gl, _ in groups]
                              + [W for _, W in groups]),
               np.array([len(gl) for gl, _ in groups], float),
               w[:ng].copy(),
               np.array([self.Tol, float(self.LifetimeYield)]))
        got = self._fymem
        if got is not None and all(np.array_equal(a, b)
                                   for a, b in zip(got[0], key)):
            return got[1], True

        N = self._fy_gram()
        Ei, Ef = C["Ei"], C["Ef"]
        nf, na = Ef.size, len(win)
        Din = [self._dipole_rows(C, e, ng) for e in ein]
        E, aL, aD, Wo = [], [], [], []
        for gl, W in groups:
            X = np.zeros((nf, len(gl) * na), complex)
            for j, g in enumerate(gl):
                for a in range(na):
                    amp = Din[a][g, :].copy()
                    p = np.abs(amp) ** 2
                    if p.any():
                        amp[p <= self.Tol * p.max()] = 0.0
                    else:
                        amp[:] = 0.0
                    if not self.LifetimeYield:
                        amp = amp * np.sqrt(W / np.pi)
                    X[:, j * na + a] = amp
          
            Xc = np.conj(X)
            nb = max(1, int(1e6 // (8 * nf)))    # ~1 MB of block, i.e. L2
            KrX = np.zeros((nf, X.shape[1]), complex)
            KiX = np.zeros((nf, X.shape[1]), complex)
            for c0 in range(0, nf, nb):
                c = slice(c0, min(c0 + nb, nf))
                ddc = Ef[:, None] - Ef[None, c]
                swc = W[:, None] + W[None, c]
                Kc = N[:, c] / (ddc * ddc + swc * swc)
                Zc = Xc[c, :]
                Krc, Kic = Kc * ddc, Kc * swc
                KrX += Krc @ Zc.real + 1j * (Krc @ Zc.imag)
                KiX += Kic @ Zc.real + 1j * (Kic @ Zc.imag)
            Cc = X * (KrX + 1j * KiX)
            del KrX, KiX, Xc
            for j, g in enumerate(gl):
                c = Cc[:, j * na:(j + 1) * na] @ (w[g] * np.asarray(win, float))
                nz = np.nonzero(c)[0]
                if nz.size == 0:
                    continue
                E.append(Ef[nz] - Ei[g])
                aL.append(2.0 * c[nz].imag)
                aD.append(2.0 * c[nz].real)
                Wo.append(W[nz])
        cat = (np.concatenate(E) if E else np.zeros(0),
               np.concatenate(aL) if aL else np.zeros(0),
               np.concatenate(aD) if aD else np.zeros(0),
               np.concatenate(Wo) if Wo else np.zeros(0))
        S = {"E": cat[0], "aL": cat[1], "aD": cat[2], "W": cat[3]}
        object.__setattr__(self, "_fymem", (key, S))
        return S, False

    @staticmethod
    def _fy_band(Om, S):
        """Evaluate an FY stick list on an incident-energy axis."""
        Om = np.atleast_1d(np.asarray(Om, float)).ravel()
        E, aL, aD, W = S["E"], S["aL"], S["aD"], S["W"]
        y = np.zeros(Om.size)
        for c0 in range(0, E.size, 1024):     # bound the temporary, not the axis
            c = slice(c0, min(c0 + 1024, E.size))
            d = Om[None, :] - E[c][:, None]
            y += ((aD[c][:, None] * d + (aL[c] * W[c])[:, None])
                  / (d * d + (W[c] * W[c])[:, None])).sum(axis=0)
        return y

    def _fy_use_fast(self, Om):
        """Pick the cheaper of the two exact FY paths (see ctm4VBL.m)."""
        spec = self.FastFY
        if not self.Interference:
            return False
        if isinstance(spec, str):
            if spec.lower() in ("on", "true"):
                return True
            if spec.lower() in ("off", "false"):
                return False
            if spec.lower() != "auto":
                raise ValueError("'FastFY' is 'auto' (default), True or "
                                 f"False, not {spec!r}")
        elif spec is not None:
            return bool(spec)
        C = self._states()
        ng, _ = self._ground_selection()
        ein, win = self._pol_in()
        eout, wout = self._pol_out()
        Din = [self._dipole(C, e) for e in ein]
        nf, ni, nOm = C["Ef"].size, C["Ei"].size, np.asarray(Om).size
        nk, n = 0, 0
        for g in range(ng):
            for a in range(len(win)):
                p = np.abs(Din[a][g, :]) ** 2
                if not p.any():
                    continue
                nk += int((p > self.Tol * p.max()).sum())
                n += 1
        nk = nf if n == 0 else nk / n
        npart = len(self._fy_width_groups(C, ng))
        c_loop = ng * len(win) * len(wout) * ni * nk * nOm
        c_fast = (30 * npart * nf ** 2 + 2 * ng * len(win) * nf ** 2
                  + ng * nf * nOm)
        return c_fast < c_loop

    def _kh(self, Om):
        """I(final state, Omega) summed over the populated ground states."""
        C = self._states()
        ng, w = self._ground_selection()
        ein, win = self._pol_in()
        eout, wout = self._pol_out()
        split = self._split_e()
        Om = np.atleast_1d(np.asarray(Om, dtype=float))
        Din = [self._dipole(C, e) for e in ein]
        Dou = [self._dipole(C, e) for e in eout]
        I = np.zeros((C["Ei"].size, Om.size))
        _t = self._report_kh(ng, len(win), len(wout), C["Ef"].size, Om.size, 0)
        for g in range(ng):
            I += self._kh_ground(C, g, Om, Din, win, Dou, wout, w, split, True)
        if _t is not None:
            print(f"   ... done ({_time.perf_counter() - _t:.1f} s).")
        return I

    def _plane(self, Om, eloss, mode="MAP"):
        """RIXS plane: per ground state, final states broadened on the loss axis."""
        C = self._states()
        Ei = C["Ei"]
        ng, w = self._ground_selection()
        ein, win = self._pol_in()
        eout, wout = self._pol_out_rixs()
        split = self._split_e()
        Om = np.atleast_1d(np.asarray(Om, dtype=float))
        el = np.asarray(eloss, dtype=float)
        Din = [self._dipole(C, e) for e in ein]
        Dou = [self._dipole(C, e) for e in eout]
        I = np.zeros((Ei.size, Om.size))
        M = np.zeros((el.size, Om.size))
        sticks_E, sticks_I = [], []
        self._report_axes(Om, el, mode)
        _t = self._report_kh(ng, len(win), len(wout), C["Ef"].size,
                             Om.size, el.size)
        for g in range(ng):
            Ig = self._kh_ground(C, g, Om, Din, win, Dou, wout, w, split, False)
            I += Ig
            B = _pseudo_voigt(el[None, :], (Ei - Ei[g])[:, None],
                              self._final_widths(Ei - Ei[g])[:, None],
                              self._gauss_f())
            M += B.T @ Ig
            sticks_E.append(Ei - Ei[g])
            sticks_I.append(Ig)
        if _t is not None:
            print(f"   ... done ({_time.perf_counter() - _t:.1f} s).")
        return I, M, np.concatenate(sticks_E), np.vstack(sticks_I)

    def _merge_sticks(self, E, I):
        order = np.argsort(E)
        E, I = E[order], I[order]
        groups = np.concatenate([[0], np.cumsum(np.diff(E) > self.StickTol)])
        n = groups[-1] + 1
        En = np.zeros(n)
        In = np.zeros((n, I.shape[1]))
        for i in range(n):
            m = groups == i
            wgt = I[m].sum(axis=1)
            En[i] = (E[m] * wgt).sum() / wgt.sum() if wgt.sum() > 0 else E[m].mean()
            In[i] = I[m].sum(axis=0)
        keep = In.sum(axis=1) > 0
        return En[keep], In[keep]

    # ----------------------------------------------------------- axes/norm
    def _incident_axis(self, x):
        if x is None:
            return self.xdefault
        return np.atleast_1d(np.asarray(x, dtype=float))

    def _stretch(self, x):
        """Measured axis -> true photon energy: EAve + (x - EAve)*Str_x.

        The linear monochromator calibration of old beamlines, pivoted at
        the ion's EAve so a fitted Str_x does not depend on the scan range.
        """
        return self.EAve + (x - self.EAve) * self.Str_x

    def calibrate(self, x):
        """Measured energies -> the simulation's absolute energy scale.

        With Str_x and ShiftE from a fit, this puts the experimental axis on
        the same scale as the (ShiftE = 0) simulation:
        EAve + (x - EAve)*Str_x - ShiftE.

        Parameters
        ----------
        x : array_like
            Measured incident energies [eV].

        Returns
        -------
        ndarray
            The same points on the scale of `Ef` and `EL3` / `EL2`.
        """
        x = np.atleast_1d(np.asarray(x, dtype=float))
        return self.EAve + (x - self.EAve) * self.Str_x - self.ShiftE

    def _resolve_ein(self, ein):
        if isinstance(ein, str):
            key = ein.lower()
            if key == "l3":
                return np.array([self.EL3 + self.ShiftE])
            if key == "l2":
                return np.array([self.EL2 + self.ShiftE])
            if key == "eave":
                return np.array([self.EAve + self.ShiftE])
            if key in ("max", "xas"):
                grid = np.arange(self.EL3 - 5, self.EL2 + 5, 0.05) + self.ShiftE
                E, f, _ = self._xas_sticks()
                y = sticks2band(grid, E, f, self.L3, self.L2,
                                self._split_e(), self.Gap, self.Gauss)
                return np.array([grid[int(np.argmax(y))]])
            raise ValueError(f"unknown Ein {ein!r} (number, 'L3', 'L2', 'max')")
        return np.atleast_1d(np.asarray(ein, dtype=float))

    @staticmethod
    def _area_norm(y, ax):
        y = np.asarray(y, dtype=float)
        if y.ndim == 1:
            a = _trapz(y, ax) if ax.size == y.size and ax.size > 1 else y.sum()
            return y / a if a != 0 else y
        a = (_trapz(y, ax, axis=0)
             if ax.size == y.shape[0] and ax.size > 1 else y.sum(axis=0))
        a = np.where(a == 0, 1.0, a)
        return y / a

    @staticmethod
    def _needs_xas(how, mode):
        """Does this normalisation read the absorption sticks back?"""
        if how == "auto":
            how = {"TEY": "sticks", "FY": "area", "RIXS": "area"}.get(mode, "none")
        return how.lower() in ("sticks", "xas")

    def _normalise(self, y, how, mode, ax, sticksum, xas_ref=None):
        if how == "auto":
            how = {"TEY": "sticks", "FY": "area", "RIXS": "area"}.get(mode, "none")
        how = how.lower()
        if how == "none":
            return y
        if how == "sticks":
            return y / sticksum if sticksum else y
        if how == "max":
            if y.ndim == 1:
                m = np.abs(y).max()
                return y / m if m else y
            m = np.abs(y).max(axis=0)
            return y / np.where(m == 0, 1.0, m)
        if how == "area":
            return self._area_norm(y, ax)
        if how == "xas":
            s = y.sum()
            return y * xas_ref.sum() / s if s else y
        raise ValueError(f"unknown Norm {how!r}")

    def _ein_gauss(self, y, Om):
        if self.EinGauss <= 0 or Om.size < 2:
            return y
        sg = self.EinGauss / (2.0 * np.sqrt(2.0 * np.log(2.0)))
        K = np.exp(-(Om[:, None] - Om[None, :]) ** 2 / (2.0 * sg ** 2))
        K = K / K.sum(axis=1, keepdims=True)
        return y @ K.T if y.ndim > 1 else K @ y

    # ------------------------------------------------------------- spectra
    def tey(self, x=None, norm="auto"):
        """Total-electron-yield (absorption) spectrum.

        The dipole absorption sticks of the thermally populated 3d^n states
        are broadened with `sticks2band`: pseudo-Voigts of HWHM ``L3`` /
        ``L2`` split at ``SplitE`` (``Gap``, ``Gauss``), or the
        ``WidthProfile`` inside its windows when ``UseProfile`` is on.

        Parameters
        ----------
        x : array_like, optional
            Measured incident-energy axis [eV]; mapped to photon energy
            through ``Str_x``.  Default `xdefault`.
        norm : {'auto', 'sticks', 'area', 'max', 'none'}, default 'auto'
            'sticks' (the 'auto' choice for TEY) divides by the total stick
            strength, so the spectrum integrates to ~1 over photon energy
            (the Lorentzian tails outside the axis aside);
            'area' sets the trapezoidal area over ``x`` to 1; 'max' the
            peak to 1; 'none' returns the raw sum.

        Returns
        -------
        x : ndarray
            The incident axis, as given.
        y : ndarray
            The spectrum on ``x``.
        """
        x = self._incident_axis(x)
        t0 = self._report_open("TEY", x, norm)
        xs = self._stretch(x)
        E, f, ssum = self._xas_sticks()
        if t0 is not None:
            print(f"Broadening the sticks onto {x.size:g} points...")
        prof = self._width_profile() or (None, None)
        y = sticks2band(xs, E, f, self.L3, self.L2, self._split_e(),
                        self.Gap, self.Gauss,
                        wp_range=prof[0], wp_widths=prof[1])
        y = self._normalise(y, norm, "TEY", x, ssum)
        self._report_close(t0)
        return x, y

    def fy(self, x=None, norm="auto"):
        """Fluorescence-yield spectrum from the Kramers-Heisenberg formula.

        ::

            FY(Omega) = sum_f | sum_m <f|T_out|m> <m|T_in|g>
                                      / (Omega - E_m + E_g + i Gamma_m) |^2

        summed over the populated ground states g (Boltzmann weights), the
        polarisation channels and all 3d^n final states f of the 2p3d
        decay.  Gamma_m is the L3/L2
        core-hole width of the resonance, or the ``WidthProfile`` inside
        its windows when ``UseProfile`` is on.  ``FastFY`` picks the
        closed-form or the loop engine; both give the same result.

        Parameters
        ----------
        x : array_like, optional
            Measured incident-energy axis [eV] (``Str_x`` applies).
            Default `xdefault`.
        norm : {'auto', 'area', 'sticks', 'max', 'none'}, default 'auto'
            'area' (the 'auto' choice for FY) sets the area over ``x`` to
            1; 'sticks' divides by the total absorption stick strength;
            'max' and 'none' as in `tey`.

        Returns
        -------
        x : ndarray
            The incident axis, as given.
        y : ndarray
            FY on ``x``, convolved with ``EinGauss`` when it is > 0.
        """
        x = self._incident_axis(x)
        t0 = self._report_open("FY", x, norm)
        xs = self._stretch(x)
   
        ssum = self._xas_sticks()[2] if self._needs_xas(norm, "FY") else 0.0
        if self._fy_use_fast(xs):
            fy = self._fy_band(xs, self._fy_sticks_reported(xs))
        else:
            fy = self._kh(xs).sum(axis=0)
        y = self._ein_gauss(fy, xs)
        y = self._normalise(y, norm, "FY", x, ssum)
        self._report_close(t0)
        return x, y

    def _fy_sticks_reported(self, Om):
        """_fy_sticks with the same report lines ctm4VBL.m prints."""
        C = self._states()
        ng, _ = self._ground_selection()
        ein, win = self._pol_in()
        eout, wout = self._pol_out()
        t = self._report_kh(ng, len(win), len(wout), C["Ef"].size,
                            np.asarray(Om).size, 0)
        S0, from_mem = self._fy_sticks_mem()
        S = {**S0, "E": S0["E"] + self.ShiftE,
             "Str_x": float(self.Str_x), "EAve": float(self.EAve)}
        if t is not None:
            if from_mem:
             
                print("   closed form: FY sticks from memory -- no kernel"
                      "\n               rebuilt, nothing that keys them moved.")
            else:
                npart = len(self._fy_width_groups(C, ng))
                print(f"   closed form: {npart:g} {_pl(npart, 'kernel', 'kernels')}"
                      f" over {C['Ef'].size:g} intermediate "
                      f"{_pl(C['Ef'].size, 'state', 'states')} "
                      f"({npart:g} width {_pl(npart, 'group', 'groups')}).")
            print(f"   ... done ({_time.perf_counter() - t:.1f} s, "
                  f"{S['E'].size:g} FY {_pl(S['E'].size, 'stick', 'sticks')}).")
        return S

    def fy_sticks(self):
        """FY in closed form: one Lorentzian + dispersive pair per
        intermediate state, as {'E', 'aL', 'aD', 'W', 'Str_x', 'EAve'}.

        Re-evaluate it on any incident axis with fy_from_sticks - the axis
        itself, ShiftE, Str_x and EinGauss are all free after the fact.

        L3/L2 are NOT: they are the lifetime widths inside the resonant
        denominator, so changing them changes which resonances interfere,
        not just the width of a line.  The same holds for a WidthProfile:
        with UseProfile on it is built into the sticks' 'W' here.

        Same object as ctm4VBL.m's Out.FYSticks / FYSticks2Band.

        Returns
        -------
        dict
            ``'E'`` resonance energies [eV] (``ShiftE`` included), ``'aL'``
            and ``'aD'`` Lorentzian and dispersive amplitudes, ``'W'`` the
            half widths [eV], plus ``'Str_x'`` and ``'EAve'`` for the
            axis mapping.  FY(Omega) = sum_k [aD_k (Omega - E_k) +
            aL_k W_k] / [(Omega - E_k)^2 + W_k^2].
        """
        return self._fy_sticks()

    @staticmethod
    def fy_from_sticks(x, S, ein_gauss=0.0):
        """Rebuild FY from a stored stick list on the axis x [eV].

        A static method: no model, no diagonalisation, only the dict
        returned by `fy_sticks`.

        Parameters
        ----------
        x : array_like
            Measured incident-energy axis [eV]; ``S['Str_x']`` and
            ``S['EAve']`` map it to photon energy as in `fy`.
        S : dict
            FY sticks from `fy_sticks`.  Shift ``S['E']`` to move them.
        ein_gauss : float, default 0
            FWHM [eV] of an incident-energy Gaussian, as ``EinGauss``.

        Returns
        -------
        ndarray
            FY on ``x``, not normalised.
        """
        x = np.atleast_1d(np.asarray(x, float)).ravel()
        xs = S.get("EAve", 0.0) + (x - S.get("EAve", 0.0)) * S.get("Str_x", 1.0)
        y = Ctm4VBL._fy_band(xs, S)
        if ein_gauss > 0 and xs.size > 1:
            sg = ein_gauss / (2 * np.sqrt(2 * np.log(2)))
            K = np.exp(-((xs[:, None] - xs[None, :]) ** 2) / (2 * sg * sg))
            y = (K / K.sum(axis=1, keepdims=True)) @ y
        return y

    def rixs(self, eloss=None, ein="L3", norm="auto"):
        """RIXS cut(s) at excitation energy 'ein' (number | 'L3' | 'L2' | 'max').

        The KH intensity of every 3d^n final state, at each excitation
        energy, broadened along energy loss with a pseudo-Voigt of HWHM
        ``Wf`` (shape ``GaussF``).  With ``UseProfile`` on, the
        ``WidthProfile`` sets that final-state width inside its windows,
        read as energy losses; the core-hole widths keep the L3/L2 rule.
        The emission is counted in the ``PolOut`` channels, or, with
        ``RIXSArm`` on, at the spectrometer arm (``TwoTheta``,
        ``RIXSArmPol``).

        Parameters
        ----------
        eloss : array_like, optional
            Energy-loss axis [eV].  Default: -1 eV to the highest 3d^n
            level + 1 eV, in 0.02 eV steps.
        ein : float, array_like or str, default 'L3'
            Excitation energy [eV] on the resonance scale (``ShiftE``
            included, ``Str_x`` not applied), or 'L3' / 'L2' / 'EAve'
            (bare edge + ``ShiftE``), or 'max' (the TEY maximum, on a
            0.05 eV grid).
        norm : {'auto', 'area', 'sticks', 'max', 'none'}, default 'auto'
            'area' (the 'auto' choice) sets each cut's area over ``eloss``
            to 1; others as in `tey`.

        Returns
        -------
        eloss : ndarray
            The loss axis.
        y : ndarray
            Shape of ``eloss`` for a scalar ``ein``, (n_loss, n_ein)
            otherwise.
        out : dictionary
            ``'ein'`` the resolved excitation energies, ``'sticks_eloss'``
            and ``'sticks_I'`` (n_sticks x n_ein) the unbroadened peaks
            merged within ``StickTol``, ``'emission'`` their emitted
            photon energies ein - eloss.
        """
        t0 = self._report_open("RIXS", None, norm)
        if eloss is None:
            C = self._states()
            lo = min((C["Ei"] - C["Ei"][0]).min(), 0.0) - 1.0
            hi = (C["Ei"] - C["Ei"][0]).max() + 1.0
            eloss = np.arange(lo, hi + 0.02, 0.02)
        eloss = np.atleast_1d(np.asarray(eloss, dtype=float))
        Om = self._resolve_ein(ein)
        _, _, ssum0 = self._xas_sticks()
        _, M, sE, sI = self._plane(Om, eloss, "RIXS")
        M = self._ein_gauss(M, Om)
        sE, sI = self._merge_sticks(sE, sI)
        ssum = ssum0           
        y = M[:, 0] if Om.size == 1 else M
        y = self._normalise(y, norm, "RIXS", eloss, ssum)
        out = {"ein": Om if Om.size > 1 else float(Om[0]),
               "sticks_eloss": sE, "sticks_I": sI,
               "emission": Om[None, :] - sE[:, None]}
        self._report_close(t0)
        return eloss, y, out

    def map(self, x=None, eloss=None, norm="none"):
        """RIXS plane over an incident-energy axis.

        `rixs` at every point of ``x``, convolved with ``EinGauss`` along
        the incident axis.  ``UseProfile`` acts on ``Wf`` and ``RIXSArm``
        on the emission as in `rixs`.

        Parameters
        ----------
        x : array_like, optional
            Measured incident-energy axis [eV] (``Str_x`` applies).
            Default `xdefault`.
        eloss : array_like, optional
            Energy-loss axis [eV]; default as in `rixs`.
        norm : {'none', 'area', 'max', 'sticks'}, default 'none'
            Applied column by column; see `tey`.

        Returns
        -------
        x : ndarray
            The incident axis, as given.
        eloss : ndarray
            The loss axis.
        plane : ndarray, shape (n_loss, n_x)
            Intensity.
        """
        x = self._incident_axis(x)
        t0 = self._report_open("MAP", x, norm)
        xs = self._stretch(x)
        if eloss is None:
            C = self._states()
            lo = min((C["Ei"] - C["Ei"][0]).min(), 0.0) - 1.0
            hi = (C["Ei"] - C["Ei"][0]).max() + 1.0
            eloss = np.arange(lo, hi + 0.02, 0.02)
        eloss = np.atleast_1d(np.asarray(eloss, dtype=float))
        _, _, ssum = self._xas_sticks()
        _, M, _, _ = self._plane(xs, eloss, "MAP")
        M = self._ein_gauss(M, xs)
        out = self._normalise(M, norm, "MAP", eloss, ssum)
        self._report_close(t0)
        return x, eloss, out

    def xes(self, x=None, eloss=None, norm="none"):
        """Emission integrated over the incident axis.

        The `map` plane summed over ``x``: the 2p3d emission spectrum
        excited across the whole edge, on the energy-loss axis (at the
        spectrometer arm when ``RIXSArm`` is on).

        Parameters
        ----------
        x, eloss : array_like, optional
            Incident and loss axes [eV], as in `map`.
        norm : {'none', 'area', 'max', 'sticks'}, default 'none'
            See `tey`.

        Returns
        -------
        eloss : ndarray
            The loss axis.
        y : ndarray
            Integrated intensity on ``eloss``.
        """
        t0 = self._report_open("XES", x, norm)
        x, eloss, M = self.map(x, eloss, norm="none")
        _, _, ssum = self._xas_sticks()
        y = self._normalise(M.sum(axis=1), norm, "XES", eloss, ssum)
        self._report_close(t0)
        return eloss, y

    # --------------------------------------------------------------- plots
    def _plt(self):
        import matplotlib.pyplot as plt
        return plt

    def plot_tey(self, x=None, ax=None, **kw):
        """Plot `tey` on ``ax`` (default: the current axes).

        Extra keywords go to ``ax.plot``.  Returns the axes.
        """
        plt = self._plt()
        x, y = self.tey(x)
        ax = ax or plt.gca()
        ax.plot(x, y, **kw)
        ax.set_xlabel("incident energy (eV)")
        ax.set_ylabel("TEY (norm.)")
        ax.set_title(f"{self.ion} L$_{{2,3}}$ TEY")
        return ax

    def plot_fy(self, x=None, ax=None, **kw):
        """Plot `fy` on ``ax`` (default: the current axes).

        Extra keywords go to ``ax.plot``.  Returns the axes.
        """
        plt = self._plt()
        x, y = self.fy(x)
        ax = ax or plt.gca()
        ax.plot(x, y, **kw)
        ax.set_xlabel("incident energy (eV)")
        ax.set_ylabel("FY (norm.)")
        ax.set_title(f"{self.ion} L$_{{2,3}}$ FY")
        return ax

    def plot_compare(self, x=None, ax=None):
        """Overlay `tey` (black) and `fy` (red), each with its default
        normalisation, on ``ax``.  Returns the axes."""
        plt = self._plt()
        x, t = self.tey(x)
        _, q = self.fy(x)
        ax = ax or plt.gca()
        ax.plot(x, t, "k", label="TEY")
        ax.plot(x, q, "r", label="FY")
        ax.legend()
        ax.set_xlabel("incident energy (eV)")
        ax.set_ylabel("normalised intensity")
        ax.set_title(f"{self.ion} L$_{{2,3}}$: TEY vs FY")
        return ax

    def plot_rixs(self, eloss=None, ein="L3", ax=None, sticks=True):
        """Plot `rixs` at ``ein`` on ``ax``.

        ``sticks=True`` overlays the unbroadened loss peaks (red), scaled
        to the curve's maximum, for a single excitation energy.  Returns
        the axes.
        """
        plt = self._plt()
        eloss, y, out = self.rixs(eloss, ein)
        ax = ax or plt.gca()
        ax.plot(eloss, y)
        if sticks and np.ndim(y) == 1 and out["sticks_I"].size:
            sc = np.abs(y).max()
            si = out["sticks_I"][:, 0]
            if si.max() > 0:
                ax.vlines(out["sticks_eloss"], 0, si / si.max() * sc,
                          colors="tab:red", alpha=0.6, lw=1)
        ax.set_xlabel("energy loss (eV)")
        ax.set_ylabel("RIXS intensity")
        e = out["ein"]
        ax.set_title(f"{self.ion} 2p3d RIXS at "
                     + (f"{e:.2f} eV" if np.isscalar(e) else "several energies"))
        return ax

    def plot_map(self, x=None, eloss=None, ax=None, **kw):
        """Draw the `map` plane with ``pcolormesh`` and a colour bar.

        Extra keywords (``cmap``, ``vmax``, ...) go to ``pcolormesh``.
        Returns the axes.
        """
        plt = self._plt()
        x, eloss, M = self.map(x, eloss)
        ax = ax or plt.gca()
   
        pc = ax.pcolormesh(x, eloss, M, shading="auto", **kw)
        plt.colorbar(pc, ax=ax)
        ax.set_xlabel("incident energy (eV)")
        ax.set_ylabel("energy loss (eV)")
        ax.set_title(f"{self.ion} 2p3d RIXS plane")
        return ax

    def plot_xes(self, x=None, eloss=None, ax=None, **kw):
        """Plot `xes` on ``ax``.  Extra keywords go to ``ax.plot``.
        Returns the axes."""
        plt = self._plt()
        eloss, y = self.xes(x, eloss)
        ax = ax or plt.gca()
        ax.plot(eloss, y, **kw)
        ax.set_xlabel("energy loss (eV)")
        ax.set_ylabel("XES intensity")
        ax.set_title(f"{self.ion} 2p3d emission")
        return ax
