# Failure Handling: Severity, Scope, and Policy

This document defines how Memoria classifies failures and what the system must do in response (log, track, move/copy files, and whether to stop processing).

## Goals

- Provide **consistent, predictable** behavior across all processors.
- Make failures **actionable**: every non-trivial failure should either be:
  - **tracked** (so it appears in `issues/`), or
  - **explicitly ignored** as an acceptable warning.
- Prevent **silent data corruption** by treating invariants as hard failures.

## Non-Goals

- Backwards compatibility for internal report formats or directory layouts (this is a batch reprocessor).
- Fixing problems automatically. The Issues tab of the web interface shows them.

## Severity Levels

Memoria uses four severity levels:

- **Warning**: A recoverable degradation for a specific media item or metadata field. Output is still produced. Processing continues.
- **Soft-fail**: A specific media item fails and must be **handled explicitly** (tracked and placed under `issues/`). Processing continues.
- **Hard-fail**: Indicates a **bug or violated invariant** within a single processor run. Processing must stop **for that processor** (for that export), but other processors/exports should continue.
- **Error**: A global failure where it is unsafe to continue. Processing must stop for **all** processors.

## Scope Levels (Where a failure applies)

Severity describes “how bad”; scope describes “what should stop”.

- **Media-level**: One output file/item.
- **Export-level**: The current export directory for the current processor.
- **Processor-level**: The processor’s run for the export (equivalent to “export-level processor invocation”).
- **Global**: Entire Memoria run (all exports/processors).

**Required mapping**:

- Warning → media-level (almost always)
- Soft-fail → media-level (sometimes export-level if no media can be processed but other exports can proceed)
- Hard-fail → processor-level (this processor invocation)
- Error → global

## Standard Handling Actions

### Logging

- **Warning**: `WARNING` log line (high-signal, limited volume); include a reason code and any identifying context.
- **Soft-fail**: `WARNING` or `ERROR` log line + FailureTracker entry.
- **Hard-fail**: `ERROR` log line + abort the processor invocation.
- **Error**: `CRITICAL` log line + abort entire run.

### Tracking & Output Layout (`issues/`)

Processors must use `FailureTracker` to record soft-fails and matching failures. Issues are written under the processor output directory:

- `issues/failed-matching/`
  - `media/`: orphaned media (file exists, no metadata match)
  - `metadata/`: orphaned metadata (metadata references missing file)
- `issues/failed-processing/` *(to be implemented consistently across processors)*
  - output files that were created/copied but failed during processing (EXIF/timestamps/validation/etc.)
  - originals that couldn't be copied to the output, if they can be read
- `issues/not-accounted-for/`
  - media files of the export that nothing else says anything about (see below)
- `issues/needs_matching/`
  - ambiguous matching cases materialized for human inspection (see `ProcessorBase.materialize_ambiguous_cases()`)
  - the web interface finishes them with `processors/snapchat_messages/matching.py`

Each export has its own report, `failure-report__<export>_<processor>_<hash>.json`, so that two exports of one account don't overwrite each other's. If an export has no failures anymore, its report from an earlier run is removed.

**Policy**:

- For **failed-matching**, we keep originals intact and **copy** evidence into `issues/failed-matching/`.
- For **failed-processing**, we must ensure failed outputs do not remain mixed with successful outputs; the preferred behavior is to **move** failed output files into `issues/failed-processing/`.

### Accounting for every file

After all processors of an export are done, memoria walks the whole export and compares it with what became of each file (`common/failures/accounting.py`). Every media file has exactly one outcome:

- **Processed**
- **Duplicate** of a file that was processed
- **Reported** in `issues/` with a reason
- **Left out on purpose**, which is counted for each reason, such as thumbnails and hidden files

Everything else is **not accounted for**. It is listed in `failure-report__check_<export>.json` and copied to `issues/not-accounted-for/`. If a folder can't be read or a processor failed, the check is incomplete, which is never shown as clean. After a failed processor the files are only listed, as it could be the whole export.

