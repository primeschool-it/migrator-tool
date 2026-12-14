"""Copy the attachments' files: source filestore folder -> target filestore folder, by rsync.

Odoo keeps attachment contents on disk, not in the database: `ir_attachment.store_fname`
("ab/abcdef...") is a path inside `<data_dir>/filestore/<database name>/`. The name is
the content's checksum, the same in every version, so migrated rows already point at
the right file name - the target's folder only has to *have* the files. Copying is
all there is to it.

What is copied: the files the TARGET database references and its folder lacks - not the
whole source folder (no garbage from deleted attachments). `rsync -a --ignore-existing`:
a file already in the target folder is never replaced (the template's copy wins a
conflict; with checksum names a conflict is the same content anyway).

Where the folders are (project settings):
  source: local folder, or over SSH (`user@host` or `user@host:port` + folder; key login)
  target: local folder
rsync runs as the tool's own user: both folders must be readable / writable by it (an
Odoo filestore inside a root-only Docker volume is not - give a folder the tool can reach).
"""

import asyncio
import os
import shlex
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

CHUNK = 5000  # files per rsync call - progress between calls
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]


class FilestoreError(Exception):
    """A setting or a location problem, said in words the operator can act on."""


@dataclass
class Place:
    """One folder: on this machine, or over SSH."""

    kind: str                 # local | ssh
    path: str
    host: str = ""            # user@host
    port: Optional[int] = None

    def label(self) -> str:
        if self.kind == "ssh":
            return f"{self.host}{':' + str(self.port) if self.port else ''}:{self.path}"
        return self.path


def parse_ssh_host(text: str) -> Tuple[str, Optional[int]]:
    text = (text or "").strip()
    if not text or text.startswith("-") or any(c.isspace() for c in text):
        raise FilestoreError("SSH host must look like user@host or user@host:port")
    port = None
    if ":" in text:
        text, p = text.rsplit(":", 1)
        if not p.isdigit():
            raise FilestoreError("SSH port must be a number (user@host:2222)")
        port = int(p)
    return text, port


def _clean_path(path: str) -> str:
    path = (path or "").strip()
    if not path.startswith("/"):
        raise FilestoreError(f"'{path}' is not an absolute folder path (start with /)")
    if "/../" in path + "/":
        raise FilestoreError(f"'{path}': '..' is not allowed")
    return path.rstrip("/") or "/"


def local_place(path: str, write: bool = False) -> Place:
    """A folder on this machine the tool's user can read (or, for the target, write)."""
    path = _clean_path(path)
    probe = path
    if write:  # the folder may not exist yet: its parent decides
        while not os.path.exists(probe) and probe != "/":
            probe = os.path.dirname(probe)
    if os.access(probe, (os.W_OK | os.X_OK) if write else (os.R_OK | os.X_OK)):
        return Place("local", path)
    raise FilestoreError(
        f"{path}: this tool (user {os.environ.get('USER', '?')}) cannot "
        f"{'write' if write else 'read'} it")


def places(project) -> Tuple[Place, Place]:
    kind = (getattr(project, "filestore_source_kind", None) or "local").strip()
    src_path = getattr(project, "filestore_source_path", None)
    dst_path = getattr(project, "filestore_target_path", None)
    if not src_path or not dst_path:
        raise FilestoreError("Set the source and target filestore folders (Edit project)")
    if kind == "ssh":
        host, port = parse_ssh_host(getattr(project, "filestore_source_host", None) or "")
        src = Place("ssh", _clean_path(src_path), host=host, port=port)
    else:
        src = local_place(src_path)
    return src, local_place(dst_path, write=True)


def configured(project) -> bool:
    return bool(getattr(project, "filestore_source_path", None)
                and getattr(project, "filestore_target_path", None))


# --- running commands -----------------------------------------------------------------

async def _run(args: List[str], stdin: Optional[bytes] = None, timeout: float = 3600,
               tracker=None) -> Tuple[int, str, str]:
    """Run a command; `tracker` (a ProgressTracker) can end it - Stop on the page."""
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    if tracker is not None and hasattr(tracker, "watch"):
        tracker.watch(proc)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise FilestoreError(f"timed out: {' '.join(args[:3])}...")
    finally:
        if tracker is not None and hasattr(tracker, "unwatch"):
            tracker.unwatch(proc)
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def _ssh(place: Place) -> List[str]:
    return ["ssh", *SSH_OPTS, *(["-p", str(place.port)] if place.port else []), place.host]


