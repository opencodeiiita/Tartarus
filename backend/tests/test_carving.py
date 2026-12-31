"""Tests for CarvingAnalyzer: binwalk/foremost parsing, samples, zip-slip, and zip-bombs."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.analyzers import carving as carving_mod
from app.analyzers.base import AnalyzerContext
from app.analyzers.carving import (
    CarvingAnalyzer,
    ExtractionSecurityState,
    _extract_archive_recursive,
    _LiveQuotaWatchdog,
    parse_binwalk_output,
    parse_foremost_audit,
    sanitize_member_path,
)
from app.analyzers.registry import AnalyzerRegistry
from app.utils.runner import RunResult, run_tool

REPO_ROOT = Path(__file__).resolve().parents[2]
_SAMPLE_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")


def _discover_zip_samples() -> list[Path]:
    """Discover all repository zip/appended-zip samples from their JSON metadata entries."""
    discovered: list[Path] = []
    for folder in ("zip", "appended-zip"):
        sample_dir = REPO_ROOT / "samples" / folder
        if not sample_dir.is_dir():
            continue
        for json_path in sorted(sample_dir.glob("*.json")):
            try:
                meta = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if "flag" not in meta:
                continue
            for ext in _SAMPLE_IMAGE_EXTENSIONS:
                candidate = json_path.with_suffix(ext)
                if candidate.is_file():
                    discovered.append(candidate)
                    break
    return discovered


ZIP_SAMPLES = _discover_zip_samples()


def _make_clean_png(path: Path, size: tuple[int, int] = (32, 32)) -> Path:
    img = Image.new("RGBA", size, (40, 110, 200, 255))
    img.save(path, format="PNG")
    return path


def _build_polyglot_with_zip(png_path: Path, zip_bytes: bytes, out_path: Path) -> Path:
    out_path.write_bytes(png_path.read_bytes() + zip_bytes)
    return out_path


def _make_zip_bytes(entries: list[tuple[str, bytes, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data, unix_mode in entries:
            zi = zipfile.ZipInfo(name)
            if unix_mode is not None:
                zi.external_attr = (unix_mode & 0xFFFF) << 16
            zf.writestr(zi, data)
    return buf.getvalue()


def _simulate_carving_tools(monkeypatch, image_path: Path, *, zip_offset: int | None):
    """Stub binwalk & foremost CLI calls while exercising real file carving/extraction logic."""

    def fake_run_tool(argv: list[str], cwd=None, timeout: float = 30.0, **_kwargs) -> RunResult:
        tool = Path(argv[0]).name
        if tool == "prlimit" and "--" in argv:
            dash_idx = argv.index("--")
            argv = argv[dash_idx + 1 :]
            tool = Path(argv[0]).name

        if tool == "binwalk":
            if zip_offset is None:
                stdout = (
                    "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
                    "--------------------------------------------------------------------------------\n"
                    "0             0x0             PNG image, 32 x 32, 8-bit/color RGBA, non-interlaced\n"
                    "41            0x29            Zlib compressed data, default compression\n"
                )
            else:
                stdout = (
                    "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
                    "--------------------------------------------------------------------------------\n"
                    "0             0x0             PNG image, 32 x 32, 8-bit/color RGBA, non-interlaced\n"
                    f"{zip_offset:<14}{hex(zip_offset):<16}Zip archive data, at least v2.0 to extract\n"
                )
            return RunResult(returncode=0, stdout=stdout, stderr="", truncated=False, timed_out=False)

        if tool == "foremost":
            out_idx = argv.index("-o") + 1
            out_dir = Path(argv[out_idx])
            out_dir.mkdir(parents=True, exist_ok=True)
            data = image_path.read_bytes()
            is_jpeg = image_path.suffix.lower() in (".jpg", ".jpeg")
            img_ext = "jpg" if is_jpeg else "png"
            img_name = f"00000000.{img_ext}"
            # Simulate foremost carving the container at offset 0.
            img_dir = out_dir / img_ext
            img_dir.mkdir(exist_ok=True)
            (img_dir / img_name).write_bytes(data[:zip_offset] if zip_offset else data)
            audit_lines = ["Foremost version 1.5.7\nNum\t Name (bs=512)\t       Size\t File Offset\t Comment\n\n"]
            audit_lines.append(f"0:\t{img_name} \t       2 KB \t          0 \t \n")
            if zip_offset is not None:
                zip_dir = out_dir / "zip"
                zip_dir.mkdir(exist_ok=True)
                carved_zip = data[zip_offset:]
                (zip_dir / "00000001.zip").write_bytes(carved_zip)
                audit_lines.append(
                    f"1:\t00000001.zip \t       {max(1, len(carved_zip) // 1024)} KB \t          {zip_offset} \t \n"
                )
            (out_dir / "audit.txt").write_text("".join(audit_lines), encoding="utf-8")
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

        raise AssertionError(f"Unexpected CLI invocation: {argv}")

    monkeypatch.setattr(carving_mod, "run_tool", fake_run_tool)


def test_discovery_and_plugin_metadata() -> None:
    registry = AnalyzerRegistry.discover("app.analyzers")
    analyzer = registry.get("carving")
    assert analyzer is not None
    assert isinstance(analyzer, CarvingAnalyzer)
    assert analyzer.name == "carving"
    assert "image/*" in analyzer.supported_mimes
    assert analyzer.timeout > 0


def test_parse_binwalk_and_foremost_audit() -> None:
    bw_stdout = (
        "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
        "--------------------------------------------------------------------------------\n"
        "0             0x0             PNG image, 64 x 64, 8-bit/color RGB\n"
        "2572          0xA0C           Zip archive data, at least v2.0 to extract, name: flag.txt\n"
    )
    sigs = parse_binwalk_output(bw_stdout)
    assert len(sigs) == 2
    assert sigs[1].offset == 2572
    assert sigs[1].hex_offset == "0xA0C"
    assert "Zip archive data" in sigs[1].description

    audit = (
        "0:\t00000000.png \t       2 KB \t          0 \t  (64 x 64)\n"
        "1:\t00000005.zip \t     156 B  \t       2572 \t \n"
    )
    entries = parse_foremost_audit(audit)
    assert len(entries) == 2
    assert entries[0].filename == "00000000.png"
    assert entries[0].offset == 0
    assert entries[1].filename == "00000005.zip"
    assert entries[1].offset == 2572


def test_clean_png_ignores_self_match_and_returns_nothing(tmp_path: Path, monkeypatch) -> None:
    img = _make_clean_png(tmp_path / "clean.png")
    res_dir = tmp_path / "results"
    _simulate_carving_tools(monkeypatch, img, zip_offset=None)

    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )

    assert result.status == "nothing"
    assert result.files == []
    assert result.meta["extracted_files"] == []
    assert "0x0" in result.output


@pytest.mark.parametrize("sample_path", ZIP_SAMPLES, ids=lambda p: p.name)
def test_repository_zip_samples_extract_flags(
    sample_path: Path, tmp_path: Path, monkeypatch
) -> None:
    assert sample_path.is_file(), f"Missing sample: {sample_path}"
    data = sample_path.read_bytes()
    pk_offset = data.find(b"PK\x03\x04")
    assert pk_offset > 0

    meta_json = json.loads(sample_path.with_suffix(".json").read_text(encoding="utf-8"))
    expected_flag = meta_json["flag"]

    _simulate_carving_tools(monkeypatch, sample_path, zip_offset=pk_offset)
    res_dir = tmp_path / f"res_{sample_path.stem}"
    mime = "image/jpeg" if sample_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"

    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=sample_path, result_dir=res_dir, mime=mime)
    )

    assert result.status == "found"
    assert len(result.files) >= 2

    extracted_flag_files = [
        res_dir / rel
        for rel in result.files
        if (res_dir / rel).is_file()
        and expected_flag in (res_dir / rel).read_text(encoding="utf-8", errors="replace")
    ]
    assert extracted_flag_files

    # Verify merged metadata contains tool, size, and SHA-256 for every listed file.
    for art in result.meta["extracted_files"]:
        full = res_dir / art["path"]
        assert full.is_file()
        assert art["size"] == full.stat().st_size
        assert art["sha256"] == hashlib.sha256(full.read_bytes()).hexdigest()
        assert art["tool"]

    tool_result = result.to_tool_result(submission_id="sub-1", tool="carving", duration_ms=12)
    assert tool_result.status == "ok"


def test_crafted_zip_slip_and_symlinks_are_neutralised(tmp_path: Path, monkeypatch) -> None:
    escape_marker = tmp_path / "outside_target.txt"
    zip_bytes = _make_zip_bytes(
        [
            ("../../../outside_target.txt", b"PWNED", None),
            ("..\\..\\windows_escape.txt", b"PWNED", None),
            ("/etc/passwd", b"root:x:0:0:", None),
            ("C:\\Temp\\evil.txt", b"PWNED", None),
            ("sneaky_symlink", b"/etc/passwd", stat.S_IFLNK | 0o777),
            ("nested/safe_note.txt", b"TARTARUS{safe_sibling_ok}", None),
        ]
    )
    host_png = _make_clean_png(tmp_path / "base.png")
    polyglot = _build_polyglot_with_zip(host_png, zip_bytes, tmp_path / "zip_slip.png")
    zip_offset = host_png.stat().st_size

    _simulate_carving_tools(monkeypatch, polyglot, zip_offset=zip_offset)
    res_dir = tmp_path / "results"
    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=polyglot, result_dir=res_dir, mime="image/png")
    )

    assert not escape_marker.exists()
    assert not (tmp_path / "windows_escape.txt").exists()
    assert result.status == "found"
    assert result.meta["security"]["zip_slip_blocked"] == 4
    assert result.meta["security"]["symlink_blocked"] == 1
    assert any(p.endswith("nested/safe_note.txt") for p in result.files)
    # Every returned output resolves strictly inside result_dir/carving.
    carving_root = (res_dir / "carving").resolve()
    for rel in result.files:
        assert (res_dir / rel).resolve().is_relative_to(carving_root)


def test_sanitize_member_path_rejects_tar_traversal_and_symlinks(tmp_path: Path) -> None:
    with pytest.raises(carving_mod.UnsafeArchivePathError):
        sanitize_member_path("../escape.txt", tmp_path)
    with pytest.raises(carving_mod.UnsafeArchivePathError):
        sanitize_member_path("dir/../../escape.txt", tmp_path)
    with pytest.raises(carving_mod.UnsafeArchivePathError):
        sanitize_member_path("D:drive_escape.txt", tmp_path)

    # Crafted tar containing a symlink member plus traversal path.
    tar_path = tmp_path / "evil.tar"
    with tarfile.open(tar_path, "w") as tf:
        sym = tarfile.TarInfo("link_out")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)

        reg = tarfile.TarInfo("inside.txt")
        payload = b"ok"
        reg.size = len(payload)
        tf.addfile(reg, io.BytesIO(payload))

    sec = ExtractionSecurityState(
        max_bytes=1024 * 1024,
        max_single_bytes=512 * 1024,
        max_files=10,
        max_depth=2,
    )
    out = _extract_archive_recursive(
        tar_path,
        tmp_path / "out",
        "carving/extracted",
        sec,
        tool_label="tar",
        depth=1,
        origin_name="evil.tar",
    )
    assert sec.symlink_blocked == 1
    assert len(out) == 1 and out[0].rel_path.endswith("inside.txt")


def test_crafted_zip_bomb_byte_and_file_count_limits_neutralised(
    tmp_path: Path, monkeypatch
) -> None:
    # Shrink analyzer limits for fast, deterministic testing while keeping real DEFLATE bomb compression.
    monkeypatch.setattr(carving_mod, "DEFAULT_MAX_EXTRACTED_BYTES", 256 * 1024)
    monkeypatch.setattr(carving_mod, "DEFAULT_MAX_SINGLE_FILE_BYTES", 128 * 1024)

    # Highly compressible 4 MiB payload compresses into ~4 KB inside the PNG.
    bomb_zip = _make_zip_bytes([("huge_payload.bin", b"A" * (4 * 1024 * 1024), None)])
    host_png = _make_clean_png(tmp_path / "base.png")
    bomb_img = _build_polyglot_with_zip(host_png, bomb_zip, tmp_path / "bomb.png")
    _simulate_carving_tools(monkeypatch, bomb_img, zip_offset=host_png.stat().st_size)

    res_dir = tmp_path / "bomb_results"
    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=bomb_img, result_dir=res_dir, mime="image/png")
    )

    assert result.status == "found"
    assert result.meta["security"]["zip_bomb_blocked"] is True
    assert not any("huge_payload.bin" in f for f in result.files)
    assert not list(res_dir.rglob("huge_payload.bin"))
    assert result.meta["security"]["extracted_bytes"] <= 256 * 1024


def test_nested_archive_recursion_depth_bomb_stops_at_max_depth(tmp_path: Path) -> None:
    payload = b"deep_secret"
    # Build 5 nested zip layers: outer -> layer1 -> layer2 -> layer3 -> layer4 (exceeds max_depth=2).
    inner = _make_zip_bytes([("deepest.txt", payload, None)])
    for lvl in range(4, 0, -1):
        inner = _make_zip_bytes([(f"layer_{lvl}.zip", inner, None)])

    outer_zip = tmp_path / "nested_bomb.zip"
    outer_zip.write_bytes(inner)
    sec = ExtractionSecurityState(
        max_bytes=2 * 1024 * 1024,
        max_single_bytes=1 * 1024 * 1024,
        max_files=50,
        max_depth=2,
    )
    extracted = _extract_archive_recursive(
        outer_zip,
        tmp_path / "extract",
        "carving/extracted",
        sec,
        tool_label="zip",
        depth=1,
        origin_name="nested_bomb.zip",
    )

    assert sec.depth_limit_hit is True
    assert sec.zip_bomb_blocked is True
    assert not any(a.rel_path.endswith("deepest.txt") for a in extracted)


def test_file_count_bomb_caps_extracted_files(tmp_path: Path) -> None:
    many_entries = [(f"f_{i:03d}.txt", b"x", None) for i in range(40)]
    zip_path = tmp_path / "many.zip"
    zip_path.write_bytes(_make_zip_bytes(many_entries))

    sec = ExtractionSecurityState(
        max_bytes=1024 * 1024,
        max_single_bytes=64 * 1024,
        max_files=5,
        max_depth=3,
    )
    extracted = _extract_archive_recursive(
        zip_path,
        tmp_path / "out",
        "carving/extracted",
        sec,
        tool_label="zip",
        depth=1,
        origin_name="many.zip",
    )

    assert len(extracted) == 5
    assert sec.zip_bomb_blocked is True


def test_live_watchdog_aborts_fast_writer_without_killing_unrelated_process(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX process groups and inotify watchdog are Linux-specific")

    watch_dir = tmp_path / "foremost-live-abort"
    watch_dir.mkdir()
    shared_token = "unrelated-sibling-shared-token"

    # Unrelated sibling holding the same CLI token must never be terminated.
    sibling = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)", shared_token],
        start_new_session=True,
    )

    # Unthrottled fast-writing child simulating runaway extraction exceeding 256 KiB.
    writer_code = (
        "from pathlib import Path; "
        f"out = Path({str(watch_dir)!r}); "
        "chunk = b'Z' * 65536\n"
        "for i in range(500):\n"
        "    (out / f'dump_{i}.bin').write_bytes(chunk * 4)\n"
    )

    watchdog = _LiveQuotaWatchdog(
        watch_dir,
        max_bytes=256 * 1024,
        max_files=500,
        poll_interval=0.002,
    )
    watchdog.start()
    try:
        proc = run_tool(
            [sys.executable, "-c", writer_code, shared_token],
            cwd=tmp_path,
            timeout=5.0,
            on_spawn=watchdog.bind_pgid,
            cancel_event=watchdog.cancel_event,
        )
    finally:
        watchdog.stop()
        sibling_alive_after = sibling.poll() is None
        sibling.terminate()
        try:
            sibling.wait(timeout=3)
        except subprocess.TimeoutExpired:
            sibling.kill()
            sibling.wait(timeout=3)

    assert sibling_alive_after is True
    assert watchdog.abort_reason is not None
    assert "limit exceeded" in watchdog.abort_reason
    # Watchdog must abort cleanly well before the full 500 x 256 KiB (125 MiB) burst completes.
    total_written, _, _ = carving_mod._measure_dir_usage(watch_dir)
    assert total_written < 10 * 1024 * 1024
    assert proc.returncode != 0


def test_aggregate_write_limit_enforces_peak_disk_usage(tmp_path: Path) -> None:
    src = tmp_path / "payload.zip"
    # Two 220 KiB entries = 440 KiB uncompressed total.
    with zipfile.ZipFile(src, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("part1.bin", b"A" * (220 * 1024))
        zf.writestr("part2.bin", b"B" * (220 * 1024))

    max_budget = 300 * 1024
    stage_dir = tmp_path / "stage" / "zip_0"
    stage_dir.mkdir(parents=True)
    security = carving_mod.ExtractionSecurityState(
        max_bytes=max_budget,
        max_single_bytes=max_budget,
        max_files=10,
        max_depth=3,
    )

    artifacts = carving_mod._extract_archive_recursive(
        src,
        stage_dir,
        "carving/zip_0",
        security,
        tool_label="binwalk",
        depth=1,
        origin_name="payload.zip",
    )

    assert len(artifacts) <= 2
    assert security.zip_bomb_blocked is True
    assert security.peak_disk_bytes <= max_budget
    assert security.bytes_used <= max_budget
    disk_bytes, _, _ = carving_mod._measure_dir_usage(stage_dir)
    assert disk_bytes <= max_budget


def test_audit_txt_rejects_symlink_and_caps_oversized_reads(tmp_path: Path) -> None:
    foremost_dir = tmp_path / "foremost"
    foremost_dir.mkdir()

    # Case 1: symlink audit.txt pointing outside foremost_dir must be rejected.
    secret_file = tmp_path / "outside_secret.txt"
    secret_file.write_text("SECRET DATA\n", encoding="utf-8")
    audit_path = foremost_dir / "audit.txt"
    try:
        audit_path.symlink_to(secret_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks require elevated privileges on this filesystem")

    content, note = carving_mod._read_foremost_audit_bounded(foremost_dir)
    assert content is None
    assert note is not None and "symlink rejected" in note

    # Case 2: oversized audit.txt is bounded to max_bytes and flags truncation.
    audit_path.unlink()
    audit_path.write_bytes(b"X" * 2048)
    content, note = carving_mod._read_foremost_audit_bounded(foremost_dir, max_bytes=1024)
    assert content is not None
    assert len(content) == 1024
    assert note is not None and "truncated at 1,024-byte limit" in note

    # Case 3: valid audit.txt within limit succeeds without truncation note.
    audit_path.write_text("Foremost version 1.5.7\n0:\t00000000.png\t100 B\n", encoding="utf-8")
    content, note = carving_mod._read_foremost_audit_bounded(foremost_dir, max_bytes=1024)
    assert note is None
    assert content is not None and "Foremost version 1.5.7" in content


def test_atomic_publish_failure_preserves_existing_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analyzer = CarvingAnalyzer()
    final_dir = tmp_path / "carving"
    final_dir.mkdir()
    existing_file = final_dir / "keep.txt"
    existing_file.write_text("previous-results", encoding="utf-8")

    # Stage new results cleanly.
    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    staged_file = stage_dir / "new.bin"
    staged_file.write_bytes(b"NEW-PAYLOAD")
    entries = [
        carving_mod.CarvedArtifact(
            rel_path="carving/new.bin",
            tool="binwalk",
            size=11,
            sha256="0" * 64,
        )
    ]

    # Failure during staging copy into pending dir must leave existing results untouched.
    def _boom_copy(*args, **kwargs):
        raise OSError("simulated disk full during staging copy")

    monkeypatch.setattr(carving_mod.shutil, "copy2", _boom_copy)
    with pytest.raises(OSError, match="simulated disk full"):
        analyzer._publish_results(stage_dir, final_dir, entries)

    assert existing_file.exists()
    assert existing_file.read_text(encoding="utf-8") == "previous-results"
    assert not (final_dir / "new.bin").exists()
    monkeypatch.undo()

    # Failure when replacing pending dir into final dir must roll back existing results.
    real_replace = carving_mod.os.replace

    def _fail_second_replace(src: Path | str, dst: Path | str) -> None:
        if "pending-" in str(src):
            raise OSError("simulated atomic swap failure")
        real_replace(src, dst)

    monkeypatch.setattr(carving_mod.os, "replace", _fail_second_replace)
    with pytest.raises(OSError, match="simulated atomic swap failure"):
        analyzer._publish_results(stage_dir, final_dir, entries)

    assert existing_file.exists()
    assert existing_file.read_text(encoding="utf-8") == "previous-results"
    assert not (final_dir / "new.bin").exists()
    monkeypatch.undo()

    # Clean run atomically replaces existing results with the newly staged file.
    analyzer._publish_results(stage_dir, final_dir, entries)
    assert not existing_file.exists()
    assert (final_dir / "new.bin").read_bytes() == b"NEW-PAYLOAD"


def test_fast_exiting_tool_exceeding_quota_is_rejected_post_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ensure a fast writer is checked cleanly once post-exit without signaling stale PGIDs.
    class _DisabledInotify:
        def __init__(self, _root: Path) -> None:
            self.available = False
            self.fd = -1

        def sync_watches(self) -> None:
            pass

        def drain_events(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(carving_mod, "_InotifyTreeWatcher", _DisabledInotify)
    monkeypatch.setattr(carving_mod, "_WATCHDOG_POLL_INTERVAL", 5.0)

    terminated_pgids: list[int] = []
    real_terminate = carving_mod._terminate_process_group

    def _spy_terminate(pgid: int) -> None:
        terminated_pgids.append(pgid)
        real_terminate(pgid)

    monkeypatch.setattr(carving_mod, "_terminate_process_group", _spy_terminate)

    scan_calls = 0
    real_measure = carving_mod._measure_dir_usage

    def _spy_measure(root: Path) -> tuple[int, int, bool]:
        nonlocal scan_calls
        scan_calls += 1
        return real_measure(root)

    monkeypatch.setattr(carving_mod, "_measure_dir_usage", _spy_measure)

    # 1. Direct fast-exiting child via run_tool() + _LiveQuotaWatchdog.
    watch_dir = tmp_path / "fast_exit_watch"
    watch_dir.mkdir()
    fast_writer = (
        f"from pathlib import Path; "
        f"(Path({str(watch_dir)!r}) / 'burst.bin').write_bytes(b'X' * (300 * 1024))"
    )
    watchdog = _LiveQuotaWatchdog(
        watch_dir,
        max_bytes=128 * 1024,
        max_files=10,
        poll_interval=5.0,
    )
    watchdog.start()
    try:
        proc = run_tool(
            [sys.executable, "-c", fast_writer],
            cwd=tmp_path,
            timeout=5.0,
            on_spawn=watchdog.bind_pgid,
            on_exit=watchdog.mark_exited,
            cancel_event=watchdog.cancel_event,
        )
    finally:
        watchdog.stop()

    # stop() clears PGID and does not perform post-exit validation itself.
    assert proc.returncode == 0
    assert watchdog._pgid is None
    assert watchdog._exited is True
    assert scan_calls == 0

    # Post-exit validation runs a single scan, reuses its result, and never signals any PGID.
    assert watchdog.validate_final_usage() is True
    assert scan_calls == 1
    assert watchdog.validate_final_usage() is True
    assert scan_calls == 1
    assert terminated_pgids == []
    assert watchdog.abort_reason is not None
    assert "limit exceeded" in watchdog.abort_reason
    assert watchdog.peak_bytes >= 300 * 1024

    # 2. End-to-end CarvingAnalyzer.run() performs only a single final scan and rejects output.
    scan_calls = 0
    img = _make_clean_png(tmp_path / "fast_quota.png")
    res_dir = tmp_path / "results_fast_quota"

    def _fast_exiting_tools(argv: list[str], **_kw) -> RunResult:
        tool = Path(argv[0]).name
        if tool == "prlimit" and "--" in argv:
            argv = argv[argv.index("--") + 1 :]
            tool = Path(argv[0]).name
        if tool == "binwalk":
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        if tool == "foremost":
            out_dir = Path(argv[argv.index("-o") + 1])
            (out_dir / "zip").mkdir(parents=True, exist_ok=True)
            (out_dir / "zip" / "oversized.bin").write_bytes(b"B" * (300 * 1024))
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        raise AssertionError(f"Unexpected tool: {argv}")

    monkeypatch.setattr(carving_mod, "run_tool", _fast_exiting_tools)
    monkeypatch.setattr(carving_mod, "DEFAULT_MAX_EXTRACTED_BYTES", 128 * 1024)
    result = CarvingAnalyzer().run(AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png"))

    assert scan_calls == 1
    assert result.status == "found"
    assert result.files == []
    assert result.meta["security"]["live_quota_aborted"] is True
    assert result.meta["security"]["zip_bomb_blocked"] is True
    assert result.meta["security"]["peak_disk_bytes"] >= 300 * 1024
    assert not (res_dir / "carving").exists()


def test_zip_sample_discovery_includes_all_json_entries() -> None:
    names = {p.name for p in ZIP_SAMPLES}
    for expected in (
        "Taskmaster-afk.jpg",
        "sauravkrsingh19.png",
        "tejasv01.png",
        "SK-boolean.jpg",
        "VyomVyas4765.jpg",
        "riddhilahoti-12.png",
        "s4meer-dev.png",
    ):
        assert expected in names
    assert len(ZIP_SAMPLES) >= 7


def test_consecutive_appended_zips_both_extract_without_skipping(
    tmp_path: Path, monkeypatch
) -> None:
    host_png = _make_clean_png(tmp_path / "two_zips_host.png")
    zip1 = _make_zip_bytes([("alpha.txt", b"TARTARUS{first_zip_alpha}", None)])
    zip2 = _make_zip_bytes([("beta.txt", b"TARTARUS{second_zip_beta}", None)])
    off1 = host_png.stat().st_size
    off2 = off1 + len(zip1)

    polyglot = tmp_path / "consecutive_zips.png"
    polyglot.write_bytes(host_png.read_bytes() + zip1 + zip2)

    def _dual_zip_tools(argv: list[str], **_kw) -> RunResult:
        tool = Path(argv[0]).name
        if tool == "prlimit" and "--" in argv:
            argv = argv[argv.index("--") + 1 :]
            tool = Path(argv[0]).name
        if tool == "binwalk":
            stdout = (
                "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
                "--------------------------------------------------------------------------------\n"
                "0             0x0             PNG image, 32 x 32, 8-bit/color RGBA\n"
                f"{off1:<14}{hex(off1):<16}Zip archive data, at least v2.0 to extract, name: alpha.txt\n"
                f"{off2:<14}{hex(off2):<16}Zip archive data, at least v2.0 to extract, name: beta.txt\n"
            )
            return RunResult(returncode=0, stdout=stdout, stderr="", truncated=False, timed_out=False)
        if tool == "foremost":
            out_dir = Path(argv[argv.index("-o") + 1])
            (out_dir / "zip").mkdir(parents=True, exist_ok=True)
            # Foremost commonly carves from the first ZIP header to EOF, swallowing the second ZIP.
            (out_dir / "zip" / "00000001.zip").write_bytes(zip1 + zip2)
            (out_dir / "audit.txt").write_text(
                f"0:\t00000000.png\t1 KB\t0\t\n1:\t00000001.zip\t1 KB\t{off1}\t\n",
                encoding="utf-8",
            )
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        raise AssertionError(f"Unexpected CLI invocation: {argv}")

    monkeypatch.setattr(carving_mod, "run_tool", _dual_zip_tools)
    res_dir = tmp_path / "results_dual_zip"
    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=polyglot, result_dir=res_dir, mime="image/png")
    )

    assert result.status == "found"
    extracted_texts = [
        (res_dir / rel).read_text(encoding="utf-8", errors="replace")
        for rel in result.files
        if (res_dir / rel).is_file()
    ]
    assert any("TARTARUS{first_zip_alpha}" in t for t in extracted_texts)
    assert any("TARTARUS{second_zip_beta}" in t for t in extracted_texts)


def test_compression_ratio_bomb_blocked_within_byte_budget(tmp_path: Path) -> None:
    import gzip

    # Compress 512 KiB of zeroes (~600 bytes compressed => > 800:1 ratio, below 20 MiB cap).
    bomb_zip = tmp_path / "ratio_bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * (512 * 1024))

    sec_zip = ExtractionSecurityState(
        max_bytes=20 * 1024 * 1024,
        max_single_bytes=10 * 1024 * 1024,
        max_files=50,
        max_depth=3,
        max_ratio=100.0,
    )
    out_zip = tmp_path / "out_zip"
    arts_zip = _extract_archive_recursive(
        bomb_zip,
        out_zip,
        "carving/extracted",
        sec_zip,
        tool_label="zip",
        depth=1,
        origin_name="ratio_bomb.zip",
    )
    assert arts_zip == []
    assert sec_zip.zip_bomb_blocked is True
    assert any("compression ratio" in r for r in sec_zip.limit_reasons)
    assert not (out_zip / "zeros.bin").exists()

    # Same check for single-stream gzip ratio bomb.
    bomb_gz = tmp_path / "zeros.txt.gz"
    with gzip.open(bomb_gz, "wb") as gf:
        gf.write(b"\x00" * (512 * 1024))

    sec_gz = ExtractionSecurityState(
        max_bytes=20 * 1024 * 1024,
        max_single_bytes=10 * 1024 * 1024,
        max_files=50,
        max_depth=3,
        max_ratio=100.0,
    )
    out_gz = tmp_path / "out_gz"
    arts_gz = _extract_archive_recursive(
        bomb_gz,
        out_gz,
        "carving/extracted",
        sec_gz,
        tool_label="gz",
        depth=1,
        origin_name="zeros.txt.gz",
    )
    assert arts_gz == []
    assert sec_gz.zip_bomb_blocked is True
    assert any("compression ratio" in r for r in sec_gz.limit_reasons)
    assert not (out_gz / "zeros.txt").exists()


def test_zlib_stream_compression_ratio_bomb_is_blocked(tmp_path: Path, monkeypatch) -> None:
    import zlib

    host_png = _make_clean_png(tmp_path / "zlib_bomb_host.png")
    iend_end = host_png.stat().st_size
    compressed_zeros = zlib.compress(b"\x00" * (512 * 1024), level=9)
    polyglot = tmp_path / "zlib_bomb.png"
    polyglot.write_bytes(host_png.read_bytes() + compressed_zeros)

    def _zlib_tools(argv: list[str], **_kw) -> RunResult:
        tool = Path(argv[0]).name
        if tool == "binwalk":
            stdout = (
                "\nDECIMAL       HEXADECIMAL     DESCRIPTION\n"
                "--------------------------------------------------------------------------------\n"
                f"{iend_end:<14}{hex(iend_end):<16}Zlib compressed data, best compression\n"
            )
            return RunResult(returncode=0, stdout=stdout, stderr="", truncated=False, timed_out=False)
        return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)

    monkeypatch.setattr(carving_mod, "run_tool", _zlib_tools)
    res_dir = tmp_path / "results_zlib_bomb"
    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=polyglot, result_dir=res_dir, mime="image/png")
    )

    assert result.status == "found"
    assert result.files == []
    assert result.meta["security"]["zip_bomb_blocked"] is True
    assert any("compression ratio" in r for r in result.meta["security"]["limit_reasons"])


def test_entry_flood_archive_is_capped_before_exhaustion(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(carving_mod, "DEFAULT_MAX_ARCHIVE_SCAN_ENTRIES", 25)
    flood_zip = tmp_path / "flood.zip"
    with zipfile.ZipFile(flood_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(60):
            zf.writestr(f"dir_{i}/", b"")

    sec = ExtractionSecurityState(
        max_bytes=5 * 1024 * 1024,
        max_single_bytes=1024 * 1024,
        max_files=100,
        max_depth=3,
    )
    _extract_archive_recursive(
        flood_zip,
        tmp_path / "flood_out",
        "carving/extracted",
        sec,
        tool_label="zip",
        depth=1,
        origin_name="flood.zip",
    )
    assert sec.zip_bomb_blocked is True
    assert any("entry count exceeds" in r for r in sec.limit_reasons)


def test_noisy_scans_bound_output_and_meta_lists(tmp_path: Path, monkeypatch) -> None:
    img = _make_clean_png(tmp_path / "noisy.png")
    binwalk_lines = [
        "DECIMAL       HEXADECIMAL     DESCRIPTION",
        "--------------------------------------------------------------------------------",
    ] + [
        f"{i * 32:<14}{hex(i * 32):<16}Zlib compressed data, default compression {'A' * 60}"
        for i in range(500)
    ]
    audit_lines = [
        f"{i}:\t0000{i:04d}.txt\t1 KB\t{i * 64}\t" for i in range(300)
    ]

    def _noisy_tools(argv: list[str], **_kw) -> RunResult:
        tool = Path(argv[0]).name
        if tool == "prlimit" and "--" in argv:
            argv = argv[argv.index("--") + 1 :]
            tool = Path(argv[0]).name
        if tool == "binwalk":
            return RunResult(
                returncode=0,
                stdout="\n".join(binwalk_lines),
                stderr="",
                truncated=False,
                timed_out=False,
            )
        if tool == "foremost":
            out_dir = Path(argv[argv.index("-o") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "audit.txt").write_text("\n".join(audit_lines), encoding="utf-8")
            return RunResult(returncode=0, stdout="", stderr="", truncated=False, timed_out=False)
        raise AssertionError(f"Unexpected tool: {argv}")

    monkeypatch.setattr(carving_mod, "run_tool", _noisy_tools)
    res_dir = tmp_path / "results_noisy"
    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=res_dir, mime="image/png")
    )

    assert len(result.output) <= carving_mod.MAX_OUTPUT_CHARS
    assert len(result.meta["binwalk_signatures"]) == carving_mod.MAX_META_LIST_ITEMS
    assert result.meta["binwalk_signatures_total"] == 500
    assert result.meta["binwalk_signatures_truncated"] is True
    assert len(result.meta["foremost_audit"]) == carving_mod.MAX_META_LIST_ITEMS
    assert result.meta["foremost_audit_total"] == 300
    assert result.meta["foremost_audit_truncated"] is True


def test_invalid_path_and_timeout_handling(tmp_path: Path, monkeypatch) -> None:
    missing = CarvingAnalyzer().run(
        AnalyzerContext(file_path=tmp_path / "does_not_exist.png", result_dir=tmp_path, mime="image/png")
    )
    assert missing.status == "error"

    img = _make_clean_png(tmp_path / "timeout.png")
    monkeypatch.setattr(
        carving_mod,
        "run_tool",
        lambda *_a, **_kw: RunResult(returncode=None, stdout="", stderr="timeout", truncated=False, timed_out=True),
    )
    timed_out = CarvingAnalyzer().run(
        AnalyzerContext(file_path=img, result_dir=tmp_path / "res", mime="image/png")
    )
    assert timed_out.status == "timeout"


@pytest.mark.skipif(
    not (shutil.which("binwalk") and shutil.which("foremost")),
    reason="Real binwalk and foremost binaries not installed on host",
)
@pytest.mark.parametrize("sample_path", ZIP_SAMPLES, ids=lambda p: p.name)
def test_real_binaries_against_repository_samples(sample_path: Path, tmp_path: Path) -> None:
    meta_json = json.loads(sample_path.with_suffix(".json").read_text(encoding="utf-8"))
    expected_flag = meta_json["flag"]
    res_dir = tmp_path / f"real_{sample_path.stem}"
    mime = "image/jpeg" if sample_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"

    result = CarvingAnalyzer().run(
        AnalyzerContext(file_path=sample_path, result_dir=res_dir, mime=mime)
    )

    assert result.status == "found"
    assert len(result.meta["binwalk_signatures"]) >= 1
    flag_paths = [
        res_dir / p
        for p in result.files
        if (res_dir / p).is_file()
        and expected_flag in (res_dir / p).read_text(encoding="utf-8", errors="replace")
    ]
    assert flag_paths
