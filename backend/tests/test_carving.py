"""Tests for the binwalk + foremost carving and safe extraction analyzer."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import shutil
import stat
import struct
import sys
import tarfile
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from app.analyzers import AnalyzerContext, get_default_registry, run_analyzer
from app.analyzers.carving import (
    DEFAULT_MAX_EXTRACTED_FILES,
    DEFAULT_MAX_RECURSION_DEPTH,
    CarvingAnalyzer,
    ExtractionBudget,
    ExtractionLimits,
    _safe_extract_archive,
    parse_binwalk_output,
    parse_foremost_audit,
)
from app.utils.runner import RunResult, run_tool

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = REPO_ROOT / "samples"


def _minimal_png_bytes() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x11\x22\x33\x44\x55\x66\x00\x11\x22\x33\x44\x55\x66")

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def _build_zip_bytes(entries: list[tuple[str, bytes, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, ext_attr in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if ext_attr is not None:
                info.external_attr = ext_attr
            zf.writestr(info, data)
    return buf.getvalue()


def _make_ctx(
    tmp_path: Path,
    *,
    filename: str = "sample.png",
    mime: str = "image/png",
    content: bytes | None = None,
    deep: bool = False,
) -> AnalyzerContext:
    img = tmp_path / filename
    if content is not None:
        img.write_bytes(content)
    res_dir = tmp_path / "results"
    res_dir.mkdir(exist_ok=True)
    return AnalyzerContext(
        file_path=img,
        result_dir=res_dir,
        mime=mime,
        deep=deep,
        submission_id="sub-carving-1",
    )


def test_carving_registered_and_mime_support() -> None:
    get_default_registry.cache_clear()
    registry = get_default_registry()
    assert "carving" in registry
    analyzer = registry.get("carving")
    assert isinstance(analyzer, CarvingAnalyzer)

    assert analyzer.supports_mime("image/png") is True
    assert analyzer.supports_mime("image/jpeg") is True
    assert analyzer.supports_mime("image/bmp") is True
    assert analyzer.supports_mime("image/gif") is True
    assert analyzer.supports_mime("image/webp") is True
    assert analyzer.supports_mime("image/tiff") is True
    assert analyzer.supports_mime("application/pdf") is False


def test_parse_binwalk_and_foremost_audit() -> None:
    binwalk_out = (
        "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
        "--------------------------------------------------------------------------------\n"
        "0             0x0             PNG image, 512 x 320, 8-bit/color RGBA, non-interlaced\n"
        "91            0x5B            Zlib compressed data, best compression\n"
        "456719        0x6F80F         Zip archive data, at least v2.0 to extract, name: flag.txt\n"
    )
    sigs = parse_binwalk_output(binwalk_out)
    assert len(sigs) == 3
    assert sigs[0].offset == 0
    assert sigs[2].offset == 456719
    assert sigs[2].offset_hex == "0x6f80f"
    assert "Zip archive data" in sigs[2].description

    audit_out = (
        "Foremost version 1.5.7\n"
        "Num\t Name (bs=512)\t Size\t File Offset\t Comment\n\n"
        "0:\t00000000.png \t 2 KB \t 0 \t (512 x 320)\n"
        "1:\t00000001.zip \t 150 B \t 2138 \t \n"
    )
    entries = parse_foremost_audit(audit_out)
    assert len(entries) == 2
    assert entries[0].name == "00000000.png"
    assert entries[0].offset == 0
    assert entries[1].name == "00000001.zip"
    assert entries[1].offset == 2138


def test_clean_image_ignores_self_match_and_returns_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _minimal_png_bytes()
    ctx = _make_ctx(tmp_path, content=png_bytes)

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout=(
                    "DECIMAL       HEXADECIMAL     DESCRIPTION\n"
                    "--------------------------------------------------------------------------------\n"
                    "0             0x0             PNG image, 2 x 2, 8-bit/color RGB\n"
                    "41            0x29            Zlib compressed data, default compression\n"
                ),
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "foremost":
            out_dir = Path(argv[argv.index("-o") + 1])
            (out_dir / "png").mkdir(parents=True, exist_ok=True)
            (out_dir / "png" / "00000000.png").write_bytes(png_bytes)
            (out_dir / "audit.txt").write_text(
                "0:\t00000000.png\t100 B\t0\t(2 x 2)\n",
                encoding="utf-8",
            )
            return RunResult(0, "", "", False, False)
        raise AssertionError(f"Unexpected call: {argv}")

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "nothing"
    assert result.files == []
    assert result.meta["ignored_self_matches"] == 1
    assert result.meta["extracted_files"] == []
    assert "PNG image" in result.output
    assert not (ctx.result_dir / "carving").exists()


@pytest.mark.parametrize(
    ("image_rel", "meta_rel"),
    [
        ("appended-zip/s4meer-dev.png", "appended-zip/s4meer-dev.json"),
        ("zip/sauravkrsingh19.png", "zip/sauravkrsingh19.json"),
        ("zip/Taskmaster-afk.jpg", "zip/Taskmaster-afk.json"),
        ("zip/tejasv01.png", "zip/tejasv01.json"),
    ],
)
def test_finds_hidden_archives_in_repo_zip_samples(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    image_rel: str,
    meta_rel: str,
) -> None:
    sample_path = SAMPLES_DIR / image_rel
    sample_meta = json.loads((SAMPLES_DIR / meta_rel).read_text(encoding="utf-8"))
    expected_flag = sample_meta["flag"]
    raw_bytes = sample_path.read_bytes()
    pk_offset = raw_bytes.index(b"PK\x03\x04")
    zip_bytes = raw_bytes[pk_offset:]
    zip_sha = hashlib.sha256(zip_bytes).hexdigest()

    is_jpeg = sample_path.suffix.lower() in {".jpg", ".jpeg"}
    mime = "image/jpeg" if is_jpeg else "image/png"
    cover_ext = "jpg" if is_jpeg else "png"
    cover_desc = "JPEG image data, JFIF standard" if is_jpeg else "PNG image, 512 x 320"

    res_dir = tmp_path / "results"
    res_dir.mkdir()
    ctx = AnalyzerContext(
        file_path=sample_path,
        result_dir=res_dir,
        mime=mime,
        submission_id=f"sample-{sample_path.stem}",
    )

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout=(
                    "DECIMAL       HEXADECIMAL     DESCRIPTION\n"
                    "--------------------------------------------------------------------------------\n"
                    f"0             0x0             {cover_desc}\n"
                    f"{pk_offset:<13d} 0x{pk_offset:X}         Zip archive data, name: flag.txt\n"
                ),
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            extracted_sub = out_dir / f"_{sample_path.name}.extracted"
            extracted_sub.mkdir(parents=True, exist_ok=True)
            (extracted_sub / f"{pk_offset:X}.zip").write_bytes(zip_bytes)
            return RunResult(0, "", "", False, False)
        if argv[0] == "foremost":
            out_dir = Path(argv[argv.index("-o") + 1])
            (out_dir / cover_ext).mkdir(parents=True, exist_ok=True)
            (out_dir / "zip").mkdir(parents=True, exist_ok=True)
            # Simulate foremost carving the cover image up to EOF (different SHA from polyglot)
            (out_dir / cover_ext / f"00000000.{cover_ext}").write_bytes(raw_bytes[:pk_offset])
            (out_dir / "zip" / "00000001.zip").write_bytes(zip_bytes)
            (out_dir / "audit.txt").write_text(
                f"0:\t00000000.{cover_ext}\t10 KB\t0\t\n"
                f"1:\t00000001.zip\t{len(zip_bytes)} B\t{pk_offset}\t\n",
                encoding="utf-8",
            )
            return RunResult(0, "", "", False, False)
        raise AssertionError(f"Unexpected argv: {argv}")

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "found"
    assert "Zip archive data" in result.output
    assert result.meta["ignored_self_matches"] == 1
    assert len(result.files) == 2

    by_name = {item["name"]: item for item in result.meta["extracted_files"]}
    assert "flag.txt" in by_name
    flag_record = by_name["flag.txt"]
    assert flag_record["sha256"] == hashlib.sha256((res_dir / flag_record["path"]).read_bytes()).hexdigest()
    assert expected_flag in (res_dir / flag_record["path"]).read_text(encoding="utf-8")

    # Identical ZIP carved by both binwalk and foremost is deduplicated in merged list
    zip_records = [item for item in result.meta["extracted_files"] if item["sha256"] == zip_sha]
    assert len(zip_records) == 1
    assert zip_records[0]["tools"] == ["binwalk", "foremost"]
    assert zip_records[0]["size"] == len(zip_bytes)


def test_neutralizes_crafted_zip_slip_archive_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _minimal_png_bytes()
    malicious_zip = _build_zip_bytes(
        [
            ("../../outside_escape.txt", b"pwned", None),
            ("/etc/passwd", b"root:x:0:0", None),
            ("C:\\Windows\\evil.dll", b"bad", None),
            ("sub/../../../escape2.txt", b"pwned2", None),
            ("symlink_passwd", b"/etc/passwd", (stat.S_IFLNK | 0o777) << 16),
            ("nested/safe_flag.txt", b"TARTARUS{zip_slip_blocked}", None),
        ]
    )
    crafted_image = png_bytes + malicious_zip
    ctx = _make_ctx(tmp_path, filename="zip_slip.png", content=crafted_image)

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                0,
                "0 0x0 PNG image\n100 0x64 Zip archive data\n",
                "",
                False,
                False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "payload.zip").write_bytes(malicious_zip)
            return RunResult(0, "", "", False, False)
        if argv[0] == "foremost":
            return RunResult(0, "", "", False, False)
        raise AssertionError(f"Unexpected argv: {argv}")

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "found"
    assert "zip_slip" in result.meta["limits_hit"]
    assert len(result.meta["rejected_paths"]) >= 5
    assert not (tmp_path / "outside_escape.txt").exists()
    assert not (ctx.result_dir / "outside_escape.txt").exists()

    # Safe member still extracted cleanly inside result_dir/carving/
    extracted_texts = [
        (ctx.result_dir / rel).read_bytes() for rel in result.files
    ]
    assert b"TARTARUS{zip_slip_blocked}" in extracted_texts


def test_neutralizes_crafted_tar_slip_and_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _minimal_png_bytes()
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tf:
        evil = tarfile.TarInfo("../../evil.txt")
        evil_data = b"traversal"
        evil.size = len(evil_data)
        tf.addfile(evil, io.BytesIO(evil_data))

        sym = tarfile.TarInfo("link_out")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)

        ok = tarfile.TarInfo("safe.txt")
        ok_data = b"TARTARUS{tar_safe}"
        ok.size = len(ok_data)
        tf.addfile(ok, io.BytesIO(ok_data))

    tar_bytes = tar_buf.getvalue()
    ctx = _make_ctx(tmp_path, filename="tar_slip.png", content=png_bytes + tar_bytes)

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 POSIX tar archive\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            (out_dir / "archive.tar").write_bytes(tar_bytes)
            return RunResult(0, "", "", False, False)
        if argv[0] == "foremost":
            return RunResult(0, "", "", False, False)
        raise AssertionError(f"Unexpected argv: {argv}")

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "found"
    assert "zip_slip" in result.meta["limits_hit"]
    assert "../../evil.txt" in result.meta["rejected_paths"]
    assert "link_out" in result.meta["rejected_paths"]
    assert any(
        (ctx.result_dir / rel).read_bytes() == b"TARTARUS{tar_safe}"
        for rel in result.files
    )


def test_neutralizes_crafted_zip_bomb_size_and_streaming_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _minimal_png_bytes()
    # 15 MiB of zeros compresses down to ~15 KiB, exceeding the 10 MiB single-file cap.
    bomb_payload = b"\x00" * (15 * 1024 * 1024)
    bomb_zip = _build_zip_bytes([("bomb.bin", bomb_payload, None)])
    ctx = _make_ctx(tmp_path, filename="zip_bomb.png", content=png_bytes + bomb_zip)

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            (out_dir / "bomb.zip").write_bytes(bomb_zip)
            return RunResult(0, "", "", False, False)
        if argv[0] == "foremost":
            return RunResult(0, "", "", False, False)
        raise AssertionError(f"Unexpected argv: {argv}")

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "found"
    assert "zip_bomb" in result.meta["limits_hit"]
    assert result.meta["total_extracted_bytes"] == len(bomb_zip)
    assert all(item["name"] != "bomb.bin" for item in result.meta["extracted_files"])


def test_neutralizes_gzip_streaming_and_multifile_total_bombs(
    tmp_path: Path,
) -> None:
    # 1. Gzip stream bomb (no reliable header size): aborted mid-stream at single-file cap
    gz_path = tmp_path / "stream_bomb.gz"
    with gzip.open(gz_path, "wb") as gz:
        gz.write(b"A" * (512 * 1024))

    unpack_root = tmp_path / "unpack"
    unpack_root.mkdir()
    budget = ExtractionBudget(
        limits=ExtractionLimits(
            max_total_bytes=128 * 1024,
            max_single_file_bytes=64 * 1024,
        )
    )
    artifacts = _safe_extract_archive(
        gz_path,
        unpack_root,
        budget=budget,
        tool="binwalk",
        depth=1,
        archive_label="stream_bomb.gz",
    )

    assert artifacts == []
    assert "zip_bomb" in budget.limits_hit
    assert budget.total_bytes == 0
    leftover_files = [p for p in unpack_root.rglob("*") if p.is_file()]
    assert leftover_files == []

    # 2. Multi-file ZIP bomb: each member fits single-file cap (64 KiB),
    #    but combined size (3 * 50 KiB = 150 KiB) exceeds total byte cap (128 KiB).
    multi_zip_bytes = _build_zip_bytes(
        [
            ("part1.bin", b"X" * (50 * 1024), None),
            ("part2.bin", b"Y" * (50 * 1024), None),
            ("part3.bin", b"Z" * (50 * 1024), None),
        ]
    )
    multi_zip_path = tmp_path / "multi_bomb.zip"
    multi_zip_path.write_bytes(multi_zip_bytes)

    budget_multi = ExtractionBudget(
        limits=ExtractionLimits(
            max_total_bytes=128 * 1024,
            max_single_file_bytes=64 * 1024,
        )
    )
    multi_artifacts = _safe_extract_archive(
        multi_zip_path,
        unpack_root,
        budget=budget_multi,
        tool="foremost",
        depth=1,
        archive_label="multi_bomb.zip",
    )
    assert len(multi_artifacts) == 2
    assert "zip_bomb" in budget_multi.limits_hit
    assert budget_multi.total_bytes == 100 * 1024


def test_neutralizes_disk_symlink_escape_in_tool_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    probe_link = tmp_path / "probe_symlink"
    try:
        os.symlink(outside_secret, probe_link)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation requires elevated privileges on this host")
    finally:
        if probe_link.is_symlink():
            probe_link.unlink()

    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            os.symlink(outside_secret, out_dir / "leak.txt")
            return RunResult(0, "", "", False, False)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_run_tool)

    result = CarvingAnalyzer().run(ctx)

    assert result.status == "found"
    assert "zip_slip" in result.meta["limits_hit"]
    assert "leak.txt" in result.meta["rejected_paths"]
    assert result.files == []


def test_neutralizes_file_count_and_recursion_depth_bombs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    png_bytes = _minimal_png_bytes()

    # 1. File count bomb: 120 files (> DEFAULT_MAX_EXTRACTED_FILES = 100)
    many_entries = [(f"f_{i:03d}.txt", f"data-{i}".encode(), None) for i in range(DEFAULT_MAX_EXTRACTED_FILES + 20)]
    many_zip = _build_zip_bytes(many_entries)
    (tmp_path / "count").mkdir(exist_ok=True)
    ctx_count = _make_ctx(tmp_path / "count", filename="many.png", content=png_bytes + many_zip)

    def fake_many(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            (out_dir / "many.zip").write_bytes(many_zip)
            return RunResult(0, "", "", False, False)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_many)
    res_count = CarvingAnalyzer().run(ctx_count)

    assert res_count.status == "found"
    assert "file_count_limit" in res_count.meta["limits_hit"]
    assert res_count.meta["extracted_file_count"] <= DEFAULT_MAX_EXTRACTED_FILES

    # 2. Recursion depth bomb: depth 1 -> 2 -> 3 -> 4 (exceeds DEFAULT_MAX_RECURSION_DEPTH = 3)
    deepest = _build_zip_bytes([("too_deep_secret.txt", b"should_not_extract", None)])
    layer = deepest
    for level in range(DEFAULT_MAX_RECURSION_DEPTH, 0, -1):
        layer = _build_zip_bytes([(f"layer_{level}.zip", layer, None)])

    depth_dir = tmp_path / "depth"
    depth_dir.mkdir()
    ctx_depth = _make_ctx(depth_dir, filename="nested.png", content=png_bytes + layer)

    def fake_depth(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            (out_dir / "nested_root.zip").write_bytes(layer)
            return RunResult(0, "", "", False, False)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", fake_depth)
    res_depth = CarvingAnalyzer().run(ctx_depth)

    assert res_depth.status == "found"
    assert "recursion_depth_limit" in res_depth.meta["limits_hit"]
    assert all(
        item["name"] != "too_deep_secret.txt"
        for item in res_depth.meta["extracted_files"]
    )


def test_handles_missing_file_missing_binaries_and_timeouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    res_dir = tmp_path / "results"
    res_dir.mkdir()
    missing_ctx = AnalyzerContext(
        file_path=tmp_path / "nope.png",
        result_dir=res_dir,
        mime="image/png",
    )
    assert CarvingAnalyzer().run(missing_ctx).status == "error"

    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())

    def missing_bin(*_args, **_kwargs) -> RunResult:
        raise FileNotFoundError("not installed")

    monkeypatch.setattr("app.analyzers.carving.run_tool", missing_bin)
    err_res = CarvingAnalyzer().run(ctx)
    assert err_res.status == "error"
    assert "not installed" in err_res.summary

    def timeout_bin(*_args, **_kwargs) -> RunResult:
        return RunResult(None, "", "", False, True)

    monkeypatch.setattr("app.analyzers.carving.run_tool", timeout_bin)
    timeout_res = CarvingAnalyzer().run(ctx)
    assert timeout_res.status == "timeout"


def test_both_tools_nonzero_exit_returns_error_and_timeout_plus_missing_returns_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())

    # 1. Both tools exit non-zero -> status == "error"
    def both_nonzero(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        return RunResult(2, "", "tool failed", False, False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", both_nonzero)
    res_both_err = CarvingAnalyzer().run(ctx)
    assert res_both_err.status == "error"
    assert res_both_err.meta["binwalk_failed"] is True
    assert res_both_err.meta["foremost_failed"] is True

    # 2. One times out and the other is missing -> status == "timeout"
    def binwalk_timeout_foremost_missing(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk":
            return RunResult(None, "", "", False, True)
        raise FileNotFoundError("foremost not installed")

    monkeypatch.setattr("app.analyzers.carving.run_tool", binwalk_timeout_foremost_missing)
    res_bw_to = CarvingAnalyzer().run(ctx)
    assert res_bw_to.status == "timeout"
    assert res_bw_to.meta["binwalk_timed_out"] is True
    assert res_bw_to.meta["foremost_available"] is False

    def binwalk_missing_foremost_timeout(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk":
            raise FileNotFoundError("binwalk not installed")
        return RunResult(None, "", "", False, True)

    monkeypatch.setattr("app.analyzers.carving.run_tool", binwalk_missing_foremost_timeout)
    res_fm_to = CarvingAnalyzer().run(ctx)
    assert res_fm_to.status == "timeout"
    assert res_fm_to.meta["binwalk_available"] is False
    assert res_fm_to.meta["foremost_timed_out"] is True

    # 3. One exits non-zero and the other is missing -> status == "error"
    def binwalk_err_foremost_missing(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk":
            return RunResult(1, "", "bad input", False, False)
        raise FileNotFoundError("foremost not installed")

    monkeypatch.setattr("app.analyzers.carving.run_tool", binwalk_err_foremost_missing)
    res_one_err = CarvingAnalyzer().run(ctx)
    assert res_one_err.status == "error"


def test_collect_checks_count_and_size_before_hashing_oversized_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.analyzers.carving as carving_mod

    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())
    hashed_paths: list[str] = []
    real_sha256_file = carving_mod._sha256_file

    def tracking_sha256_file(path: Path) -> str:
        hashed_paths.append(path.name)
        return real_sha256_file(path)

    monkeypatch.setattr(carving_mod, "_sha256_file", tracking_sha256_file)

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            # Write two files (sorted): huge.bin exceeds max_single_file_bytes;
            # small_1.bin & small_2.bin hit max_files=1 so small_2.bin is skipped before hashing.
            (out_dir / "huge.bin").write_bytes(b"H" * (128 * 1024))
            (out_dir / "small_1.bin").write_bytes(b"ok-1")
            (out_dir / "small_2.bin").write_bytes(b"ok-2")
            return RunResult(0, "", "", False, False)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr(carving_mod, "run_tool", fake_run_tool)

    analyzer = CarvingAnalyzer(
        limits=ExtractionLimits(
            max_total_bytes=1024 * 1024,
            max_single_file_bytes=32 * 1024,
            max_files=1,
        )
    )
    res = analyzer.run(ctx)

    assert res.status == "found"
    assert "huge.bin" not in hashed_paths
    assert "small_2.bin" not in hashed_paths
    assert hashed_paths == ["small_1.bin"]


def test_enforces_byte_and_file_count_limits_during_tool_extraction_and_bounds_peak_temp_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.analyzers.carving as carving_mod

    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())
    real_run_tool = run_tool
    total_attempted_bytes = 20 * 256 * 1024  # 5 MiB would be written if unguarded

    def runaway_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            writer_script = (
                "import pathlib, time\n"
                f"out = pathlib.Path({str(out_dir)!r})\n"
                "chunk = b'X' * (256 * 1024)\n"
                "for i in range(20):\n"
                "    (out / f'blob_{i:02d}.bin').write_bytes(chunk)\n"
                "    time.sleep(0.03)\n"
            )
            return real_run_tool([sys.executable, "-c", writer_script], cwd=cwd, timeout=timeout)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr(carving_mod, "run_tool", runaway_run_tool)

    max_total = 512 * 1024
    analyzer = CarvingAnalyzer(
        limits=ExtractionLimits(
            max_total_bytes=max_total,
            max_single_file_bytes=256 * 1024,
            max_files=10,
        )
    )
    started = time.monotonic()
    res = analyzer.run(ctx)
    elapsed = time.monotonic() - started

    assert res.status == "found"
    assert "zip_bomb" in res.meta["limits_hit"]
    assert res.meta["peak_temp_bytes"] < total_attempted_bytes // 2
    assert res.meta["total_extracted_bytes"] <= max_total
    assert elapsed < 5.0


def test_enforces_file_count_limit_during_tool_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.analyzers.carving as carving_mod

    ctx = _make_ctx(tmp_path, content=_minimal_png_bytes())
    real_run_tool = run_tool

    def many_files_run_tool(argv: list[str], cwd=None, timeout: float = 30.0) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(0, "100 0x64 Zip archive data\n", "", False, False)
        if argv[0] == "binwalk" and "-e" in argv:
            out_dir = Path(argv[argv.index("--directory") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            writer_script = (
                "import pathlib, time\n"
                f"out = pathlib.Path({str(out_dir)!r})\n"
                "for i in range(60):\n"
                "    (out / f'item_{i:02d}.txt').write_text('ok', encoding='utf-8')\n"
                "    time.sleep(0.02)\n"
            )
            return real_run_tool([sys.executable, "-c", writer_script], cwd=cwd, timeout=timeout)
        return RunResult(0, "", "", False, False)

    monkeypatch.setattr(carving_mod, "run_tool", many_files_run_tool)

    analyzer = CarvingAnalyzer(
        limits=ExtractionLimits(
            max_total_bytes=1024 * 1024,
            max_single_file_bytes=64 * 1024,
            max_files=5,
        )
    )
    res = analyzer.run(ctx)

    assert res.status == "found"
    assert "file_count_limit" in res.meta["limits_hit"]
    assert res.meta["extracted_file_count"] <= 5


def test_runs_safely_inside_isolated_process_runner(
    tmp_path: Path,
) -> None:
    sample_png = SAMPLES_DIR / "zip" / "sauravkrsingh19.png"
    res_dir = tmp_path / "results"
    res_dir.mkdir()
    ctx = AnalyzerContext(
        file_path=sample_png,
        result_dir=res_dir,
        mime="image/png",
        submission_id="sub-proc-1",
    )

    res = run_analyzer(CarvingAnalyzer(), ctx)

    assert res.status != "skipped"
    if shutil.which("binwalk") and shutil.which("foremost"):
        assert res.status == "found"
        assert any(
            "TARTARUS{z1p_4pp3nd3d_4ft3r_th3_png}"
            in (res_dir / rel).read_text(encoding="utf-8", errors="replace")
            for rel in res.files
        )
    else:
        assert res.status == "error"
        assert "not installed" in res.summary


@pytest.mark.skipif(
    shutil.which("binwalk") is None or shutil.which("foremost") is None,
    reason="binwalk and foremost binaries are required",
)
@pytest.mark.parametrize(
    ("image_rel", "meta_rel"),
    [
        ("appended-zip/s4meer-dev.png", "appended-zip/s4meer-dev.json"),
        ("zip/sauravkrsingh19.png", "zip/sauravkrsingh19.json"),
        ("zip/Taskmaster-afk.jpg", "zip/Taskmaster-afk.json"),
        ("zip/tejasv01.png", "zip/tejasv01.json"),
    ],
)
def test_live_tools_extract_repo_zip_samples(
    tmp_path: Path,
    image_rel: str,
    meta_rel: str,
) -> None:
    sample_path = SAMPLES_DIR / image_rel
    expected_flag = json.loads((SAMPLES_DIR / meta_rel).read_text(encoding="utf-8"))["flag"]
    mime = "image/jpeg" if sample_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    res_dir = tmp_path / "results"
    res_dir.mkdir()

    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=sample_path, result_dir=res_dir, mime=mime)
    )

    assert result.status == "found"
    assert result.files
    assert any(
        expected_flag in (res_dir / rel).read_text(encoding="utf-8", errors="replace")
        for rel in result.files
    )
