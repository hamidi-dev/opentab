import os
import tempfile

from opentab.persistence import config


def test_read_config_skips_comments_and_keeps_the_first_value():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "config")
        assert config.read_config(path) == {}
        with open(path, "w") as fh:
            fh.write("# note = no\n\nStart = 'projects'\nstart = time\nodd line\n")
        assert config.read_config(path) == {"start": "projects"}
    assert config.start_view({"start": "Machines"}) == ("machines", "")
    assert config.start_view({}) == (None, "")
    assert config.start_view({"start": "x"})[0] is None


def test_set_value_edits_one_line_and_keeps_the_rest():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "sub", "config")
        config.set_value("start", "time", path)  # a new file gets a header
        with open(path) as fh:
            assert fh.read() == config.HEADER + "start = time\n"
        with open(path, "w") as fh:
            fh.write("# mine\nstart = time\nother = 1")
        config.set_value("start", "home", path)
        config.set_value("new", "2", path)
        with open(path) as fh:
            assert fh.read() == "# mine\nstart = home\nother = 1\nnew = 2\n"
        with open(path, "wb") as fh:
            fh.write(b"\xff\xfe binary")
        try:
            config.set_value("start", "home", path)
        except OSError:
            pass
        else:
            raise AssertionError("a file that isn't text must be left alone")
        with open(path, "rb") as fh:
            assert fh.read() == b"\xff\xfe binary"
