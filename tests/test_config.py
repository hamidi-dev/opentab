import builtins
import os
import tempfile
import threading
import time
from unittest.mock import patch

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


def test_set_value_holds_the_lock_so_a_concurrent_save_keeps_both_keys():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "config")
        config.set_value("start", "home", path)
        real_open, read = builtins.open, threading.Event()

        def slow_open(file, *a, **k):  # the first writer stalls right after its read
            fh = real_open(file, *a, **k)
            if file == path and not read.is_set():
                read.set()
                time.sleep(0.3)
            return fh

        with patch.object(builtins, "open", slow_open):
            first = threading.Thread(target=config.set_value, args=("start", "time", path))
            first.start()
            read.wait(2)
            config.set_value("future", "kept", path)
            first.join(2)
        settings = config.read_config(path)
        assert settings["start"] == "time" and settings["future"] == "kept", settings


def test_a_bom_from_an_editor_does_not_hide_the_first_key():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "config")
        with open(path, "w", encoding="utf-8-sig") as fh:
            fh.write("start = projects\n")
        assert config.read_config(path) == {"start": "projects"}
        config.set_value("start", "home", path)
        assert config.read_config(path) == {"start": "home"}  # replaced, not appended
        with open(path, encoding="utf-8-sig") as fh:
            assert fh.read().count("start =") == 1
