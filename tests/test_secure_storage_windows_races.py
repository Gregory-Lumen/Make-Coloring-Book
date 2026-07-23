import os
from pathlib import Path

import pytest

from secure_storage import SecureStorage, SecureStorageError


def _directory_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory reparse creation unavailable: {exc}")


def _file_link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"file reparse creation unavailable: {exc}")


def _assert_replace_window(events: list[str], name: str) -> None:
    replace = f"replace-file:{name}"
    assert events.count(replace) == 1
    assert events[-1] == replace
    assert events.index(f"write-file:{name}") < events.index(replace)
    assert events.index(f"open-file:{name}") < events.index(replace)


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement race")
def test_windows_replace_hook_attempts_parent_reparse_swap_in_replace_window(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"unchanged")
    probe = tmp_path / "directory-link-probe"
    _directory_link(probe, outside)
    probe.unlink()

    storage = SecureStorage(tmp_path / "root", "component")
    child_path = storage.component_dir.path / "child"
    moved = child_path.with_name("child-moved")
    attempts: list[object] = []
    events: list[str] = []
    error: SecureStorageError | None = None
    try:
        with storage.ensure_directory(storage.component_dir, "child") as child:
            storage.write_bytes_atomic(child, "metadata.json", b"old metadata")

            def attack(operation: str) -> None:
                events.append(operation)
                if operation != "replace-file:metadata.json":
                    return
                try:
                    child_path.rename(moved)
                    child_path.symlink_to(outside, target_is_directory=True)
                except OSError as exc:
                    attempts.append(("blocked", getattr(exc, "winerror", None)))
                    if moved.exists() and not child_path.exists():
                        moved.rename(child_path)
                else:
                    attempts.append("link-created")

            storage.set_operation_hook(attack)
            try:
                storage.write_bytes_atomic(child, "metadata.json", b"new metadata")
            except SecureStorageError as exc:
                error = exc
            storage.set_operation_hook(None)
            _assert_replace_window(events, "metadata.json")
            if error is None:
                assert storage.read_bytes(child, "metadata.json") == b"new metadata"
    finally:
        storage.set_operation_hook(None)
        storage.close()
        if child_path.is_symlink():
            child_path.unlink()
        if moved.exists() and not child_path.exists():
            moved.rename(child_path)

    assert attempts == [("blocked", 32)]
    assert (outside / "sentinel").read_bytes() == b"unchanged"


@pytest.mark.skipif(os.name != "nt", reason="Windows replacement race")
def test_windows_replace_hook_replaces_final_target_link_without_touching_sentinel(
    tmp_path,
):
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside sentinel")
    probe_target = tmp_path / "file-link-probe-target"
    probe_link = tmp_path / "file-link-probe"
    _file_link(probe_link, probe_target)
    probe_link.unlink()

    storage = SecureStorage(tmp_path / "root", "component")
    target_name = "metadata.json"
    target_path = storage.component_dir.path / "child" / target_name
    events: list[str] = []
    attempts: list[object] = []
    error: SecureStorageError | None = None
    try:
        with storage.ensure_directory(storage.component_dir, "child") as child:
            storage.write_bytes_atomic(child, target_name, b"old metadata")

            def substitute(operation: str) -> None:
                events.append(operation)
                if operation != f"replace-file:{target_name}":
                    return
                try:
                    target_path.unlink()
                    target_path.symlink_to(outside)
                except OSError as exc:
                    attempts.append(("blocked", getattr(exc, "winerror", None)))
                else:
                    attempts.append("link-created")

            storage.set_operation_hook(substitute)
            try:
                storage.write_bytes_atomic(child, target_name, b"new metadata")
            except SecureStorageError as exc:
                error = exc
            storage.set_operation_hook(None)
            _assert_replace_window(events, target_name)
            if error is None:
                assert storage.read_bytes(child, target_name) == b"new metadata"
                assert not target_path.is_symlink()
    finally:
        storage.set_operation_hook(None)
        storage.close()
        if target_path.is_symlink():
            target_path.unlink()

    assert attempts == ["link-created"]
    assert outside.read_bytes() == b"outside sentinel"
