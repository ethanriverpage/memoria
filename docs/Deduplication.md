# Media Deduplication

## Overview

Several processors implement content-based deduplication to eliminate duplicate files when the same media is shared across multiple conversations, albums, or exports. Instead of copying the same file multiple times, each unique file is copied once and all references point to it.

## Deduplication Modes

Memoria supports two levels of deduplication:

| Mode | Scope | Configuration |
|------|-------|---------------|
| **Within-Processor** | Duplicates within a single platform | Always enabled |
| **Cross-Processor** | Duplicates across all platforms | `CROSS_PROCESSOR_DEDUP=true` |

**Within-processor deduplication** (documented below) handles duplicates within a single export - for example, the same photo appearing in multiple Google Photos albums or shared in multiple iMessage conversations.

**Cross-processor deduplication** identifies duplicates across different platforms - for example, a photo that exists in both your Google Photos and Instagram. See [Cross-Processor Deduplication](#cross-processor-deduplication) below for details.

## Supported Processors

- **Google Photos**: Deduplicates photos across albums
- **iMessage**: Deduplicates across conversations and exports
- **Discord**: Deduplicates attachments across channels and DMs
- **Instagram Messages**: Deduplicates media across conversations
- **Snapchat Messages**: Deduplicates media across conversations

---

## Implementation: PreprocessorBase

Within-processor deduplication is implemented via the `PreprocessorBase` class in `processors/preprocess_base.py`. All preprocessors that extend this base class automatically get:

- **Content-based hashing**: xxHash64 for fast, reliable duplicate detection
- **Hash caching**: File hashes are cached in SQLite for faster repeated processing
- **Context merging**: When duplicates are found, metadata from all occurrences is merged
- **Thread-safe operations**: Safe for parallel processing

### Key Methods

```python
from processors.preprocess_base import PreprocessorBase, CopyTask, CopyResult

class MyPreprocessor(PreprocessorBase):
    def process(self) -> bool:
        # Build copy tasks with context
        tasks = [
            CopyTask(
                source_path=file_path,
                dest_filename="output_name.jpg",
                context={"conversation": "Group Chat", "sender": "user"}
            )
            for file_path in media_files
        ]
        
        # Set context merger for handling duplicates
        self.set_context_merger(self._merge_message_context)
        
        # Hash with automatic deduplication (no file copying)
        results = self.hash_with_dedup(tasks)
        
        # Results map source_path -> HashResult with:
        # - source_path: original file location for direct processing
        # - dest_filename: unique filename for output
        # - content_hash: xxHash64 of file
        # - is_duplicate: True if this was a duplicate
        # - primary_source: source path of the primary file for this hash
```

### Context Merging

When duplicates are found, the context merger function combines metadata:

```python
def _merge_message_context(self, existing: Dict, new: Dict) -> None:
    """Merge metadata from duplicate into existing context."""
    # Accumulate messages list for multi-occurrence tracking
    if "messages" not in existing:
        existing["messages"] = []
    existing["messages"].append(new)
```

This ensures that when the same file appears in multiple conversations, all conversation contexts are preserved in the metadata.

---

## Google Photos

The Google Photos processor eliminates duplicate files when photos appear in multiple albums. Instead of copying the same file multiple times, it copies each unique file once and tracks which albums it belongs to.

## How It Works

### Content-Based Hashing

The preprocessor computes an xxHash64 for each media file:

- **xxHash64**: ~10GB/s hashing speed (20x faster than SHA256)
- **Collision probability**: Negligible for this use case

### Deduplication Process

1. When processing each album, compute a hash of the file's content
2. Check if this content hash already exists
3. If duplicate:
   - Skip the copy operation
   - Add the album name to the existing file's album list
4. If unique:
   - Copy the file to output
   - Track the hash for future duplicate detection

### Metadata Structure

Files are stored with album associations:

```json
{
  "media_files": [
    {
      "filename": "IMG_001.jpg",
      "albums": ["Vacation 2023", "Best Photos", "Summer Collection"],
      "timestamp": "2023-07-15T14:30:00Z",
      "latitude": 37.7749,
      "longitude": -122.4194
    }
  ]
}
```

Each file appears once with an array of all albums it belongs to.

## Performance

- **Thread-safe**: Uses locks for concurrent album processing
- **Memory efficient**: ~50 bytes per unique file
- **Fast**: Hashing overhead is negligible (~10GB/s)

## Expected Results

For a typical Google Photos export with duplicates across albums:

```text
PREPROCESSING STATISTICS
======================================================================
Total albums processed:                 123
Total media files found:             60,204
Media files copied:                  34,338
Deduplicated files (not copied):    25,866
======================================================================

DEDUPLICATION SUMMARY:
  Unique media files:                 34,338
  Duplicate instances avoided:        25,866
  Space savings: ~222GB
======================================================================
```

## Installation

Install the xxhash dependency:

```bash
pip install xxhash>=3.0.0
```

Or install all dependencies:

```bash
pip install -r requirements.txt
```

## Technical Details

### Filename Format

Generated filenames don't include album names:

- **Format**: `google-{user}-photos-{date}.ext`
- **Example**: `google-johndoe-photos-20230715.jpg`

### EXIF Metadata

ImageDescription field stores source information without album:

- **Format**: `Source: Google/{username}`
- **Example**: `Source: Google/johndoe`

### Live Photos

Live Photo pairs (image + video) are never split by cross-processor deduplication. Processors tag both halves with `live_photo_pair_keys`, and the deduplication service uses those keys as follows:

1. **Identical pairs**: One complete pair is kept, with both halves from the same source
2. **Identical still, only one source has the video**: The copy that has the video is kept
3. **Only one half matches**: Both halves of each pair are kept, even though one of them is a duplicate

Files kept under rule 3 are listed in the manifest under `live_photo_keep`.

---

## iMessage

The iMessage processor supports content-based deduplication using xxHash64, with cross-export consolidation:

- **Single export**: Deduplicates identical files sent to multiple conversations
- **Multiple exports**: Deduplicates across all exports when processed together
- **Metadata preservation**: All occurrences are tracked with `source_export` field

See [iMessage Export Guide](iMessage-Export#deduplication) for details.

---

## Discord

The Discord preprocessor implements deduplication during attachment downloads using the `PreprocessorBase.register_downloaded_file()` method. When the same file is shared across multiple channels or DMs, it is downloaded and stored only once.

### How It Works

1. Download attachment from Discord CDN
2. Call `register_downloaded_file()` which:
   - Computes xxHash64 of the downloaded file
   - Checks the hash registry for duplicates
   - If duplicate: deletes the file and merges metadata into the existing entry
   - If unique: registers the file and its metadata
3. Build final metadata with deduplicated file references

### Expected Results

```text
PREPROCESSING STATISTICS
======================================================================
Total channels processed:              45
Total attachments found:            1,234
Downloads successful:               1,200
Downloads failed:                      34
======================================================================

DEDUPLICATION SUMMARY:
  Unique media files:                 890
  Duplicate instances avoided:        310
======================================================================
```

### Metadata Structure

Duplicate files reference the same filename in the output:

```json
{
  "conversations": {
    "123456789": {
      "title": "general in My Server",
      "messages": [
        {
          "id": 111111111,
          "timestamp": "2024-01-15 10:30:00 UTC",
          "media_files": ["111111111_photo.jpg"]
        }
      ]
    },
    "987654321": {
      "title": "Direct Message with user",
      "messages": [
        {
          "id": 222222222,
          "timestamp": "2024-02-20 14:00:00 UTC",
          "media_files": ["111111111_photo.jpg"]
        }
      ]
    }
  }
}
```

Both messages reference the same file because they have identical content.

---

## Instagram Messages

The Instagram Messages preprocessor implements deduplication using `PreprocessorBase.hash_with_dedup()`. When the same image is shared across multiple conversations, it is hashed only once and processed once during the processing phase.

### How It Works

1. Build catalog of all media files in the export with conversation context
2. Create `CopyTask` objects for each file with metadata
3. Call `hash_with_dedup()` which:
   - Hashes all files in parallel using xxHash64
   - Groups files by content hash
   - Merges conversation metadata for duplicates
   - Records source_path for each unique file (no intermediate copying)

### Expected Results

```text
PREPROCESSING STATISTICS
======================================================================
Total conversations processed:         67
Total messages with media:            432
Total media files found:              456
Unique media files:                   312
======================================================================

DEDUPLICATION SUMMARY:
  Unique media files:                 312
  Duplicate instances avoided:        120
======================================================================
```

### Metadata Structure

Duplicate files reference the same filename:

```json
{
  "conversations": [
    {
      "conversation_id": "user1_12345",
      "conversation_title": "User One",
      "messages": [
        {
          "sender": "user1",
          "timestamp": "2024-01-15 10:30:00",
          "media_files": ["photo_123.jpg"]
        }
      ]
    },
    {
      "conversation_id": "user2_67890",
      "conversation_title": "User Two",
      "messages": [
        {
          "sender": "me",
          "timestamp": "2024-02-20 14:00:00",
          "media_files": ["photo_123.jpg"]
        }
      ]
    }
  ]
}
```

Both conversations reference the same file because the content is identical.

---

## Cross-Processor Deduplication

Cross-processor deduplication identifies and eliminates duplicate files across different platform exports. The same photo might exist in your Google Photos, Instagram stories, iMessage conversations, and Discord channels. This feature ensures each unique file is stored only once, with metadata merged from all sources.

### When to Use Cross-Processor Deduplication

This feature is ideal when:

- Processing exports from multiple platforms that may contain the same media
- You've shared the same photos across different services
- You want to consolidate media from multiple sources into a single library
- Storage space is a concern

### Quick Start

Enable cross-processor deduplication by setting the environment variable:

```bash
CROSS_PROCESSOR_DEDUP=true ./memoria.py --originals /path/to/exports -o /output
```

Or add to your `.env` file:

```bash
CROSS_PROCESSOR_DEDUP=true
```

### How It Works

When enabled, Memoria processes exports in four phases:

```
Phase 0: PREPROCESS
  - Run preprocessors to extract metadata from raw exports
  - Build metadata.json with file hashes for each export
  - Cache results in preprocessing_cache/ for repeated runs

Phase 1: CATALOG
  - Scan all preprocessed exports
  - Stream catalog entries (content hashes, perceptual hashes) to SQLite
  - Build unified catalog across all exports

Phase 2: DEDUP ANALYSIS (global barrier)
  - Group files by exact content hash
  - If enabled, check unmatched still images for perceptual similarity
  - Validate matches using metadata (GPS, timestamp, dimensions)
  - Select highest quality version as primary
  - Generate and save dedup_manifest.json

Phase 3: PROCESS
  - Process each export using the manifest
  - Primary files: copy and embed merged metadata
  - Secondary files: skip copying, record reference only
```

### Parallelism in Dedup Mode

When using `--parallel` with cross-processor deduplication:

| Phase | Parallelism | Control |
|-------|-------------|---------|
| Phase 0 (Preprocess) | Parallel across exports | `--parallel` / `MEMORIA_PARALLEL` |
| Phase 1 (Catalog) | Parallel across exports | `--parallel` / `MEMORIA_PARALLEL` |
| Phase 2 (Analysis) | Global barrier | `PARALLEL_DEDUP` (internal perceptual comparisons) |
| Phase 3 (Process) | Parallel across exports | `--parallel` / `MEMORIA_PARALLEL` |

- **Phase 2 is a barrier**: All Phase 1 cataloging must complete before analysis begins, and the manifest must be saved before Phase 3 starts.
- **`--parallel` controls Phases 0/1/3**: These phases use `ProcessPoolExecutor(max_workers=parallel_exports)` when multiple exports are being processed.
- **`PARALLEL_DEDUP` controls Phase 2 internals**: Perceptual hash comparisons within Phase 2 can be parallelized independently (default: `true`).

```bash
# Enable parallel dedup processing
CROSS_PROCESSOR_DEDUP=true ./memoria.py --originals /exports -o /output --parallel
```

### Duplicate Detection Strategy

The system uses a hybrid matching strategy:

1. **Exact Hash (xxHash64)**: Files with identical content have identical hashes
2. **Perceptual Hash** (optional, still images only): Catches re-encoded or slightly modified versions
3. **Metadata Validation**: Confirms matches using GPS, timestamp, and dimensions

### What Counts as a Duplicate

| Scenario | Duplicate? |
|----------|-----------|
| Exact same file shared on multiple platforms | Yes |
| Same photo re-encoded (HEIC to JPG) | Only with `DEDUP_USE_PERCEPTUAL=true` |
| Re-encoded or trimmed video, or animated GIF | No (exact matches only) |
| Photo with filter applied | No |
| Significantly cropped version | No |
| Screenshot containing the photo | No |

> **Fuzzy matching can drop images that aren't duplicates.** Images that look alike, such as two receipts with the same layout or two blank images, can match, and only one is written to the output. It is off by default. If you turn it on, keep your original exports and review `dedup_manifest.json`.

### Configuration

#### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `CROSS_PROCESSOR_DEDUP` | `false` | Enable cross-processor deduplication |
| `DEDUP_USE_PERCEPTUAL` | `false` | Fuzzy-match still images by perceptual hash (opt-in; see [What Counts as a Duplicate](#what-counts-as-a-duplicate)) |
| `DEDUP_PERCEPTUAL_THRESHOLD` | `0.92` | Similarity threshold (0.0-1.0) |
| `DEDUP_DATABASE_PATH` | `./dedup.db` | SQLite database for hash persistence |
| `DEDUP_DESC_MAX_PER_SOURCE` | `250` | Max chars per source in ImageDescription |
| `DEDUP_DESC_MAX_TOTAL` | `1500` | Max total chars for ImageDescription |

#### Validation Thresholds

| Variable | Default | Description |
|----------|---------|-------------|
| `DEDUP_GPS_DISTANCE` | `500` | Max GPS distance (meters) for duplicate validation |
| `DEDUP_ASPECT_RATIO` | `0.10` | Max aspect ratio difference (10%) |

### Supported Processors

| Processor | Cross-Processor Dedup |
|-----------|----------------------|
| Google Photos | Yes |
| iMessage | Yes |
| Discord | Yes |
| Instagram Messages | Yes |
| Instagram Public Media | Yes (includes Instaloader format) |
| Snapchat Memories | Yes |
| Snapchat Messages | Yes |
| Google Chat | Yes |
| Google Voice | Yes |

### Output Structure with Cross-Processor Deduplication

Output uses the `Platform/User/Service` structure:

```
/output/
├── Google/
│   └── username/
│       └── photos/
│           └── IMG_001.jpg      # Primary copy (highest quality)
├── Instagram/
│   └── username/
│       └── messages/
│           └── unique_to_ig.jpg # Only files unique to Instagram
├── iMessage/
│   └── device_id/
│       └── ...                  # iMessage files
└── dedup_manifest.json          # Global deduplication state
```

### Metadata Merging

When duplicates are found, metadata from all sources is merged:

| Field | Strategy |
|-------|----------|
| Timestamp | Earliest with timezone preference |
| GPS | First non-zero coordinates |
| Camera info | Most detailed |
| People tags | Union of all tags |
| Albums | All albums with source attribution |
| Provenance | All sources recorded |

### ImageDescription Format

The merged description uses a unified format that minimizes redundancy while preserving provenance from all sources.

#### Format Rules

| Scenario | Format |
|----------|--------|
| Primary source | `Source: Platform/username/service` |
| Primary context (message/conversation) | `- sender in "conversation": "content"` |
| Same source, secondary context (consolidating processors) | `+sender in "conversation": "content" (date)` |
| Same platform/username, different service | `+././service: context (date)` |
| Same platform, different username | `+./different_user/service: context (date)` |
| Different platform | `+Platform/username/service: context (date)` |

The `.` notation means "same as primary" for that path component, reducing visual noise.

#### Examples

**Different platforms** - full path required:

```text
Source: Google/johndoe/photos
+iMessage/iph13p: Jane in "Family Group": "Check out this photo!" (2024-01-15)
```

**Same platform/username, different service** - use `././service`:

```text
Source: Google/johndoe/photos
+././chat: Sam in "Work Team" (2024-01-15)
```

**Same platform, different username** - use `./username/service`:

```text
Source: Google/johndoe/photos
+./jane.doe/photos: (2024-01-15)
```

**Same source, multiple conversation contexts** - add message detail lines:

```text
Source: Instagram/johndoe/messages
  - alice in "Friends": "Look at this!"
  - bob in "Family": "Sharing this photo" (2024-01-20)
```

**iMessage consolidation** (multiple device exports treated as single source):

```text
Source: iMessage/iph13p
  - me in "Family Group"
+me in "Work Chat": "For the presentation" (2024-01-18)
```

iMessage performs cross-device consolidation, so different device "usernames" (iph13p, mac) are treated as a single logical source. Secondary entries use `+details` without repeating the source path.

When secondary entries have partial context (e.g., sender but no conversation), they are still recognized as duplicates if their non-empty fields match the primary. This handles cases where the same message appears in multiple device exports with varying metadata completeness.

**True duplicates** (same source, same message details) - no secondary line:

```text
Source: Google/johndoe/photos
```

**Messages in other exports** - the conversation has the same name as in descriptions of that platform. The text of the message is there too, except for Google Chat and Google Voice, whose descriptions never have it. If a photo was sent several times in one iMessage or Snapchat export, the line has the first of these messages.

Files from before this was added only have the sender, such as `+iMessage/mac: Jane`. If such a caption is in Immich, uploading a copy that was processed again completes the line, and doesn't add the same message a second time. Captions that `memoria captions` wrote contact names into keep the short line.

#### Deduplication Logic

Secondary sources are only shown when they provide unique information:

| Condition | Action |
|-----------|--------|
| Different platform | Show with full path |
| Same platform, different service | Show with `././service` |
| Same platform, different username | Show with `./username/service` |
| Same source, different conversation context | Add `- context` or `+context` line |
| Same source, same context | Skip (true duplicate) |

### Performance

| Operation | Speed |
|-----------|-------|
| xxHash64 | ~10 GB/s |
| dhash (image) | ~5-20 ms |
| ffmpeg frame extract | ~50-100 ms |

For 10,000 files (~100GB):

- Catalog phase: ~70 seconds
- Analysis phase: ~10-30 seconds

### Limitations

1. **Format Conversion**: HEIC to JPG conversions may not match (different content)
2. **Edited Photos**: Filters, crops, and edits create different files
3. **Re-encoded Videos**: Transcoded videos have different hashes
4. **Metadata Conflicts**: When sources disagree, earliest/most detailed wins

### Troubleshooting Cross-Processor Deduplication

**"No dedup-capable processors found"**

- Ensure exports are from supported platforms
- Check that export directories are detected correctly

**High false positive rate**

- Turn fuzzy matching off (`DEDUP_USE_PERCEPTUAL=false`) or raise `DEDUP_PERCEPTUAL_THRESHOLD` (e.g., 0.97)
- Increase validation thresholds for GPS/timestamp

**Missing duplicates**

- Enable fuzzy matching for still images: `DEDUP_USE_PERCEPTUAL=true`
- Lower threshold if files are similar but not identical

---

## Related Documentation

- [Google Export](Google-Export) - Google Photos export guide
- [iMessage Export](iMessage-Export) - iMessage export guide
- [Discord Export](Discord-Export) - Discord export guide
- [Instagram Export](Instagram-Export) - Instagram export guide
- [Usage](Usage) - Command-line options
