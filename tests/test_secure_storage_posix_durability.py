import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from project_store import ProjectStore
from secure_storage_test_helpers import _commit


def test_mocked_posix_replace_and_rename_fsync_order(monkeypatch):
    import secure_storage_posix_ops

    operations = secure_storage_posix_ops.PosixOperations.__new__(
        secure_storage_posix_ops.PosixOperations
    )
    operations.owner = SimpleNamespace(before_sensitive=lambda _operation: None)
    events: list[object] = []
    monkeypatch.setattr(secure_storage_posix_ops.os, "O_NOFOLLOW", 0, raising=False)
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "open",
        lambda *_args, **_kwargs: 10,
    )
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "write",
        lambda _fd, data: len(data),
    )
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "fsync",
        lambda fd: events.append(("file-fsync", fd)),
    )
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "close",
        lambda fd: events.append(("close", fd)),
    )
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "replace",
        lambda *_args, **_kwargs: events.append("replace"),
    )
    operations.fsync_directory = lambda directory: events.append(
        ("directory-fsync", directory)
    )
    directory = SimpleNamespace(native=7)
    operations.write_bytes_atomic(directory, "state.json", b"state")
    assert events.index(("file-fsync", 10)) < events.index("replace")
    assert events.index("replace") < len(events) - 1
    assert events[-1] == ("directory-fsync", directory)

    source_parent = SimpleNamespace(native=1)
    destination_parent = SimpleNamespace(native=2)
    source = SimpleNamespace(parent=source_parent, path=Path("staging"))
    operations.fsync_directory = lambda parent: events.append(("rename-fsync", parent))
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "rename",
        lambda *_args, **_kwargs: events.append("rename"),
    )
    operations.rename_directory(source, destination_parent, "00000001")
    assert events[-3:] == [
        "rename",
        ("rename-fsync", source_parent),
        ("rename-fsync", destination_parent),
    ]


def test_mocked_posix_remove_tree_removes_target_and_fsyncs_parent(monkeypatch):
    import secure_storage_posix_ops

    operations = secure_storage_posix_ops.PosixOperations.__new__(
        secure_storage_posix_ops.PosixOperations
    )
    operations.owner = SimpleNamespace(before_sensitive=lambda _operation: None)
    events = []

    class Child:
        def __enter__(self):
            return self

        def __exit__(self, _type, _value, _traceback):
            events.append("close")

    child = Child()
    operations.open_directory = lambda _parent, _name, **_kwargs: child
    operations._remove_directory = lambda _directory: events.append("contents")
    parent = SimpleNamespace(native=17)
    monkeypatch.setattr(
        secure_storage_posix_ops.os,
        "rmdir",
        lambda name, *, dir_fd: events.append(("rmdir", name, dir_fd)),
    )
    operations.fsync_directory = lambda directory: events.append(("fsync", directory))

    operations.remove_tree(parent, "target")

    assert events == [
        "contents",
        ("rmdir", "target", 17),
        "close",
        ("fsync", parent),
    ]


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory fsync")
def test_posix_directory_fsync_is_used_for_atomic_publication(tmp_path, monkeypatch):
    import secure_storage_posix_ops

    original = secure_storage_posix_ops.os.fsync
    calls: list[tuple[int, bool]] = []

    def record_fsync(fd: int) -> None:
        mode = os.fstat(fd).st_mode
        calls.append((fd, os.path.isdir(f"/proc/self/fd/{fd}")))
        original(fd)

    monkeypatch.setattr(secure_storage_posix_ops.os, "fsync", record_fsync)
    store = ProjectStore(tmp_path / "projects")
    record = store.create("keychain", "a meadow")
    _commit(store, record.id, b"artwork")

    assert calls
    assert any(is_directory for _fd, is_directory in calls)