A new processor needs no code for this if it copies files with `copy_file()`. If it leaves out files on purpose, add a reason to the check instead of skipping them silently.

## Terminology: orphaned vs unmatched (matching concepts)

These terms are easy to mix up because they all come from the same underlying problem: the export contains **media files** and **metadata references**, and they don’t always line up.

### Orphaned media (matching failure)

- **Definition**: A **media file exists**, but there is **no matching metadata** entry for it.
- **Impact**: We generally lack authoritative context (timestamp/source attribution/conversation association), so any processing may be “best effort”.
- **How it’s recorded**: `FailureTracker.add_orphaned_media(...)`
- **Where it shows up**:
  - Evidence copy: `issues/failed-matching/media/`
  - Summary + context: `issues/failure-report__*.json`

### Orphaned metadata (matching failure)

- **Definition**: A **metadata entry exists**, but the **media file it references is missing**.
- **Impact**: There is nothing to process; this is evidence of an incomplete or inconsistent export.
- **How it’s recorded**: `FailureTracker.add_orphaned_metadata(...)`
- **Where it shows up**:
  - JSON entries: `issues/failed-matching/metadata/`
  - Summary + context: `issues/failure-report__*.json`

### Unmatched media (processable, but incomplete context)

This is **not** a FailureTracker category. It’s a field in preprocessed `metadata.json`.

- **Definition**: A media file that is **still processable** (it has `filename` + `source_path`), but is missing **full context** (e.g., not matched to a conversation/thread/sender, or only partially matched).
- **How it’s recorded**: `metadata.json` → top-level `unmatched_media` list (schema: `common/metadata/schema.py: UnmatchedMediaEntry`).
- **Why it exists**: Some processors choose to still emit outputs for these files (with limited metadata) so they remain accessible/searchable, rather than only filing them under `issues/`.

### Quick “who’s missing what?” checklist

- **Orphaned media**: file exists, metadata missing → FailureTracker → `issues/failed-matching/media/`
- **Orphaned metadata**: metadata exists, file missing → FailureTracker → `issues/failed-matching/metadata/`
- **Unmatched media**: file exists, processable, but context incomplete → `metadata.json: unmatched_media[]`

## Canonical Failure Conditions (Policy Decisions)

This section captures the required behavior for specific conditions.

Problems found while preprocessing are recorded in the preprocessing cache, which is deleted after the run. They are copied to `issues/` in the final output, with the report named `failure-report__preprocessing_<cache folder>.json`.

### 1) Missing timestamp because the media is orphaned (soft-fail)

- **Condition**: A media file exists but has no matching metadata (so no authoritative timestamp).
- **Severity**: Soft-fail (media-level).
- **Tracking**: `FailureTracker.add_orphaned_media(...)`
- **Placement**: `issues/failed-matching/media/` (copied evidence)
- **Notes**: This is a matching failure, not a processing failure.

### 2) Missing timestamp because EXIF timestamp update failed (soft-fail)

- **Condition**: We attempted to embed timestamps (EXIF/XMP) and it failed.
- **Severity**: Soft-fail (media-level).
- **Tracking**: `FailureTracker.add_processing_failure(...)` with a reason code like `timestamp_update_failed`.
- **Placement**: `issues/failed-processing/` (move failed output)

### 3) Filesystem timestamp update fails but EXIF succeeds (warning)

- **Condition**: EXIF embed succeeded, but updating filesystem mtime/atime failed (e.g., permissions).
- **Severity**: Warning (media-level).
- **Tracking**: No FailureTracker entry required (unless you want a separate “warning report”; currently out of scope).
- **Placement**: None; keep output in normal location.
- **Notes**: The file remains correct from a metadata perspective; the filesystem timestamp is a convenience.
  - If the filesystem timestamp update fails because the **output path does not exist**, that strongly suggests a path mismatch (e.g., extension correction/rename after the path was computed). Treat as a warning for the media item (since EXIF is canonical) but consider it a **bug to fix** in the processor pipeline ordering.

