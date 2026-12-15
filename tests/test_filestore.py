"""Filestore copy: the files the target uses and lacks, by rsync; never replaces a file."""

import asyncio
import os
from types import SimpleNamespace

import pytest

from src.services import filestore as fs


class TargetDb:
    def __init__(self, names):
        self.names = names

    async def fetch(self, sql, *a):
        return [{"store_fname": n} for n in self.names]


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _project(src, dst, **kw):
    return SimpleNamespace(filestore_source_kind="local", filestore_source_host=None,
                           filestore_source_path=str(src), filestore_target_path=str(dst), **kw)


def test_copies_what_the_target_uses_keeps_the_template_file(tmp_path):
    src, dst = tmp_path / "v12", tmp_path / "v16" / "target_db"
    _write(src, "aa/aa11", "invoice pdf")
    _write(src, "bb/bb22", "source version")
    _write(src, "cc/cc33", "deleted attachment - nothing uses it")
    _write(dst, "bb/bb22", "template version")          # conflict: the template's wins
    db = TargetDb(["aa/aa11", "bb/bb22", "dd/dd44"])     # dd44: in no folder

    rep = asyncio.run(fs.sync_filestore(_project(src, dst), db))
    assert (rep.needed, rep.already, rep.copied, rep.not_in_source) == (3, 1, 1, 1)
    assert (dst / "aa/aa11").read_text() == "invoice pdf"
    assert (dst / "bb/bb22").read_text() == "template version"
    assert not (dst / "cc/cc33").exists()               # garbage is not copied
    assert rep.not_in_source_sample == ["dd/dd44"] and not rep.errors

    again = asyncio.run(fs.sync_filestore(_project(src, dst), db))
    assert again.copied == 0 and again.already == 2      # safe to run again


def test_check_only_copies_nothing(tmp_path):
    src, dst = tmp_path / "s", tmp_path / "t"
    _write(src, "aa/aa11", "x")
    rep = asyncio.run(fs.sync_filestore(_project(src, dst), TargetDb(["aa/aa11"]), dry_run=True))
    assert rep.to_copy == 1 and rep.copied == 0 and not (dst / "aa/aa11").exists()
    assert "would copy 1" in rep.summary()


def test_ssh_source_command():
    src = fs.Place("ssh", "/srv/odoo/filestore/db", host="odoo@server.example.com", port=2222)
    cmd = fs.rsync_command(src, fs.Place("local", "/data/filestore/target"))
    assert "--ignore-existing" in cmd and "--files-from=-" in cmd
    assert cmd[-2:] == ["odoo@server.example.com:/srv/odoo/filestore/db/", "/data/filestore/target/"]
    assert "-p 2222" in cmd[cmd.index("-e") + 1]


@pytest.mark.parametrize("bad", ["", "-oProxyCommand=x", "user@host:abc", "user @host"])
def test_bad_ssh_logins_are_refused(bad):
    with pytest.raises(fs.FilestoreError):
        fs.parse_ssh_host(bad)


def test_unset_or_relative_folders_are_refused(tmp_path):
    with pytest.raises(fs.FilestoreError):
        fs.places(_project("", tmp_path))
    with pytest.raises(fs.FilestoreError):
        fs.places(_project("relative/path", tmp_path))


def test_stop_ends_the_copy_and_keeps_what_was_copied(tmp_path, monkeypatch):
    from src.core.progress import ProgressTracker

    src, dst = tmp_path / "s", tmp_path / "t"
    names = [f"{i:02d}/{i:02d}file" for i in range(6)]
    for n in names:
        _write(src, n, n)
    monkeypatch.setattr(fs, "CHUNK", 2)
    tracker = ProgressTracker(operation_id="filestore-1-x", cancellable=True, status="running")
    real_run = fs._run

    async def run_then_stop(*a, **kw):
        out = await real_run(*a, **kw)
        tracker.request_cancel()  # Stop pressed during the first batch
        return out

    monkeypatch.setattr(fs, "_run", run_then_stop)
    rep = asyncio.run(fs.sync_filestore(_project(src, dst), TargetDb(names), progress=tracker))
    assert rep.stopped and "STOPPED" in rep.summary()
    copied = [n for n in names if (dst / n).exists()]
    assert len(copied) == 2                      # the first batch, nothing after Stop


def test_a_finished_operation_cannot_be_stopped():
    from src.core.progress import ProgressTracker
    t = ProgressTracker(operation_id="x", cancellable=True, status="complete")
    assert t.request_cancel() is False
    assert ProgressTracker(operation_id="y", status="running").request_cancel() is False  # not cancellable


def test_full_run_does_not_copy_files():
    """Files are copied by the button only (user's choice): Full run never calls the copy."""
    import inspect
    from src.api.routes import workflow
    src = inspect.getsource(workflow)
    assert src.count("sync_filestore(") == 1  # the Files step's own endpoint
    assert "configured(proj)" not in src
