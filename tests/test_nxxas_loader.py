"""Tests for XAS scans written to NeXus files."""

import h5py
import numpy as np
import pytest
from numpy.testing import assert_allclose, assert_array_equal

from mmg_toolbox.xas import create_xas_scan, load_xas_scans
from mmg_toolbox.xas.nxxas_loader import get_absorption_edge, load_from_nxs


def test_write_and_reload_absorption_edge(tmp_path):
    energy = np.linspace(705., 730., 51)
    monitor = np.full_like(energy, 2.)
    signal = np.linspace(1., 3., energy.size)
    scan = create_xas_scan(
        "1234", energy, monitor, {"tey": signal}, scan_no=1234, element_edge="FeL3"
    )
    filename = str(tmp_path / "scan.nxs")
    scan.write_nexus(filename)

    reloaded = load_from_nxs(filename)

    assert (reloaded.metadata.element, reloaded.metadata.edge) == ("Fe", "L3")
    assert_array_equal(reloaded.metadata.energy, energy)
    assert_array_equal(reloaded.spectra["tey"].signal, signal / monitor)


def test_read_legacy_edge_and_scalar_fallback(tmp_path):
    with h5py.File(tmp_path / "legacy.nxs", "w") as hdf:
        entry = hdf.create_group("entry")
        entry.attrs["NX_class"] = "NXentry"
        entry["definition"] = "NXxas"
        entry["element"] = "Fe"
        entry["edge"] = "L2"
        edge = entry.create_group("absorption")
        edge.attrs["NX_class"] = "NXedge"
        edge["name"] = "L3"

        assert get_absorption_edge(entry) == ("Fe", "L3")

        del entry["absorption"]
        assert get_absorption_edge(entry) == ("Fe", "L2")


def test_load_and_correct_dls_luminescence(tmp_path):
    energy = np.array([704., 709., 714., 719.])
    monitor = np.array([2., 5., 3., 7.])
    expected = np.array([0., 0.7, -0.2, 1.3])
    detector = monitor * np.exp(-expected)
    tey = np.array([0.8, 1.2, 2.5, 1.4])
    filename = str(tmp_path / "i06-1-123456.nxs")
    with h5py.File(filename, "w") as hdf:
        hdf.attrs["default"] = "entry"
        entry = hdf.create_group("entry")
        entry.attrs.update(NX_class="NXentry", default="data")
        entry["entry_identifier"] = 123456
        entry["polarisation"] = "pc"
        instrument = entry.create_group("instrument")
        instrument.attrs["NX_class"] = "NXinstrument"
        instrument["name"] = "i06-1"
        group = entry.create_group("data")
        group.attrs.update(NX_class="NXdata", axes=["energy"], signal="tey")
        group["energy"] = energy
        group["i0"] = monitor
        group["tey"] = tey
        group["fdu"] = monitor * 2
        group["d90"] = detector

    options = {"dls_loader": True, "element_edge": "FeL3"}
    legacy, = load_xas_scans(filename, mode="all", **options)
    assert list(legacy.spectra) == ["tey", "tfy"]
    assert_allclose(legacy.spectra["tfy"].signal, 2)
    single, = load_xas_scans(filename, mode="d90", **options)
    assert_allclose(single.spectra["d90"].signal, detector / monitor)

    raw, = load_xas_scans(filename, mode=["tey", "d90"], **options)
    corrected = raw.correct_luminescence("d90")
    e, mu = corrected.get_arrays()
    assert_array_equal(e, energy)
    assert_allclose(mu, expected, atol=1e-14)
    assert raw.metadata.default_mode == "tey"
    assert corrected.metadata.default_mode == "d90"
    assert corrected.metadata is not raw.metadata
    assert corrected.metadata.pol == raw.metadata.pol
    assert_array_equal(corrected.metadata.monitor, monitor)
    assert_allclose(raw.spectra["tey"].signal, tey / monitor)
    assert_allclose(raw.spectra["d90"].signal, detector / monitor)
    assert corrected.process_label == "xeol"
    assert "d90" in corrected.analysis_steps_str()
    assert "d90" in corrected.parents[0].spectra

    with h5py.File(filename, "a") as hdf:
        del hdf["entry/data/d90"]
    with pytest.raises(KeyError, match="Detector 'd90' not found"):
        load_xas_scans(filename, mode="d90", **options)


@pytest.mark.parametrize("invalid", [0.0, -1.0, np.nan, np.inf])
def test_luminescence_rejects_invalid_ratios(invalid):
    scan = create_xas_scan(
        "scan", np.array([705., 710.]), np.ones(2),
        {"d90": np.array([1., invalid])}, default_mode="d90", element_edge="FeL3",
    )
    with pytest.raises(ValueError, match="finite, positive"):
        scan.correct_luminescence("d90")