async def list_files(place: Place) -> set:
    """Relative paths of every file under the folder ('ab/abcdef...'); empty if missing."""
    if place.kind == "local":
        if not os.path.isdir(place.path):
            return set()
        out = set()
        for root, _dirs, files in os.walk(place.path):
            rel = os.path.relpath(root, place.path)
            for f in files:
                out.add(f if rel == "." else f"{rel}/{f}")
        return out
    script = 'cd "$1" 2>/dev/null || exit 0; find . -type f'
    args = _ssh(place) + [f"sh -c {shlex.quote(script)} sh {shlex.quote(place.path)}"]
    code, out, err = await _run(args, timeout=900)
    if code != 0:
        raise FilestoreError(f"cannot list {place.label()}: {(err or out).strip()[-300:]}")
    return {line[2:] for line in out.splitlines() if line.startswith("./")}


def rsync_command(src: Place, dst: Place) -> List[str]:
    """rsync reading the file list from stdin; never replaces a file (--ignore-existing)."""
    flags = ["rsync", "-a", "--ignore-existing", "--files-from=-", "--mkpath"]
    if src.kind == "ssh":
        ssh = " ".join(shlex.quote(a) for a in ["ssh", *SSH_OPTS,
                                                 *(["-p", str(src.port)] if src.port else [])])
        return flags + ["-e", ssh, f"{src.host}:{src.path}/", f"{dst.path}/"]
    return flags + [f"{src.path}/", f"{dst.path}/"]


@dataclass
class FilestoreReport:
    source: str = ""
    target: str = ""
    needed: int = 0            # distinct files the target database references
    already: int = 0           # already in the target folder (template's, earlier copy)
    to_copy: int = 0
    copied: int = 0
    not_in_source: int = 0
    not_in_source_sample: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    dry_run: bool = False
    stopped: bool = False      # Stop pressed: files copied so far stay; run again to go on

    def summary(self) -> str:
        verb = "would copy" if self.dry_run else "copied"
        n = self.to_copy if self.dry_run else self.copied
        s = (f"Filestore: {verb} {n:,} file(s); {self.already:,} already there; "
             f"{self.needed:,} referenced")
        if self.not_in_source:
            s += f"; {self.not_in_source:,} not in the source folder"
        if self.stopped:
            s += f" - STOPPED by the operator ({self.to_copy - self.copied:,} not copied yet; "\
                 "Copy files again continues)"
        elif self.errors:
            s += f" - FAILED: {self.errors[0][:200]}"
        return s

    def to_dict(self) -> Dict[str, Any]:
        return {**self.__dict__, "summary": self.summary()}


async def referenced_files(target_db) -> set:
    rows = await target_db.fetch(
        "SELECT DISTINCT store_fname FROM ir_attachment WHERE store_fname IS NOT NULL "
        "AND store_fname <> ''")
    return {r["store_fname"] for r in rows}


async def sync_filestore(project, target_db, dry_run: bool = False, progress=None) -> FilestoreReport:
    """Copy the files the target references and lacks; never replaces a file."""
    def say(msg):
        if progress:
            progress.set_status("running", msg)

    src, dst = places(project)
    rep = FilestoreReport(source=src.label(), target=dst.label(), dry_run=dry_run)
    say("Reading which files the target database uses...")
    needed = await referenced_files(target_db)
    rep.needed = len(needed)
    say(f"Listing the target folder ({dst.label()})...")
    have = await list_files(dst)
    missing = sorted(needed - have)
    rep.already = rep.needed - len(missing)
    say(f"Listing the source folder ({src.label()})...")
    available = await list_files(src)
    todo = [f for f in missing if f in available]
    absent = [f for f in missing if f not in available]
    rep.to_copy, rep.not_in_source, rep.not_in_source_sample = len(todo), len(absent), absent[:20]
    if dry_run or not todo:
        return rep
    cmd = rsync_command(src, dst)
    stop = lambda: bool(getattr(progress, "cancel_requested", False))  # noqa: E731
    for start in range(0, len(todo), CHUNK):
        if stop():
            rep.stopped = True
            break
        chunk = todo[start:start + CHUNK]
        say(f"Copying files: {start:,} / {len(todo):,}")
        if progress:
            progress.percent = 5 + int(90 * start / len(todo))
        code, out, err = await _run(cmd, stdin=("\n".join(chunk) + "\n").encode(),
                                    tracker=progress)
        if stop():
            rep.stopped = True  # this batch was cut short: rsync kept what it finished
            break
        if code != 0:
            rep.errors.append(f"rsync exit {code}: {(err or out).strip()[-400:]}")
            break
        rep.copied += len(chunk)
    return rep
