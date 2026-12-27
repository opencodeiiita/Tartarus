"""Tests for Binwalk + Foremost CarvingAnalyzer, zip-slip, zip-bomb, and samples."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from app.analyzers import AnalyzerContext, discover_analyzers
from app.analyzers.carving import (
    CarvingAnalyzer,
    CarvingLimits,
    _ExtractionBudget,
    parse_binwalk_output,
    parse_foremost_audit,
    safe_extract_zip,
)
from app.analyzers.registry import get_default_registry, run_analyzer
from app.utils.runner import RunResult

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = REPO_ROOT / "samples"


def _make_zip_bytes(entries: list[tuple[str, bytes, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, ext_attr in entries:
            info = zipfile.ZipInfo(name)
            if ext_attr is not None:
                info.external_attr = ext_attr
            zf.writestr(info, data)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# A. Plugin and discovery tests
# ---------------------------------------------------------------------------


def test_carving_analyzer_discovered_and_registered() -> None:
    analyzers = {a.name: a for a in discover_analyzers()}
    assert "carving" in analyzers
    analyzer = analyzers["carving"]
    assert isinstance(analyzer, CarvingAnalyzer)
    assert analyzer.name == "carving"
    assert analyzer.label == "Binwalk + Foremost Carving"
    assert analyzer.supported_mimes == frozenset({"image/*"})
    assert analyzer.supports_mime("image/png") is True
    assert analyzer.supports_mime("image/jpeg") is True
    assert analyzer.supports_mime("application/pdf") is False


def test_carving_analyzer_mime_mismatch_skipped(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    ctx = AnalyzerContext(
        file_path=pdf,
        result_dir=tmp_path / "res",
        mime="application/pdf",
    )
    reason = CarvingAnalyzer().skip_reason(ctx)
    assert reason is not None
    assert "Unsupported MIME type" in reason


# ---------------------------------------------------------------------------
# B. Binwalk parsing and execution tests
# ---------------------------------------------------------------------------


def test_parse_binwalk_output_valid_and_malformed() -> None:
    raw = (
        "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
        "--------------------------------------------------------------------------------\n"
        "0             0x0             PNG image, 100 x 100, 8-bit/color RGBA, non-interlaced\n"
        "2572          0xA0C           Zip archive data, at least v2.0 to extract, name: flag.txt\n"
        "not a valid row\n"
    )
    sigs = parse_binwalk_output(raw)
    assert len(sigs) == 2
    assert sigs[0]["offset"] == 0
    assert sigs[0]["offset_hex"] == "0x0"
    assert sigs[0]["signature"] == "PNG image"
    assert sigs[1]["offset"] == 2572
    assert sigs[1]["offset_hex"] == "0xA0C"
    assert "flag.txt" in sigs[1]["description"]


def test_binwalk_empty_output_returns_nothing(tmp_path: Path, monkeypatch) -> None:
    img = tmp_path / "clean.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    res_dir = tmp_path / "res"

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "nothing"
    assert res.files == []
    assert res.meta["binwalk"]["signature_count"] == 0


def test_binwalk_staged_extraction_inside_result_dir(tmp_path: Path, monkeypatch) -> None:
    img = tmp_path / "poly.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"A" * 64)
    res_dir = tmp_path / "res"
    seen_cwds: list[Path] = []
    payload = b"secret-carved-payload"

    def _fake_run_tool(argv: list[str], **kwargs) -> RunResult:
        cwd = Path(kwargs["cwd"])
        seen_cwds.append(cwd)
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="64            0x40            Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            out_idx = argv.index("-C") + 1
            stage = Path(argv[out_idx])
            assert res_dir.resolve() in stage.resolve().parents
            extracted_file = stage / "_poly.png.extracted" / "secret.txt"
            extracted_file.parent.mkdir(parents=True, exist_ok=True)
            extracted_file.write_bytes(payload)
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "found"
    assert all(res_dir.resolve() in c.resolve().parents for c in seen_cwds)
    assert len(res.files) == 1
    assert res.files[0] == "carving/binwalk/_poly.png.extracted/secret.txt"
    assert res.meta["extracted_files"][0]["sha256"] == hashlib.sha256(payload).hexdigest()
    # Staging directory must be cleaned up.
    assert not list(res_dir.glob("carving-stage-*"))


# ---------------------------------------------------------------------------
# C. Foremost parsing and self-match tests
# ---------------------------------------------------------------------------


def test_parse_foremost_audit_valid_and_malformed() -> None:
    audit = (
        "Foremost version 1.5.7 by Jesse Kornblum\n"
        "Num      Name (bs=512)         Size      File Offset     Comment\n"
        "0:      00000000.png           2725               0\n"
        "1:      00000005.zip            153            2572\n"
        "corrupted line without columns\n"
    )
    entries = parse_foremost_audit(audit)
    assert len(entries) == 2
    assert entries[0]["filename"] == "00000000.png"
    assert entries[0]["offset"] == 0
    assert entries[1]["filename"] == "00000005.zip"
    assert entries[1]["size"] == 153
    assert entries[1]["offset"] == 2572


def test_foremost_ignores_self_match_but_keeps_legitimate_carved_png(
    tmp_path: Path, monkeypatch
) -> None:
    orig_bytes = b"\x89PNG\r\n\x1a\n" + b"ORIGINAL" * 10
    embedded_png = b"\x89PNG\r\n\x1a\n" + b"EMBEDDED_PNG" * 5
    img = tmp_path / "host.png"
    img.write_bytes(orig_bytes)
    res_dir = tmp_path / "res"

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk":
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        out_dir = Path(argv[argv.index("-o") + 1])
        png_dir = out_dir / "png"
        png_dir.mkdir(parents=True, exist_ok=True)
        # Self-match of original uploaded image
        (png_dir / "00000000.png").write_bytes(orig_bytes)
        # Legitimate carved PNG with same extension
        (png_dir / "00000001.png").write_bytes(embedded_png)
        (out_dir / "audit.txt").write_text(
            f"0: 00000000.png {len(orig_bytes)} 0\n"
            f"1: 00000001.png {len(embedded_png)} 512\n",
            encoding="utf-8",
        )
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "found"
    assert res.meta["foremost"]["ignored_self_matches"] == 1
    assert res.files == ["carving/foremost/png/00000001.png"]
    assert res.meta["extracted_files"][0]["sha256"] == hashlib.sha256(embedded_png).hexdigest()


# ---------------------------------------------------------------------------
# D. Zip-slip regression tests
# ---------------------------------------------------------------------------


def test_zip_slip_traversal_absolute_and_symlink_rejected(tmp_path: Path) -> None:
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("do-not-overwrite", encoding="utf-8")

    malicious_zip = tmp_path / "evil.zip"
    symlink_attr = (stat.S_IFLNK | 0o777) << 16
    malicious_zip.write_bytes(
        _make_zip_bytes(
            [
                ("../../outside.txt", b"PWNED", None),
                ("/abs_outside.txt", b"PWNED_ABS", None),
                ("C:\\win_outside.txt", b"PWNED_WIN", None),
                ("symlink_escape", b"/etc/passwd", symlink_attr),
                ("safe/hello.txt", b"safe-content", None),
            ]
        )
    )

    dest = tmp_path / "extract"
    limits = CarvingLimits()
    budget = _ExtractionBudget(limits=limits)
    extracted = safe_extract_zip(malicious_zip, dest, limits, budget)

    assert outside_target.read_text(encoding="utf-8") == "do-not-overwrite"
    assert len(extracted) == 1
    assert Path(extracted[0]["abs_path"]).name == "hello.txt"
    assert len(budget.rejected_paths) == 4


def test_zip_slip_through_carving_analyzer_pipeline(
    tmp_path: Path, monkeypatch
) -> None:
    outside = tmp_path / "outside_marker.txt"
    img = tmp_path / "carrier.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"X" * 32)
    res_dir = tmp_path / "res"

    evil_zip_bytes = _make_zip_bytes(
        [
            ("../../../outside_marker.txt", b"OVERWRITTEN", None),
            ("legit.txt", b"ok", None),
        ]
    )

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            (stage / "carved.zip").write_bytes(evil_zip_bytes)
            # Also test symlink inside staging if platform permits
            try:
                os.symlink(outside, stage / "escape_link.txt")
            except OSError:
                pass
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert not outside.exists()
    assert res.meta["resource_usage"]["rejected_paths_count"] >= 1
    for f in res.files:
        assert ".." not in PurePosixPath(f).parts
        assert not PureWindowsPath(f).drive


# ---------------------------------------------------------------------------
# E. Zip-bomb & resource-exhaustion regression tests
# ---------------------------------------------------------------------------


def test_zip_bomb_stops_mid_stream_and_bounds_disk_usage(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "bomb_carrier.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"B" * 32)
    res_dir = tmp_path / "res"

    # 2 MiB of zeros compresses to ~2 KiB
    bomb_zip = _make_zip_bytes([("huge.bin", b"\x00" * (2 * 1024 * 1024), None)])
    limits = CarvingLimits(
        max_total_bytes=128 * 1024,
        max_individual_file_size=96 * 1024,
        max_file_count=10,
        max_recursion_depth=2,
    )

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            (stage / "bomb.zip").write_bytes(bomb_zip)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer(limits=limits).run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "error"
    assert "exceeded" in res.summary.lower()
    assert res.meta["resource_usage"]["limit_exceeded"] is not None
    assert res.meta["resource_usage"]["total_extracted_bytes"] <= limits.max_total_bytes
    assert not (res_dir / "carving" / "binwalk" / "bomb_contents" / "huge.bin").exists()
    assert not list(res_dir.glob("carving-stage-*"))


def test_file_count_and_recursion_depth_limits_enforced(tmp_path: Path) -> None:
    # 1. File count limit
    many_files_zip = tmp_path / "many.zip"
    many_files_zip.write_bytes(
        _make_zip_bytes([(f"f{i}.txt", b"hi", None) for i in range(8)])
    )
    limits = CarvingLimits(max_file_count=3, max_recursion_depth=1)
    budget = _ExtractionBudget(limits=limits)
    extracted = safe_extract_zip(many_files_zip, tmp_path / "out1", limits, budget)
    assert len(extracted) == 3
    assert "file count" in (budget.limit_exceeded or "").lower()

    # 2. Recursion depth limit (3 nested zips when max_recursion_depth=1)
    inner = _make_zip_bytes([("deep.txt", b"deep", None)])
    mid = _make_zip_bytes([("inner.zip", inner, None)])
    outer = _make_zip_bytes([("mid.zip", mid, None)])
    outer_path = tmp_path / "outer.zip"
    outer_path.write_bytes(outer)

    limits2 = CarvingLimits(max_file_count=20, max_recursion_depth=1)
    budget2 = _ExtractionBudget(limits=limits2)
    extracted2 = safe_extract_zip(outer_path, tmp_path / "out2", limits2, budget2)
    assert "recursion depth" in (budget2.limit_exceeded or "").lower()
    assert all(Path(item["abs_path"]).name != "deep.txt" for item in extracted2)


# ---------------------------------------------------------------------------
# F. Hashing, deduplication, and metadata tests
# ---------------------------------------------------------------------------


def test_deduplication_preserves_provenance_and_metadata_agreement(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "dup.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"D" * 32)
    res_dir = tmp_path / "res"
    shared_payload = b"TARTARUS{shared_carved_secret}"
    expected_sha = hashlib.sha256(shared_payload).hexdigest()

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            (stage / "bw_flag.txt").write_bytes(shared_payload)
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        out_dir = Path(argv[argv.index("-o") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "fm_flag.txt").write_bytes(shared_payload)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "found"
    assert len(res.files) == 1
    assert len(res.meta["extracted_files"]) == 1
    entry = res.meta["extracted_files"][0]
    assert entry["sha256"] == expected_sha
    assert entry["size"] == len(shared_payload)
    assert entry["tools"] == ["binwalk", "foremost"]
    assert res.files == [entry["path"]]
    json.dumps(res.meta)


# ---------------------------------------------------------------------------
# G. Failure, timeout, and error isolation tests
# ---------------------------------------------------------------------------


def test_partial_tool_failure_and_both_fail_and_timeout(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "sample.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"T" * 32)

    # 1. Binwalk fails, Foremost succeeds with carved file -> found
    def _bw_fail_fm_ok(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk":
            return RunResult(returncode=1, stdout="", stderr="boom", truncated=False, timed_out=False)
        out_dir = Path(argv[argv.index("-o") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "00000001.txt").write_bytes(b"carved")
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _bw_fail_fm_ok)
    res1 = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "r1", mime="image/png")
    )
    assert res1.status == "found"
    assert res1.meta["binwalk"]["status"] == "error"
    assert res1.meta["foremost"]["status"] == "ok"

    # 2. Both fail -> error
    monkeypatch.setattr(
        "app.analyzers.carving.run_tool",
        lambda *_a, **_k: RunResult(
            returncode=2, stdout="", stderr="err", truncated=False, timed_out=False
        ),
    )
    res2 = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "r2", mime="image/png")
    )
    assert res2.status == "error"

    # 3. Both time out -> timeout
    monkeypatch.setattr(
        "app.analyzers.carving.run_tool",
        lambda *_a, **_k: RunResult(
            returncode=None, stdout="", stderr="", truncated=False, timed_out=True
        ),
    )
    res3 = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "r3", mime="image/png")
    )
    assert res3.status == "timeout"


# ---------------------------------------------------------------------------
# H. Real repository samples verification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rel_sample", "mime"),
    [
        ("zip/sauravkrsingh19.png", "image/png"),
        ("zip/Taskmaster-afk.jpg", "image/jpeg"),
        ("zip/tejasv01.png", "image/png"),
        ("appended-zip/s4meer-dev.png", "image/png"),
        ("appended-zip/VyomVyas4765.jpg", "image/jpeg"),
    ],
)
def test_repository_samples_carve_embedded_flag_via_registry(
    tmp_path: Path, monkeypatch, rel_sample: str, mime: str
) -> None:
    sample_path = SAMPLES_DIR / rel_sample
    assert sample_path.is_file(), f"Missing sample: {sample_path}"

    raw = sample_path.read_bytes()
    pk_offset = raw.find(b"PK\x03\x04")
    assert pk_offset > 0
    embedded_zip = raw[pk_offset:]

    def _sample_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout=f"{pk_offset}  0x{pk_offset:X}  Zip archive data, name: flag.txt\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            (stage / f"{pk_offset:X}.zip").write_bytes(embedded_zip)
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        out_dir = Path(argv[argv.index("-o") + 1])
        zip_dir = out_dir / "zip"
        zip_dir.mkdir(parents=True, exist_ok=True)
        (zip_dir / "00000001.zip").write_bytes(embedded_zip)
        (out_dir / "audit.txt").write_text(
            f"0: 00000001.zip {len(embedded_zip)} {pk_offset}\n",
            encoding="utf-8",
        )
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _sample_run_tool)

    registry = get_default_registry()
    analyzer = registry.get("carving")
    assert analyzer is not None

    res_dir = tmp_path / "res"
    res = analyzer.run(
        AnalyzerContext(file_path=sample_path, result_dir=res_dir, mime=mime)
    )
    assert res.status == "found"
    assert any(p.endswith("flag.txt") for p in res.files)
    assert res.meta["binwalk"]["signature_count"] == 1
    assert res.meta["binwalk"]["signatures"][0]["offset"] == pk_offset


@pytest.mark.skipif(
    not (shutil.which("binwalk") and shutil.which("foremost")),
    reason="binwalk and foremost binaries not installed on host",
)
@pytest.mark.parametrize(
    ("rel_sample", "mime"),
    [
        ("zip/sauravkrsingh19.png", "image/png"),
        ("zip/Taskmaster-afk.jpg", "image/jpeg"),
        ("zip/tejasv01.png", "image/png"),
        ("appended-zip/s4meer-dev.png", "image/png"),
        ("appended-zip/VyomVyas4765.jpg", "image/jpeg"),
    ],
)
def test_repository_samples_real_binaries_end_to_end(
    tmp_path: Path, rel_sample: str, mime: str
) -> None:
    sample_path = SAMPLES_DIR / rel_sample
    registry = get_default_registry()
    analyzer = registry.get("carving")
    assert analyzer is not None
    res = run_analyzer(
        analyzer,
        AnalyzerContext(
            file_path=sample_path,
            result_dir=tmp_path / "res",
            mime=mime,
        ),
    )
    assert res.status == "found"
    assert res.files


# ---------------------------------------------------------------------------
# I. Hardening regressions (hard links, pre-copy dedup, skip empty extract)
# ---------------------------------------------------------------------------


def test_hard_link_inside_staging_rejected(tmp_path: Path, monkeypatch) -> None:
    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")

    img = tmp_path / "hl.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"H" * 32)
    res_dir = tmp_path / "res"

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            os.link(outside_secret, stage / "hardlink_escape.txt")
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.files == []
    assert res.meta["resource_usage"]["rejected_paths_count"] >= 1
    assert "hardlink_escape.txt" in res.meta["resource_usage"]["rejected_paths"]


def test_pre_copy_deduplication_avoids_duplicate_disk_writes(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "dedup_disk.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"M" * 32)
    res_dir = tmp_path / "res"
    payload = b"IDENTICAL_CARVED_BYTES"

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            (stage / "bw.bin").write_bytes(payload)
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        out_dir = Path(argv[argv.index("-o") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "fm.bin").write_bytes(payload)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert res.status == "found"
    assert len(res.files) == 1
    assert res.meta["resource_usage"]["total_extracted_bytes"] == len(payload)
    assert res.meta["extracted_files"][0]["tools"] == ["binwalk", "foremost"]
    disk_files = [p for p in (res_dir / "carving").rglob("*") if p.is_file()]
    assert len(disk_files) == 1


def test_binwalk_skips_extraction_when_no_signatures_found(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "clean.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"C" * 32)
    invocations: list[list[str]] = []

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        invocations.append(argv)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )
    assert res.status == "nothing"
    assert [argv[0] for argv in invocations] == ["binwalk", "foremost"]


def test_carving_limits_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="CarvingLimits"):
        CarvingLimits(max_total_bytes=0)
    with pytest.raises(ValueError, match="CarvingLimits"):
        CarvingLimits(max_file_count=0)
    with pytest.raises(ValueError, match="CarvingLimits"):
        CarvingLimits(max_recursion_depth=-1)
    with pytest.raises(ValueError, match="CarvingLimits"):
        CarvingLimits(max_traversal_entries=0)


def test_live_staging_guard_enforces_limits_while_tool_writes(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "flood.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"F" * 32)
    res_dir = tmp_path / "res"
    limits = CarvingLimits(max_total_bytes=4096, max_file_count=5)
    invocations: list[list[str]] = []
    event_order: list[str] = []
    cancelled_mid_run = False
    orig_purge = __import__("app.analyzers.carving", fromlist=["_purge_staging_files"])._purge_staging_files

    def _tracked_purge(stage_dir: Path) -> None:
        event_order.append("purge")
        orig_purge(stage_dir)

    def _fake_run_tool(argv: list[str], **kwargs) -> RunResult:
        nonlocal cancelled_mid_run
        invocations.append(argv)
        cancel_ev = kwargs.get("cancel_event")
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            first = stage / "blob_0.bin"
            first.write_bytes(b"\x00" * 16_384)
            # Wait briefly so the live staging watcher signals cancel_event mid-run.
            for _ in range(25):
                if cancel_ev is not None and cancel_ev.is_set():
                    cancelled_mid_run = True
                    event_order.append("cancel_set")
                    break
                time.sleep(0.02)
            # Staging files must NOT be purged before run_tool returns.
            assert first.exists()
            event_order.append("runner_exit")
            return RunResult(
                returncode=None if cancelled_mid_run else 0,
                stdout="",
                stderr="",
                truncated=False,
                timed_out=False,
                cancelled=cancelled_mid_run,
            )
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving._purge_staging_files", _tracked_purge)
    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer(limits=limits).run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )
    assert cancelled_mid_run is True
    assert event_order == ["cancel_set", "runner_exit", "purge"]
    assert res.status == "error"
    assert "exceeded" in res.summary.lower()
    assert res.meta["resource_usage"]["total_extracted_bytes"] == 0
    # Foremost is skipped once the live staging guard trips during Binwalk.
    assert [argv[0] for argv in invocations] == ["binwalk", "binwalk"]


def test_incremental_walk_enforces_traversal_entry_limit(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "many_entries.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"E" * 32)
    limits = CarvingLimits(max_traversal_entries=4, max_file_count=50)

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            for i in range(10):
                (stage / f"f{i}.txt").write_bytes(b"x")
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer(limits=limits).run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )
    assert res.status == "error"
    assert "traversal entries" in (res.meta["resource_usage"]["limit_exceeded"] or "").lower()


def test_clean_image_with_offset_zero_container_signature_returns_nothing(
    tmp_path: Path, monkeypatch
) -> None:
    img = tmp_path / "clean_container.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"P" * 32)

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="0             0x0             PNG image, 100 x 100, 8-bit/color RGBA, non-interlaced\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )
    assert res.status == "nothing"
    assert res.files == []
    assert "PNG image" in res.output
    assert res.meta["binwalk"]["signature_count"] == 1
    assert res.meta["binwalk"]["signatures"][0]["offset"] == 0


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="run_tool uses POSIX process groups (os.set_blocking / os.killpg)",
)
def test_live_staging_guard_terminates_real_writer_and_stops_open_inode_writes(
    tmp_path: Path, monkeypatch
) -> None:
    """Verify live monitor kills the real writer process so open unlinked files stop growing."""
    from app.utils.runner import run_tool as real_run_tool

    img = tmp_path / "bomb.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"Z" * 32)
    res_dir = tmp_path / "res"
    pid_file = tmp_path / "writer.pid"
    bytes_log = tmp_path / "written.log"
    limits = CarvingLimits(max_total_bytes=8192, max_file_count=5)

    writer_script = tmp_path / "writer.py"
    writer_script.write_text(
        "import os, pathlib, sys, time\n"
        "stage = pathlib.Path(sys.argv[1])\n"
        "pid_file = pathlib.Path(sys.argv[2])\n"
        "bytes_log = pathlib.Path(sys.argv[3])\n"
        "pid_file.write_text(str(os.getpid()), encoding='utf-8')\n"
        "target = stage / 'open_flood.bin'\n"
        "fh = open(target, 'wb', buffering=0)\n"
        "total = 0\n"
        "for _ in range(200):\n"
        "    fh.write(b'A' * 4096)\n"
        "    total += 4096\n"
        "    bytes_log.write_text(str(total), encoding='utf-8')\n"
        "    time.sleep(0.02)\n",
        encoding="utf-8",
    )

    def _routed_run_tool(argv: list[str], **kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            proc_res = real_run_tool(
                [sys.executable, str(writer_script), str(stage), str(pid_file), str(bytes_log)],
                cwd=kwargs["cwd"],
                timeout=kwargs["timeout"],
                cancel_event=kwargs.get("cancel_event"),
            )
            real_events.append("runner_exit")
            return proc_res
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    real_events: list[str] = []
    orig_purge = __import__("app.analyzers.carving", fromlist=["_purge_staging_files"])._purge_staging_files

    def _tracked_purge(stage_dir: Path) -> None:
        real_events.append("purge")
        orig_purge(stage_dir)

    monkeypatch.setattr("app.analyzers.carving._purge_staging_files", _tracked_purge)
    monkeypatch.setattr("app.analyzers.carving.run_tool", _routed_run_tool)
    res = CarvingAnalyzer(limits=limits).run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )

    assert res.status == "error"
    assert "exceeded" in res.summary.lower()
    assert real_events == ["runner_exit", "purge"]
    writer_pid = int(pid_file.read_text(encoding="utf-8").strip())
    with pytest.raises(ProcessLookupError):
        os.kill(writer_pid, 0)

    written_at_exit = int(bytes_log.read_text(encoding="utf-8").strip())
    # Must be stopped well short of the full 800 KiB loop (200 * 4096).
    assert written_at_exit < 128 * 1024
    time.sleep(0.1)
    assert int(bytes_log.read_text(encoding="utf-8").strip()) == written_at_exit
    assert not list(res_dir.glob("carving-stage-*"))


def test_live_staging_guard_enforces_individual_file_size_limit(
    tmp_path: Path, monkeypatch
) -> None:
    """Single staged file exceeding max_individual_file_size must trip even when total fits."""
    img = tmp_path / "single_large.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"S" * 32)
    limits = CarvingLimits(
        max_total_bytes=128 * 1024,
        max_individual_file_size=4096,
        max_file_count=10,
    )
    cancelled = False

    def _fake_run_tool(argv: list[str], **kwargs) -> RunResult:
        nonlocal cancelled
        cancel_ev = kwargs.get("cancel_event")
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            stage = Path(argv[argv.index("-C") + 1])
            # 16 KiB single file: well under 128 KiB total, but > 4096 individual limit.
            (stage / "single_big.bin").write_bytes(b"\x00" * 16_384)
            for _ in range(25):
                if cancel_ev is not None and cancel_ev.is_set():
                    cancelled = True
                    break
                time.sleep(0.02)
            return RunResult(
                returncode=None if cancelled else 0,
                stdout="",
                stderr="",
                truncated=False,
                timed_out=False,
                cancelled=cancelled,
            )
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    res = CarvingAnalyzer(limits=limits).run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )
    assert cancelled is True
    assert res.status == "error"
    assert "individual file size limit" in (res.meta["resource_usage"]["limit_exceeded"] or "").lower()


def test_binwalk_runs_unprivileged_with_restricted_staging_when_root(
    tmp_path: Path, monkeypatch
) -> None:
    """When running as root (uid 0), binwalk -e must drop to nobody with 0700 staging."""
    import types

    img = tmp_path / "root_check.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"R" * 32)
    seen_ext_argv: list[list[str]] = []
    chown_calls: list[tuple[Path, int, int]] = []
    chmod_calls: list[tuple[Path, int]] = []

    fake_pwd = types.SimpleNamespace(
        getpwnam=lambda name: types.SimpleNamespace(pw_name=name, pw_uid=65534, pw_gid=65534)
    )
    monkeypatch.setitem(sys.modules, "pwd", fake_pwd)
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(
        os, "chown", lambda p, uid, gid: chown_calls.append((Path(p), uid, gid)), raising=False
    )
    monkeypatch.setattr(
        os, "chmod", lambda p, mode: chmod_calls.append((Path(p), mode)), raising=False
    )

    def _fake_run_tool(argv: list[str], **_kwargs) -> RunResult:
        if argv[0] == "binwalk" and "-e" not in argv:
            return RunResult(
                returncode=0,
                stdout="32 0x20 Zip archive data\n",
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if argv[0] == "binwalk" and "-e" in argv:
            seen_ext_argv.append(argv)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr("app.analyzers.carving.run_tool", _fake_run_tool)
    CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )

    assert len(seen_ext_argv) == 1
    assert "--run-as=nobody" in seen_ext_argv[0]
    assert "--run-as=root" not in seen_ext_argv[0]
    assert any(uid == 65534 and gid == 65534 and p.name == "binwalk" for p, uid, gid in chown_calls)
    assert any(mode == 0o700 and p.name == "binwalk" for p, mode in chmod_calls)
    assert any(mode == 0o711 and p.name.startswith("carving-stage-") for p, mode in chmod_calls)