### 4) Export username must never be “unknown” (hard-fail)

- **Condition**: Any processor would produce output paths or embedded metadata containing `unknown` username due to failed detection/override.
- **Severity**: Hard-fail (processor-level).
- **Required behavior**:
  - Abort this processor invocation with a clear error (include detection source and input directory).
  - Other processors/exports continue.
- **Rationale**: Output paths and embedded source attribution must be correct and deterministic.

### 5) Generated filename date must match embedded EXIF date (hard-fail)

- **Condition**: The derived date in the filename (e.g., `...-YYYYMMDD...`) does not match the timestamp being embedded.
- **Severity**: Hard-fail (processor-level).
- **Required behavior**:
  - Abort processor invocation.
  - Emit diagnostic context: computed filename date, embedded timestamp, source timestamp, and the media item identity.
- **Rationale**: This indicates a logic bug and risks systemic mis-dating.

### 6) Unable to perform sender attribution for messaging platforms (warning)

- **Condition**: A message attachment cannot be attributed to a sender (missing sender field, unknown mapping, etc.).
- **Severity**: Warning (media-level).
- **Required behavior**:
  - Log a warning including the conversation/message identifier (non-PII) and attachment filename.
  - Continue processing; embed `null`/missing attribution fields rather than incorrect placeholders.

### 7) GPS coordinates must never be embedded as (0.0, 0.0) (hard-fail)

- **Condition**: A pipeline attempts to embed GPS coordinates where either:
  - `(lat, lon) == (0.0, 0.0)`, or
  - values are outside valid ranges (lat not in \([-90, 90]\), lon not in \([-180, 180]\)).
- **Severity**: Hard-fail (processor-level).
- **Required behavior**:
  - Abort processor invocation.
  - Log the offending item and its GPS source.
- **Rationale**: (0,0) is a common "unknown" sentinel and embedding it corrupts location data.

### 8) FilenameGenerator requires a valid, parseable timestamp (hard-fail)

- **Condition**: `FilenameGenerator.generate()` is called with a `None`, empty, or unparseable `timestamp_str`.
- **Severity**: Hard-fail (processor-level).
- **Required behavior**:
  - Raise `InvariantViolation` immediately.
  - Include the platform, username, and offending timestamp value in the error message.
  - Processors check first with `ProcessorBase.track_missing_timestamp()`, which records the file as orphaned media and skips it, so one bad date does not stop the whole export.
- **Rationale**: Output filenames encode the date (`YYYYMMDD`). A missing or unparseable timestamp indicates a bug in the processor - either the media item should have been filtered out earlier (orphaned/unmatched), or the timestamp extraction logic has a defect. Silently falling back to a placeholder date would produce incorrect filenames and embed wrong metadata.

### 9) A folder of the export can't be read (hard-fail)

- **Condition**: A folder can't be listed completely, such as without permission, on a disk with errors or on a network share that stops answering. Folders that scans skip don't matter, such as hidden ones.
- **Severity**: Hard-fail (processor-level).
- **Required behavior**:
  - `PreprocessorBase.run()` checks the whole export first, and logs each folder that can't be read.
  - The functions in `common/files/scanner.py` raise an `OSError` if a folder fails later. Don't use `Path.glob()`, `Path.rglob()` or `os.walk()` without `onerror` on exports, as they ignore errors.
- **Rationale**: The files in the folder would be missing from the output, and nothing would show that.

## Additional Failure Conditions Observed in Logs (Needs Policy)

These are real patterns from real runs that should be explicitly categorized:

### A) Export contains no media files

- **Observed pattern**: Preprocessing reports “No media files found”.
- **Policy**: **soft-fail (export-level)**.
  - Treat as an acceptable empty export unless we can prove otherwise.
  - Record a failure report under `issues/` (no files moved/copied because there are no media items).
  - Processing continues for other processors/exports, and the processor counts as successful. The same applies when every file is a duplicate of one kept from another export.
  - Exception: if Discord attachments exist but none could be downloaded, the processor fails.
  - Rationale: while this *may* indicate a detection/validation bug, it is safer (and more batch-friendly) to not assume that.

