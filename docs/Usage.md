# Usage Guide

Complete reference for using Memoria to process social media exports.

## Quick Reference

| Task | Command |
|------|---------|
| Process single export | `./memoria.py /path/to/export` |
| Process with custom output | `./memoria.py /path/to/export -o /output` |
| Process multiple exports | `./memoria.py --originals /path/to/parent` |
| Process without upload | `./memoria.py /path/to/export --skip-upload` |
| Upload only (no processing) | `./memoria.py --upload-only /processed` |
| See available processors | `./memoria.py --list-processors` |
| Enable verbose logging | `./memoria.py /path/to/export --verbose` |
| Control thread count | `./memoria.py /path/to/export --threads 8` |
| Process exports in parallel | `./memoria.py --originals /exports --parallel` |
| Open the [web interface](Web-Runs) | `./memoria.py serve` |
| Start, list, follow and cancel [runs of the web interface](Web-Runs#on-the-command-line) | `./memoria.py runs` |
| Tell the web interface that exports were moved | `./memoria.py update-paths OLD NEW` |

## Table of Contents

1. [Basic Usage](#basic-usage)
2. [Command-Line Options](#command-line-options)
3. [Processing Modes](#processing-modes)
4. [Output Organization](#output-organization)
5. [Parallel Processing](#parallel-processing)
6. [Immich Integration](#immich-integration)
7. [Environment Variables](#environment-variables)
8. [Advanced Usage](#advanced-usage)

## Basic Usage

### Single Export

Process a single export directory:

```bash
./memoria.py /path/to/export
```

With custom output directory:

```bash
./memoria.py /path/to/export -o /path/to/output
```

### Multiple Exports

Process multiple exports from a parent directory:

```bash
./memoria.py --originals /path/to/all-exports -o /path/to/output
```

This will process all subdirectories in `/path/to/all-exports` that match supported formats.

## Command-Line Options

### Required Arguments

**Path to export** (positional argument):

```bash
./memoria.py /path/to/export
```

OR

**Multiple exports** (using `--originals`):

```bash
./memoria.py --originals /path/to/parent-directory
```

### Output Options

**`-o, --output PATH`**
Specify output directory for processed files. If not provided, output is created in `final_{platform}/` directories.

```bash
./memoria.py /path/to/export -o /path/to/output
```

### Processing Options

**`-v, --verbose`**
Enable verbose logging. Use `-v` for INFO level or `-vv` for DEBUG level with full details.

```bash
./memoria.py /path/to/export --verbose
```

See [Logging](Logging) for details.

**`-t, --threads N`**
Number of threads for within-export processing.

Default: auto-calculated based on mode (CPU count - 1 for single export, sqrt(CPU budget) for parallel mode).

```bash
./memoria.py /path/to/export --threads 8
```

**`--parallel`**
Enable parallel export processing when using `--originals`. Process count is auto-calculated based on CPU cores and thread count.

```bash
./memoria.py --originals /path/to/exports --parallel
```

Override process count via environment variable:

```bash
MEMORIA_PROCESSES=4 ./memoria.py --originals /path/to/exports --parallel
```

See [Parallel Processing](Parallel-Processing) for details.

**`--list-processors`**
List all available processors and exit.

```bash
./memoria.py --list-processors
```

**`--processor NAME`**
Run only the specified processor (case-insensitive). Use `--list-processors` to see available names.

```bash
./memoria.py /path/to/export --processor google_photos
```

**`--file-log-level LEVEL`**
Set the log file verbosity level. Choices: `debug`, `info`. Default: `debug`.

```bash
./memoria.py /path/to/export --file-log-level info
```

**`--data DIR`** and **`--no-record`**

If you use the [web interface](Web-Runs#runs-of-the-command-line) on this computer, it lists this run when it is over. `--data` says which data folder it uses, and `--no-record` leaves the run out.

**`--events-file PATH`**
Append what the run is doing to a file, as one JSON object per line, so that another program can follow it. See [Run Events](Run-Events).

```bash
./memoria.py /path/to/export --events-file events.jsonl
```

### Upload Options

**`--skip-upload`**
Process files but don't upload to Immich (even if configured).

```bash
./memoria.py /path/to/export --skip-upload
```

**`--upload-only PROCESSED_DIR`**
Skip processing and only upload previously processed files.

```bash
./memoria.py --upload-only /path/to/processed/output
```

See [Immich Upload](Immich-Upload#upload-only-mode) for details.

**`--no-skip-uploaded`**
Upload everything. By default, photos and videos that Immich already has aren't uploaded again, even if they came from another backup with other details. They join the album instead.

**`--remember-uploaded PROCESSED_DIR`**
Find out which files of processed output are in Immich already, so that later uploads recognize them. Uploads nothing.

See [Skip What Immich Already Has](Immich-Upload#skip-what-immich-already-has) for details.

**`--check-uploaded PROCESSED_DIR`**
Check that every file of processed output, or of a folder of them, is in Immich. Changes nothing. The exit code is 0 only if nothing is missing and everything could be checked. Add `-v` to list the missing files, or `--check-names FILE` to write the names of all files that are missing, couldn't be checked or are not in their album to a JSON file.

See [Checking That Everything Arrived](Immich-Upload#checking-that-everything-arrived) for details.

**`--find-copies PROCESSED_DIR`**
Count the extra copies that Immich has of the same photos and videos. Changes nothing in Immich, unless you add `--move-to-trash NUMBER` with the number it showed.

See [Clean Up Copies](Immich-Upload#clean-up-copies) for details.

**`--immich-url URL`**
Immich server URL (alternative to environment variable).

```bash
./memoria.py /path/to/export --immich-url https://immich.example.com
```

**`--immich-key KEY`**
Immich API key (alternative to environment variable).

```bash
./memoria.py /path/to/export --immich-key your_api_key_here
```

**`--immich-concurrency N`**
Number of concurrent uploads to Immich.

Default: 4

```bash
./memoria.py /path/to/export --immich-concurrency 8
```

## Processing Modes

### Auto-Detection Mode (Default)

Memoria automatically detects which processors match your export structure:

```bash
./memoria.py /path/to/export
```

The unified processor:

1. Scans the input directory
2. Identifies applicable processors based on directory structure
3. Runs all matching processors
4. Creates separate output directories for each processor

### List Available Processors

See which processors are available:

```bash
./memoria.py --list-processors
```

Output example:

```
Available processors:

  Google Voice                   (priority: 95)
  Discord                        (priority: 90)
  Instagram Messages             (priority: 88)
  Instagram Public Media         (priority: 87)
  Google Chat                    (priority: 86)
  Snapchat Memories              (priority: 70)
  Snapchat Messages              (priority: 69)
  Google Photos                  (priority: 60)
  iMessage                       (priority: 49)

Total: 9 processor(s)
```

Note: Instaloader format is handled by the Instagram Public Media processor.

### Upload-Only Mode

Process exports separately from uploading:

1. **First**: Process without uploading

```bash
./memoria.py /path/to/export -o /path/to/output --skip-upload
```

1. **Later**: Upload processed files

```bash
./memoria.py /path/to/export --upload-only /path/to/output
```

This is useful for:

- Processing on one machine, uploading from another
- Processing multiple exports before uploading
- Re-uploading after Immich configuration changes

## Output Organization

### Single Export Output

When processing a single export, Memoria organizes output using a `Platform/User/Service` structure:

```
/path/to/output/
├── Google/
│   └── user1/
│       ├── photos/           # Google Photos
│       ├── chat/             # Google Chat
│       └── voice/            # Google Voice
├── Instagram/
│   └── username/
│       ├── messages/         # Instagram Messages
│       └── posts/            # Instagram Public Media
├── Snapchat/
│   └── username/
│       ├── memories/         # Snapchat Memories
│       └── messages/         # Snapchat Messages
├── Discord/
│   └── username/             # Discord (no service subdirectory)
└── iMessage/
    └── device_id/            # iMessage (no service subdirectory)
```

Each processor creates its output under `Platform/User/` to organize by platform and account.

### Multiple Exports Output

When using `--originals`, the same structure is used. Multiple exports from the same platform and user will merge into the same output path:

```
/path/to/output/
├── Google/
│   ├── user1/
│   │   ├── photos/
│   │   └── chat/
│   └── user2/
│       └── photos/
├── Instagram/
│   └── username/
│       └── messages/
└── Snapchat/
    └── username/
        └── memories/
```

Exports from different platforms or users are kept separate.

### Several runs into one folder

Later runs can use the same output folder. They never replace a file that was made from a different original:

- A different photo with the same date gets the next free number, such as `_2`.
- The same photo with the same date keeps its name. It is written again, with the details from the latest run.

For this, each folder with media has a hidden file called `.memoria-sources.jsonl`. It holds the names of the files and hashes of their originals. Keep it with the output if you move the folder.

Folders from older versions don't have this file, so Memoria compares the media itself, which makes the first run slower. This needs ExifTool 12.60 or newer. Photos and videos with Snapchat overlays can't be recognized this way and are written a second time once.

Runs that add hashes to the names, such as several exports with `--originals`, don't recognize files from runs that don't, and the other way around.

### Processed Filenames

Files are renamed to include metadata:

Filenames are processor-specific but generally follow consistent patterns that include platform prefix, username, and timestamp information.

Examples:

```
google-john.doe-photos-20230115.jpg           # Google Photos
google-john.doe-chat-20230115.jpg             # Google Chat
discord-username-20231015.jpg                 # Discord
insta-username-msgs-20230220.jpg              # Instagram Messages
snap-username-memories-20230310.mp4           # Snapchat
imessage-mac-20220426.jpg                     # iMessage
```

## Parallel Processing

### Within-Export Parallelism

Control threads processing files within a single export:

```bash
./memoria.py /path/to/export --threads 8
```

Higher values = faster processing but more CPU/memory usage.

**Recommendations**:

- Default (auto): Good for most cases
- Lower (2-4): For systems with limited resources or during other tasks
- Higher (8-16): For powerful systems processing large exports

### Multi-Export Parallelism

Process multiple exports simultaneously:

```bash
./memoria.py --originals /path/to/exports --parallel
```

This enables parallel processing with an auto-calculated process count based on CPU cores and thread count.

**Environment Variables**:

- `MEMORIA_PROCESSES`: Override the auto-calculated process count
- `MEMORIA_THREADS`: Set default thread count (overridden by `--threads`)
- `MEMORIA_PARALLEL`: Enable parallel mode by default (`true`/`false`)

**Recommendations**:

- Sequential (default): Safest, lowest memory usage
- `--parallel`: Good balance for most systems (auto-sizes)
- `MEMORIA_PROCESSES=4`: Override for powerful systems with lots of RAM

When several exports are processed sequentially, filenames end with a short content hash, because exports of the same account share an output folder.

See [Parallel Processing](Parallel-Processing) for detailed guidance.

## Immich Integration

### Configuration

Configure Immich via environment variables in `.env`:

```bash
IMMICH_INSTANCE_URL=https://immich.example.com
IMMICH_API_KEY=your_api_key_here
IMMICH_UPLOAD_CONCURRENCY=4
IMMICH_IGNORE_PATTERNS=**/issues/**,**/needs matching/**
```

Or via command-line arguments:

```bash
./memoria.py /path/to/export \
  --immich-url https://immich.example.com \
  --immich-key your_api_key_here \
  --immich-concurrency 8
```

### Getting an Immich API Key

1. Log into your Immich instance
2. Go to **Account Settings** > **API Keys**
3. Click **New API Key**
4. Give it a name (e.g., "Memoria")
5. Copy the key and save it

### Album Organization

Uploads are automatically organized into albums using `Platform/username[/service]` format:

| Platform | Album Path |
|----------|-----------|
| Discord | `Discord/{username}` |
| Google Photos | `Google/{username}/photos` |
| Google Chat | `Google/{username}/chat` |
| Google Voice | `Google/{username}/voice` |
| iMessage | `iMessage/{device}` |
| Instagram Messages | `Instagram/{username}/messages` |
| Instagram Public Media | `Instagram/{username}/posts/{subfolder}` |
| Snapchat Memories | `Snapchat/{username}/memories` |
| Snapchat Messages | `Snapchat/{username}/messages` |

Note: Instaloader format content is processed as posts and goes to `Instagram/{username}/posts`.

### Ignore Patterns

Exclude certain files from upload using glob patterns:

```bash
IMMICH_IGNORE_PATTERNS=**/issues/**,**/needs matching/**,**/drafts/**
```

Default patterns:

- `**/issues/**`: Files in "issues" directories
- `**/needs matching/**`: Files needing manual review

See [Immich Upload](Immich-Upload) for details.

## Environment Variables

Create a `.env` file in the project root:

```bash
# Immich Configuration
IMMICH_INSTANCE_URL=https://immich.example.com
IMMICH_API_KEY=your_api_key_here
IMMICH_UPLOAD_CONCURRENCY=4
IMMICH_IGNORE_PATTERNS=**/issues/**,**/needs matching/**

# Processing Configuration
PREPROCESSING_DIR=../pre
DISABLE_PREPROCESSING_CLEANUP=0

# Cross-Processor Deduplication (optional)
CROSS_PROCESSOR_DEDUP=true
DEDUP_USE_PERCEPTUAL=false
```

### Available Variables

**Immich Configuration**

| Variable | Default | Description |
|----------|---------|-------------|
| `IMMICH_INSTANCE_URL` | - | Your Immich server URL |
| `IMMICH_API_KEY` | - | Your Immich API key |
| `IMMICH_UPLOAD_CONCURRENCY` | `4` | Number of concurrent uploads |
| `UPLOAD_DATABASE_PATH` | `~/.local/share/memoria/uploads.db` | List of uploads, to recognize what Immich already has |
| `IMMICH_IGNORE_PATTERNS` | `**/issues/**` | Comma-separated glob patterns to exclude |

**Processing Configuration**

| Variable | Default | Description |
|----------|---------|-------------|
| `PREPROCESSING_DIR` | `../pre` | Directory for preprocessing output |
| `DISABLE_PREPROCESSING_CLEANUP` | `false` | Set to `true` to preserve preprocessing output |
| `CONSOLIDATE_EXPORTS` | `true` | Consolidate multiple exports from the same platform before processing |

**Cross-Processor Deduplication**

Enable deduplication across different platform exports. See [Deduplication](Deduplication#cross-processor-deduplication) for details.

| Variable | Default | Description |
|----------|---------|-------------|
| `CROSS_PROCESSOR_DEDUP` | `false` | Enable cross-processor deduplication |
| `DEDUP_USE_PERCEPTUAL` | `false` | Fuzzy-match still images by perceptual hash (opt-in; see [What Counts as a Duplicate](Deduplication#what-counts-as-a-duplicate)) |
| `DEDUP_PERCEPTUAL_THRESHOLD` | `0.92` | Similarity threshold (0.0-1.0) |
| `DEDUP_DATABASE_PATH` | `./dedup.db` | SQLite database path |
| `DEDUP_DESC_MAX_PER_SOURCE` | `250` | Max chars per source in ImageDescription |
| `DEDUP_DESC_MAX_TOTAL` | `1500` | Max total chars for ImageDescription |
| `DEDUP_MSG_TRUNCATE` | `200` | Message content truncation length |
| `DEDUP_GPS_DISTANCE` | `500` | Max GPS distance (meters) for validation |
| `DEDUP_ASPECT_RATIO` | `0.10` | Max aspect ratio difference |

## Advanced Usage

### Debugging

Enable verbose logging and preserve temporary files:

```bash
DISABLE_PREPROCESSING_CLEANUP=1 ./memoria.py /path/to/export --verbose
```

This creates:

- Detailed log file in `logs/` directory
- Preserves temporary preprocessing data
- Shows DEBUG-level console output

### Custom Temporary Directory

Use a different location for preprocessing output:

```bash
PREPROCESSING_DIR=/mnt/fast-storage/pre ./memoria.py /path/to/export
```

Useful for:

- Using faster storage (SSD) for temp files
- Separating temp data from main storage
- Systems with limited space on default temp location

### Processing Specific Subdirectories

If you have a mixed export structure, you can process specific subdirectories:

```bash
# Process only Google Photos from a full Google Takeout
./memoria.py /path/to/google-export/Google\ Photos -o /path/to/output
```

### Batch Processing Script

Process multiple exports with different settings:

```bash
#!/bin/bash

# Process each export with custom settings
./memoria.py /exports/google-user1-20250526 -o /output --threads 8
./memoria.py /exports/instagram-user2-20251007 -o /output --threads 4
./memoria.py /exports/snapchat-user3-20251007 -o /output --threads 6

# Upload all at once
./memoria.py /exports --upload-only /output
```

### Dry Run (Checking What Would Be Processed)

Use `--list-processors` with verbose mode to see detection:

```bash
./memoria.py /path/to/export --list-processors --verbose
```

While there's no formal dry-run mode, you can:

1. Process with `--skip-upload` first
2. Review the output
3. Delete and reprocess if needed

## Performance Tips

1. **Threads**: Start with default (auto), increase if CPU usage is low
2. **Preprocessing Directory**: Use SSD storage for `PREPROCESSING_DIR` if available
3. **Upload Concurrency**: Increase for faster uploads if network can handle it
4. **Parallel Mode**: Use `--parallel` if you have sufficient RAM (2-4 GB per export)
5. **Disk Space**: Ensure 2x the export size is available for temporary files

## Common Workflows

### First-Time Processing

```bash
# 1. List processors to verify detection
./memoria.py /path/to/export --list-processors

# 2. Process with verbose logging
./memoria.py /path/to/export -o /output --verbose

# 3. Review output and logs
ls -R /output
cat logs/memoria_*.log
```

### Batch Processing Multiple Accounts

```bash
# Process all exports in parallel (auto-sized)
./memoria.py --originals /all-exports -o /output --parallel
```

### Separate Processing and Uploading

```bash
# Process everything first
./memoria.py --originals /exports -o /output --skip-upload

# Review and organize output
# ...

# Upload when ready
./memoria.py /exports --upload-only /output
```

## Related Documentation

- [Getting Started](Getting-Started) - Initial setup guide
- [Logging](Logging) - Logging configuration and verbose mode
- [Parallel Processing](Parallel-Processing) - Parallel processing guide
- [Immich Upload](Immich-Upload) - Immich upload configuration, upload-only mode, and upload queuing
- [Deduplication](Deduplication) - Within-processor and cross-processor deduplication
- [Google Export](Google-Export) - Google-specific guide
- [iMessage Export](iMessage-Export) - iMessage-specific guide
- [Discord Export](Discord-Export) - Discord-specific guide
- [Instagram Export](Instagram-Export) - Instagram-specific guide
- [Snapchat Export](Snapchat-Export) - Snapchat-specific guide
