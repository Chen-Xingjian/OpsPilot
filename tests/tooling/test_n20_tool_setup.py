"""A rejected download or archive must never become an executable tool."""

import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

import pytest
from scripts import setup_container_tools as setup


def test_existing_changed_binary_is_preserved_and_never_executed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup, "DESTINATION", tmp_path)
    target = tmp_path / "kind"
    target.write_bytes(b"modified binary")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("unverified execution"),
    )
    with pytest.raises(ValueError, match="checksum"):
        setup.install(setup.TOOLS[0], check_only=False)
    assert target.read_bytes() == b"modified binary"


def test_check_only_missing_tool_cannot_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup, "DESTINATION", tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("network attempted"),
    )
    with pytest.raises(ValueError, match="Missing"):
        setup.install(setup.TOOLS[0], check_only=True)


@pytest.mark.parametrize(
    "name,symlink", [("../escape", False), ("/absolute", False), ("binary", True)]
)
def test_unsafe_archive_is_rejected_before_extracting_anything(
    tmp_path: Path, name: str, symlink: bool
) -> None:
    archive = tmp_path / "unsafe.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        item = tarfile.TarInfo(name)
        if symlink:
            item.type = tarfile.SYMTYPE
            item.linkname = "/tmp/unrelated-target"
            tar.addfile(item)
        else:
            item.size = 4
            tar.addfile(item, io.BytesIO(b"tool"))
    with pytest.raises(ValueError, match="Unsafe"):
        setup.unpack(archive, "binary")
    assert list(tmp_path.iterdir()) == [archive]


def test_regular_pinned_member_is_read_without_extracting_unrelated_files(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "safe.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, data in (
            ("darwin-arm64/tool", b"verified bytes"),
            ("README", b"not executable"),
        ):
            item = tarfile.TarInfo(name)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    assert setup.unpack(archive, "darwin-arm64/tool") == b"verified bytes"
    assert list(tmp_path.iterdir()) == [archive]
    assert (
        setup.verified_bytes(
            archive, "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
        )
        == archive.read_bytes()
    )


@pytest.mark.parametrize(
    "system,machine", [("Linux", "aarch64"), ("Windows", "AMD64"), ("Darwin", "x86_64")]
)
def test_unverified_platform_is_rejected(system: str, machine: str) -> None:
    with pytest.raises(ValueError, match="No checksum-verified"):
        setup.tools_for_platform(system, machine)


def test_linux_cli_selects_linux_bytes_without_using_mac_cache(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import platform
    import sys

    selected: list[setup.Tool] = []

    def capture(tool: setup.Tool, *, check_only: bool) -> dict[str, object]:
        assert check_only is True
        selected.append(tool)
        return {"name": tool.name}

    monkeypatch.setattr(sys, "argv", ["setup_container_tools", "--check-only"])
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(setup, "install", capture)
    setup.main()
    assert {tool.name for tool in selected} == {"kind", "helm", "trivy"}
    assert all("linux" in tool.url.lower() for tool in selected)
    assert all(tool not in setup.TOOLS for tool in selected)
    assert "trivy" in capsys.readouterr().out