### B) Processor skips because directory is not preprocessed

- **Observed pattern**: “Directory not preprocessed, skipping …”.
- **Policy**: **warning**.
  - This is expected for some exports (notably Google Takeout), where service folder structure may exist even when there is no data for that service.
  - Continue processing without recording a FailureTracker entry.

### C) Metadata references missing source files

- **Observed pattern**: “Source file not found or not media”.
- **Proposed policy**:
  - If source file is missing: **soft-fail (media-level)** as a matching failure (orphaned metadata) and ensure it’s in `issues/failed-matching/metadata/`.
  - If file exists but is not a supported media type: **warning** or **soft-fail** depending on whether the file should have been filtered earlier.

### C.1) A file can't be copied to the output

- **Observed pattern**: "Failed to copy", or a source file that was there during preprocessing and is gone.
- **Policy**: **soft-fail (media-level)**, tracked with `FailureTracker.add_failed_copy(...)`.
  - If the export has an identical file, that one is used instead, and nothing is reported.
  - Otherwise the entry has the places of all copies, and the original is copied to `issues/failed-processing/` if it can be read.

### C.2) Media types that no processor supports

- **Observed pattern**: Files such as `.cr2`, `.3gp` and `.amr`, with or without details in the export.
- **Policy**: **soft-fail (media-level)** as orphaned media, with the reason "Unsupported file type". It is never reported as missing from the export.

### D) ExifTool reports "File format error" / probe failures ("moov atom not found")

- **Observed pattern**: ExifTool stderr contains "File format error"; FFprobe reports "moov atom not found".
- **Proposed policy**:
  - If EXIF embed is required for correctness (timestamps, attribution): **soft-fail (media-level)** → `issues/failed-processing/`.
  - If EXIF embed is optional for that format: **warning** with explicit "skipping EXIF for unsupported/corrupt file".

### D.0) Formats that ExifTool can't write

- **Files**: `.caf` (voice messages), `.wav`, `.aac`, `.mp3`, `.mkv`, `.avi`, `.webm` and `.bmp`, listed in `BannedFilesFilter.EXIFTOOL_WRITE_UNSUPPORTED_EXTENSIONS`.
- **Policy**: Not a failure. The file stays in the output without embedded details. Its date is in the file name and the modification time.

### D.1) Large video files: ExifTool cannot rewrite in-place

- **Observed pattern**: ExifTool stderr contains "atom is too large for rewriting" or "Can't yet handle sidx box".
- **Root cause**: ExifTool has inherent limitations when rewriting metadata in very large MP4/MOV containers (typically >250 MB).
- **Policy**: **automatic ffmpeg remux fallback**.
  - When ExifTool fails with these specific errors on MP4/MOV/M4V files, the system automatically retries metadata embedding via ffmpeg stream-copy remux.
  - FFmpeg writes container-level metadata (`creation_time`, `comment`, `description`, `location`) without re-encoding.
  - If ffmpeg remux succeeds: the file is treated as **success** (not moved to `issues/failed-processing/`).
  - If ffmpeg remux also fails: **soft-fail (media-level)** with reason `video_metadata_remux_failed` → `issues/failed-processing/`.
- **Metadata parity**: The ffmpeg fallback writes:
  - Timestamp as `creation_time` (ISO format)
  - Description as `comment` and `description` tags
  - GPS as ISO 6709 `location` tag (if present)
  - Note: `XMP:PreservedFileName` is not written via ffmpeg (ExifTool-specific XMP tag)
- **Affected processors**: Google Photos and Discord processors now require `ffmpeg` as a dependency for this fallback.

### E) Placeholder attachments (iMessage optimized/iCloud stubs)

- **Observed pattern**:
  - A file exists on disk (often `.mov`/`.mp4`) but is not a valid container (e.g., missing `ftyp` atom near the start),
    and probing fails with errors like “moov atom not found”.
