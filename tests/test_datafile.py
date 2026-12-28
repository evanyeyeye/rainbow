import os
import numpy as np
import pytest
from rainbow import DataFile


def test_validation():
    """
    Tests for constructor input validation.

    """
    empty_1dim = np.empty(0)
    empty_2dim = np.empty((0, 0))
    with pytest.raises(Exception):
        DataFile(1, None, empty_1dim, empty_1dim, empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'OK', empty_1dim, empty_1dim, empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', [], empty_1dim, empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_2dim, empty_1dim, empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_1dim, [], empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_1dim, empty_2dim, empty_2dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_1dim, empty_1dim, [[]], {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_1dim, empty_1dim, empty_1dim, {})
    with pytest.raises(Exception):
        DataFile("lorem", 'UV', empty_1dim, empty_1dim, empty_2dim, set())


def test_allowed_detectors():
    """
    Every named detector, including RID, is accepted by the constructor.

    """
    empty_1dim = np.empty(0)
    empty_2dim = np.empty((0, 0))
    for detector in ('UV', 'MS', 'FID', 'CAD', 'ELSD', 'RID', None):
        datafile = DataFile(
            "a.ch", detector, empty_1dim, empty_1dim, empty_2dim, {})
        assert datafile.detector == detector


def test_attributes():
    """
    Tests correctness of class attributes.

    """
    datafile = DataFile(
        os.path.join("kick", "ball.ch"), 'ELSD', np.ones(5), np.zeros(1),
        np.arange(5).reshape((5, 1)), {'pick': 'me'})
    assert datafile.name == "ball.ch"
    assert datafile.detector == 'ELSD'
    np.testing.assert_array_equal(datafile.xlabels, np.ones(5))
    np.testing.assert_array_equal(datafile.ylabels, np.zeros(1))
    np.testing.assert_array_equal(
        datafile.data, np.arange(5).reshape((5, 1)))
    assert datafile.metadata == {'pick': 'me'}


def test_extract_traces():
    """
    Tests the `DataFile.extract_traces` method.

    """
    datafile = DataFile(
        "sky.DAT", None, np.arange(4), np.array([301.0, 499.9]),
        np.arange(8).reshape(4, 2), {})
    with pytest.raises(Exception):
        datafile.extract_traces("301")
    with pytest.raises(Exception):
        datafile.extract_traces(["499.9"])
    with pytest.raises(Exception):
        datafile.extract_traces(499.0)
    with pytest.raises(Exception):
        datafile.extract_traces([500])
    np.testing.assert_array_equal(
        datafile.extract_traces(), np.arange(8).reshape(4, 2).T)
    np.testing.assert_array_equal(
        datafile.extract_traces(301.0),
        np.array(np.arange(0, 8, 2), ndmin=2))
    np.testing.assert_array_equal(
        datafile.extract_traces(499.9),
        np.array(np.arange(1, 8, 2), ndmin=2))
    np.testing.assert_array_equal(
        datafile.extract_traces([301, 499.9]),
        np.array(np.arange(8).reshape(4, 2).T))


def test_extract_traces_in_transition_order():
    """MRM products need not be acquired in ascending m/z order."""
    data = np.arange(12).reshape(4, 3)
    datafile = DataFile(
        "_FUNC001.DAT", "MS", np.arange(4), np.array([84.9, 40.0, 52.9]),
        data, {})
    np.testing.assert_array_equal(
        datafile.extract_traces(40.0), data[:, [1]].T)
    np.testing.assert_array_equal(
        datafile.extract_traces([52.9, 84.9, 40.0]), data[:, [2, 0, 1]].T)


def test_to_csvstr():
    """
    Tests the `DataFile.to_csvstr` method.

    """
    datafile = DataFile(
        "nolabel.ms", None, np.arange(2), np.array(['']),
        np.arange(2, 4).reshape(2, 1), {})
    with pytest.raises(Exception):
        datafile.to_csvstr(' ')
    with pytest.raises(Exception):
        datafile.to_csvstr(0)
    csvstr = "RT (min),\n0,2\n1,3\n"
    assert datafile.to_csvstr() == csvstr
    assert datafile.to_csvstr('') == csvstr
    assert datafile.to_csvstr(['']) == csvstr

    datafile = DataFile(
        "dino.UV", None, np.arange(3), np.array([220, 280]),
        np.arange(6).astype(np.float32).reshape(3, 2), {})
    with pytest.raises(Exception):
        datafile.to_csvstr('')
    with pytest.raises(Exception):
        datafile.to_csvstr(0)
    assert datafile.to_csvstr() == \
        "RT (min),220,280\n0,0.0,1.0\n1,2.0,3.0\n2,4.0,5.0\n"
    assert datafile.to_csvstr([220.0]) == \
        "RT (min),220.0\n0,0.0\n1,2.0\n2,4.0\n"
    assert datafile.to_csvstr([280]) == \
        "RT (min),280\n0,1.0\n1,3.0\n2,5.0\n"
    assert datafile.to_csvstr([220., 280.]) == \
        "RT (min),220.0,280.0\n0,0.0,1.0\n1,2.0,3.0\n2,4.0,5.0\n"


def test_export_csv_preserves_file_on_unknown_label(tmp_path):
    datafile = DataFile(
        "run.uv", "UV", np.arange(3), np.array([220, 280]),
        np.arange(6).reshape(3, 2), {})
    path = tmp_path / "traces.csv"
    path.write_text("previous export\n")
    with pytest.raises(Exception, match="Label 300 not in run.uv"):
        datafile.export_csv(path, [220, 300])
    assert path.read_text() == "previous export\n"


def test_export_csv_selected_traces(tmp_path):
    datafile = DataFile(
        "run.uv", "UV", np.array([0.25, 0.5]), np.array([280, 220, 250]),
        np.array([[-1.25, 0, 3.5], [1.25, 4, 2.5]], dtype=np.float32), {})
    path = tmp_path / "traces.tsv"
    datafile.export_csv(path, [250, 280], delim="\t")
    assert path.read_text() == "RT (min)\t250\t280\n0.25\t3.5\t-1.25\n0.5\t2.5\t1.25\n"


def test_export_csv_preserves_every_row_in_a_long_trace(tmp_path):
    times = np.arange(5001)
    datafile = DataFile(
        "run.uv", "UV", times, np.array([220]),
        (times * 2).reshape(-1, 1), {})
    path = tmp_path / "traces.csv"
    datafile.export_csv(path)
    expected = "RT (min),220\n" + ''.join(f"{i},{2 * i}\n" for i in range(5001))
    assert path.read_text() == expected
    assert datafile.to_csvstr() == expected