- **Policy**: **soft-fail (media-level)** as a **matching failure** (treat the payload as missing).
  - Record via `FailureTracker.add_orphaned_metadata(...)` with reason `placeholder_attachment`.
  - Save an entry under `issues/failed-matching/metadata/` (include `source_path`, file size, and detection reason).
  - Do **not** emit a processed output file for placeholder attachments.
  - Rationale: the export contains a stub, not the actual media payload; attempting to “process” it produces junk output.

### F) EXIF batch skips non-existent files listed for writing

- **Observed pattern**: EXIF pipeline logs “Skipping N non-existent files in metadata batch”.
- **Policy**: **soft-fail (media-level)** for the impacted items.
  - The pipeline should not silently drop items that were expected to exist at write time.
  - Track these as processing failures (if the output should have existed) or matching failures (if the source is missing), depending on where the absence occurs.

### G) Overlay handling failures (Snapchat overlays)

Two distinct cases appear in logs:

- **Overlay file not found**
  - **Policy**: **warning (media-level)**.
  - Continue by producing the base media output (without overlay). Do not embed “fake” overlay data.

- **Overlay file exists but is unreadable/corrupt** (e.g., image decode failure)
  - **Policy**: **soft-fail (media-level)** by default.
  - Track the affected output as failed-processing (overlay could not be applied) and ensure the failed output is segregated under `issues/failed-processing/`.

### H) Hardware encoding fails and we fall back to software encoding

- **Observed pattern**: “Hardware encoding failed, retrying with software”.
- **Policy**: **warning (media-level)**.
  - Continue processing. This is a performance degradation, not a correctness failure.

### I) Upload failures (post-processing)

- **Observed pattern**: Upload fails (e.g., “Upload path does not exist”).
- **Policy**: **warning (export-level)** by default.
  - Processing output is still correct; upload is a downstream action.
  - Continue processing other exports/processors; include a clear summary that upload failed.

## Implementation Notes (How to enforce this)

### Entry Points

- **FailureTracker** (`common/failures/tracker.py`):
  - `add_orphaned_media()` - track orphaned media files for `issues/failed-matching/`
  - `add_orphaned_metadata()` - track orphaned metadata entries
  - `add_processing_failure()` - track failed outputs for `issues/failed-processing/`
  - `add_failed_copy()` - track originals that couldn't be copied to the output
  - `add_export_failure()` - track export-level failures (e.g., no media files)
  - `handle_failures(output_dir)` - copy orphaned media, move failed outputs, write report

- **Invariant validators** (`common/validation/invariants.py`):
  - `require_non_unknown_username()` - hard-fail if username is None or "unknown"
  - `validate_gps()` - hard-fail if GPS is (0.0, 0.0) or out of valid range

- **FilenameGenerator** (`common/files/naming.py`):
  - `generate()` raises `InvariantViolation` if timestamp is missing or unparseable

- **EXIF batch outcomes** (`common/media/exiftool.py`):
  - `BatchWriteOutcome` - structured result with successes and `ExifWriteFailure` list
  - `batch_read_existing_metadata()` - returns `BatchReadResult` with `missing_files` list
  - **FFmpeg remux fallback**: For large video files where ExifTool fails with "atom is too large" or "sidx box" errors, the module automatically retries via `_remux_video_with_metadata()` using ffmpeg stream copy

- **Overlay handling** (`common/media/overlay.py`):
  - Missing overlay: logs warning, returns True with base media (no overlay)
  - Corrupt overlay: raises `OverlayProcessingError` for soft-fail tracking

### Processor Integration

Every processor should:

- Initialize `FailureTracker` after loading metadata
- Track failures during preprocessing (failed-matching)
- Track failures during processing (failed-processing)
- Call `failure_tracker.handle_failures(output_dir)` at end of run

## Related Documentation

- [Logging](Logging) (log level guidelines)
- [Design Decisions](Design-Decisions) (timestamp correctness and ordering)
- Platform docs in `docs/` for export format expectations
