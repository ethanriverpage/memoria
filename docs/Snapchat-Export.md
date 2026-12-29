# Snapchat Export Guide

This guide covers processing Snapchat exports including Memories and Messages.

## Table of Contents

1. [Overview](#overview)
2. [Requesting Your Snapchat Data](#requesting-your-snapchat-data)
3. [Preparing Your Snapchat Export](#preparing-your-snapchat-export)
4. [Snapchat Memories](#snapchat-memories)
5. [Snapchat Messages](#snapchat-messages)
6. [Unmatched and Orphaned Media](#unmatched-and-orphaned-media)
7. [Ambiguous Overlay Matching](#ambiguous-overlay-matching)
8. [Overlay Embedding](#overlay-embedding)
9. [Processing Your Export](#processing-your-export)

## Overview

Snapchat provides data export through "My Data". Memoria can process:

- **Snapchat Memories**: Saved snaps and stories with overlay embedding support
- **Snapchat Messages**: Media from chat conversations

---

## Important Limitations

- Snapchat splits large exports into several ZIP files. Memoria needs all of them, in one folder. If it reports Memories that are not in the ZIP files, one may be missing.
- Snapchat's list of Memories can contain more than its ZIP files, even if you have all of them.
- A location is left out if several Memories are from the same second and Snapchat lists different locations for them.

---

## Requesting Your Snapchat Data

1. Sign in at [accounts.snapchat.com](https://accounts.snapchat.com) and open **My Data**, or use **Settings** > **My Data** in the app
2. Under **Select data to include**, turn on:
   - **Export your Memories** (for Memories)
   - **Export Chat Media** (for photos and videos from chats)
   - **Export JSON Files** (required for messages)
3. Choose a date range, or turn it off to include everything
4. Confirm your email address and submit the request

Don't use **Request Only Memories** if you also want your messages.

Snapchat aims to have the data ready within 7 days, though large exports can take longer. Download the ZIP on a computer, from the email or from **See exports**, soon after it's ready. See [Snapchat's instructions](https://help.snapchat.com/hc/en-us/articles/7012305371156-How-do-I-download-my-data-from-Snapchat) if the page looks different.

---

## Preparing Your Snapchat Export

1. Create a folder with this name, using your Snapchat username and the date of the export: `snapchat-username-YYYYMMDD/`
2. Put all ZIP files of the export into it, without unpacking them

```
snapchat-username-YYYYMMDD/
├── mydata~1234567890123.zip
├── mydata~1234567890123-2.zip
└── mydata~1234567890123-3.zip
```

That is all. Use a separate folder for every export and account.

Memoria never changes the ZIP files. While it processes them, it needs free space for the unpacked files in `PREPROCESSING_DIR`, in addition to the output. If you [add the messages to the viewer](Web-Runs#messages-and-contacts), which uses the same folder, it keeps an unpacked copy of the chat media in its data folder, as it goes on showing these files. "Delete all data" in the settings deletes that copy too.

The unpacked structures below work as well. If a folder has both, the unpacked files are used. If your browser unpacks downloads by itself, turn that off or download the files again: several unpacked ZIP files are not put together.

## Snapchat Memories

### Export Structure

Unpacked, Snapchat Memories have this structure:

```
snapchat-username-YYYYMMDD/
└── memories/
    ├── media/
    │   ├── photo.jpg
    │   ├── video.mp4
    │   └── ...
    ├── overlays/
    │   ├── overlay_123.png
    │   ├── overlay_456.png
    │   └── ...
    └── metadata.json
```

This is the structure that Memoria makes from Snapchat's ZIP files. You only need it if you arrange the files yourself.

### What Gets Processed

- Photos and videos from saved memories
- Overlays (text, drawings, stickers) are embedded directly into media
- Metadata including:
  - Capture timestamp
  - Memory type (snap, story)
  - Associated overlays
  - Download source (if re-saved from chat)

### Required Elements

For Memoria to detect a Snapchat Memories export, you must have:

- `media/` directory containing photos and videos
- `overlays/` directory (can be empty if you have no overlays)
- `metadata.json` file with memory information (must be an array of memory objects)

**Structure Flexibility**: These can be:

- Directly at the export root level, OR
- Inside a `memories/` subdirectory

Both structures are automatically detected and processed.

### Metadata Structure

The `metadata.json` file is an array of memory objects with the following structure:

```json
[
  {
    "date": "2023-01-15 10:30:45 UTC",
    "media_type": "PHOTO",
    "media_filename": "photo_12345.jpg",
    "overlay_filename": "overlay_12345.png"
  },
  {
    "date": "2023-02-20 14:22:10 UTC",
    "media_type": "VIDEO",
    "media_filename": "video_67890.mp4",
    "overlay_filename": "overlay_67890.png"
  }
]
```

**Note**: `overlay_filename`, `latitude` and `longitude` are optional. Memories without overlays will not have this field.

### Embedded Metadata

Memoria embeds comprehensive metadata into all processed Snapchat Memories files:

**For Images:**

- `DateTimeOriginal`, `CreateDate`, `ModifyDate`: Original capture timestamp
- `GPSLatitude`, `GPSLongitude`: Location data (when available)
- `ImageDescription`: Source information
- `IPTC:Caption-Abstract`: Source information (duplicate for compatibility)

**For Videos:**

- `creation_time`: Original capture timestamp
- GPS metadata (when available)
- `comment`: Source information (same as ImageDescription for images)
- `description`: Source information (same as ImageDescription for images)

**Example Description for Memories:**

```
Source: Snapchat/username/memories
```

This simple format identifies the source platform, account, and content type.

### Common Issues

**Missing overlays**: If a memory doesn't have an overlay, the base media is processed normally.

**Video overlays**: Embedding overlays in videos requires re-encoding, which may take time for large files.

**Resolution mismatches**: Rarely, overlay resolution may not match media - Memoria handles this by scaling appropriately.

## Snapchat Messages

### Export Structure

Unpacked, Snapchat messages have this structure:

```
snapchat-username-YYYYMMDD/
└── messages/
    ├── chat_media/
    │   ├── photo_media-id-123.jpg
    │   ├── video_media-id-456.mp4
    │   ├── overlay_uuid-abc.png
    │   └── ...
    └── json/
        ├── chat_history.json
        └── snap_history.json
```

The raw export contains media files with various naming patterns (media IDs, UUIDs, or hashes) in the `chat_media/` directory. Memoria's preprocessor automatically organizes these files and matches them with message metadata.

### What Gets Processed

- Photos and videos from chat conversations
- Media from both sent and received messages
- Metadata including:
  - Message timestamp
  - Conversation participants
  - Message type (snap, chat media)
  - Sender information

### Required Elements

- `json/` directory containing:
  - `chat_history.json`: Chat messages with metadata
  - `snap_history.json`: Snap-specific messages
- `chat_media/` directory next to `json/`, with all media files and overlays
- Can be in `messages/` subdirectory OR at root level

### Raw Export Format

The raw Snapchat export's `chat_history.json` contains message entries in a dictionary format where keys are conversation IDs and values are arrays of messages. Each message includes fields like:

- `Media Type`: Type of media (e.g., "PHOTO", "VIDEO", "MEDIA")
- `Media IDs`: Reference to media file(s) in chat_media directory
- `Created`: Timestamp when the message was sent
- `From`: Sender username
- `IsSender`: Boolean indicating if you sent it

**Note**: Memoria automatically preprocesses the raw export to organize files and create a cleaned metadata structure for processing. The raw chat_history.json format is complex and varies - the preprocessor handles all these variations automatically.

### Owner identity (`"me"`) and sender attribution

Snapchat’s raw export includes enough information to consistently identify when a message was authored by the export owner:

- `IsSender`: `true` when **you** (the export owner) sent the message
- `From`: sender username string (often the Snapchat username)

Memoria’s desired behavior is to normalize export-owner messages to `"me"` for consistent cross-processor attribution. When implemented, this should follow:

- If `IsSender` is `true`, treat sender as `"me"`
- Otherwise, treat sender as the `From` value

This isn't implemented yet. See `docs/bugs/snapchat-messages-me-attribution.md`.

### Embedded Metadata

Memoria embeds rich contextual metadata into all processed Snapchat Messages files:

**For Images:**

- `DateTimeOriginal`, `CreateDate`, `ModifyDate`: Message timestamp
- `ImageDescription`: Multi-line description with conversation context
- `IPTC:Caption-Abstract`: Same description (duplicate for compatibility)

**For Videos:**

- `creation_time`: Message timestamp
- `comment`: Multi-line description with conversation context (same as ImageDescription for images)
- `description`: Same description

**Example Description for Messages (DM):**

```
Source: Snapchat/username/messages
  - friend_username in "DM with friend_username": "Check this out!"
```

**Example Description for Messages (Group Chat):**

```
Source: Snapchat/username/messages
  - friend_username in "Weekend Trip Planning": "Here's the photo from yesterday"
```

**Example for Messages without content text:**

```
Source: Snapchat/username/messages
  - friend_username in "DM with friend_username"
```

**Example for Merged Messages:**

When the same media appears in multiple conversations, Memoria creates a single file with consolidated metadata listing all occurrences:

```
Source: Snapchat/username/messages
  - friend_username in "DM with friend_username": "Check this out!"
  - friend_username in "Family Group": "Sharing this here too"
```

This rich metadata makes it easy to search for and identify photos based on who sent them, which conversation they came from, and any accompanying text.

### Common Issues

**Expired snaps**: Snaps that weren't saved or have expired won't be in the export.

**Deleted users**: Messages from users who have deleted their accounts may show placeholder usernames in the metadata.

**Ambiguous overlay matching**: See the [Ambiguous Overlay Matching](#ambiguous-overlay-matching) section below for details on the `issues/needs_matching/` directory.

**Unmatched / orphaned failures**: See the [Unmatched and Orphaned Media](#unmatched-and-orphaned-media) section below for how Memoria handles media/metadata mismatches.

## Unmatched and Orphaned Media

**The Problem**: Snapchat's export sometimes contains media files in `chat_media/` that have no corresponding entry in `chat_history.json`, or vice versa (metadata references that point to missing files). This mismatch occurs when:

- Files were deleted from Snapchat after being sent but before export
- Media files use UUID/hash naming that couldn't be matched by timestamp
- Export glitches or incomplete downloads
- Messages were deleted but media files remained in the export

### How Memoria Handles This

Memoria distinguishes these related concepts:

- **Unmatched media**: media is still processable (it has a `source_path` and a derived timestamp) but is missing full conversation context. Memoria still produces an output file, but with a minimal description (no sender/conversation attribution).
- **Orphaned media**: media exists on disk but has no matching metadata entry. This is a matching failure and is tracked via `issues/failed-matching/media/`.
- **Orphaned metadata**: metadata references a missing file. This is tracked via `issues/failed-matching/metadata/`.

### Output Structure

```
Snapchat Messages/
└── username/
    └── messages/
        ├── ...processed files...
        └── issues/
        ├── failure-report.json   # Comprehensive failure tracking
        └── failed-matching/
            ├── media/            # Copy of orphaned media files
            └── metadata/         # References to missing files
```

The `failure-report.json` includes detailed statistics and context for each orphaned media file and orphaned metadata entry, helping you understand what couldn't be matched and why.

**Note**: Unmatched media is still processed (but with incomplete context). Orphaned matching failures are recorded under `issues/` for review.

## Ambiguous Overlay Matching

**The Problem**: Snapchat's export doesn't specify which overlay belongs to which media file. Memoria matches overlays to videos using **file modification timestamps**, but when a message contains multiple videos with multiple overlays at the same timestamp, it's impossible to determine the correct pairing programmatically.

**How Overlay Matching Works**:

Snapchat exports provide media files and overlay files (PNG images) separately, without explicit links between them. Memoria uses file modification timestamps to match them:

1. Read the modification timestamp from each media file (photo/video)
2. Read the modification timestamp from each overlay file (PNG)
3. Match overlays to media files based on timestamp proximity
4. If exactly 1 overlay matches 1 media file at a given timestamp, auto-match them
5. If multiple media files have multiple overlays at the same timestamp, flag as "ambiguous"

**Critical**: This matching relies on **filesystem modification timestamps** being preserved from the original Snapchat export. If these timestamps are modified during file operations (copy, move, etc.), the matching will fail completely because timestamps won't align.

**Example**: A message sent at 10:30:45 contains 2 videos and 2 overlays, all timestamped 10:30:45 - which overlay goes with which video?

### When This Happens

**Handled Automatically** (1:1 matching):

- 1 video + 1 overlay at same timestamp
- Videos without overlays
- Images (never have overlays in Snapchat)

**Requires Manual Review** (saved to `issues/needs_matching/`):

- 2+ videos with 2+ overlays at same timestamp
- Multiple overlays even with 1 video

**Note**: Ambiguous cases are relatively rare - most messages contain only 1 video or don't have overlays.

### Output Structure

Each ambiguous case gets a timestamped folder under the processed output:

```
Snapchat Messages/username/messages/issues/needs_matching/
└── 2023-01-15_10-30-45_UTC/
    ├── media/              # Videos from this message
    ├── overlays/           # Potential overlay matches
    └── match_info.json     # Message context and file details
```

The `match_info.json` file includes:

- Message metadata (conversation, sender, content, timestamp)
- List of media files with IDs and types
- List of overlay files with UUIDs
- Analysis hints (e.g., "2 videos, 2 overlays")

### Resolution

Open the run in the [web interface](Web-Runs#matching-snapchat-overlays) and click **Match Snapchat overlays**. It shows the videos of each message with the overlays to choose from. For output of the command line, start the site with [`--older-output`](Web-Runs#matching-snapchat-overlays).

A video with its overlay takes the place of the plain one that is already in the output. It is the same kind of file as for overlays that are matched automatically, so the video without overlay stays in it as the second track. The folder of the case is then deleted. Until you match them, these videos are in the output without an overlay.

## Overlay Embedding

**Special Feature**: Memoria automatically embeds Snapchat overlays (text, drawings, stickers) directly onto the base media for both Memories and Messages.

### Process for Snapchat Memories

Snapchat Memories uses a two-phase architecture:

**Phase 1: Preprocessing**

1. Load Snapchat's raw `metadata.json` (list of memory objects)
2. Scan `media/` and `overlays/` directories
3. Hash media files for within-export deduplication
4. Build standardized `metadata.json` with `source_path` entries
5. Store overlay associations from raw metadata (explicit links, unlike Messages)

**Phase 2: Processing**

1. Load preprocessed `metadata.json` with `source_path` references
2. For each media file, check if overlay is associated
3. Composite overlay onto media (images via PIL, videos via FFmpeg)
4. Embed EXIF metadata and update filesystem timestamps
5. Save result with original quality

### Process for Snapchat Messages

Messages don't have a metadata file linking overlays to media, so matching uses **file modification timestamps**:

1. **CRITICAL FIRST STEP**: Read and store filesystem modification timestamps from all media and overlay files BEFORE any file operations
2. Match overlay files to media files based on timestamp alignment
3. When exactly 1 overlay matches 1 media file at a timestamp, auto-apply the overlay
4. Load base media file and composite the matched overlay
5. Save result with original quality

**Why Timestamp Preservation Matters**:

If file modification timestamps are changed during processing (e.g., by copying files before reading timestamps), overlay matching breaks:

- Original state: `video.mp4` (modified: 2023-01-15 10:30:45), `overlay.png` (modified: 2023-01-15 10:30:45) → Match ✓
- After timestamp corruption: `video.mp4` (modified: 2024-11-22 15:00:00), `overlay.png` (modified: 2024-11-22 15:00:00) → Still match, but at wrong time
- Worse case: Files copied at different moments: `video.mp4` (modified: 2024-11-22 15:00:01), `overlay.png` (modified: 2024-11-22 15:00:05) → No match ✗

Memoria's preprocessor reads all timestamps BEFORE any file operations to prevent this.

**Result**: This preserves the complete "memory" or "snap" as it appeared in Snapchat, including all text, drawings, stickers, and decorations.

**Technical Details**:

- Overlays are PNG or WebP files with transparency (some may be wrapped in SCOF containers - see below)
- Composite operation preserves original media resolution
- Photos: Overlays are composited onto the image using PIL/Pillow
- Videos: Converted to multi-track MKV format with dual video tracks:
  - **Track 0 (default)**: Video with overlay embedded on every frame
  - **Track 1**: Original video without overlay
- Video rotation metadata is automatically detected and physically applied
- Output videos have correct orientation without rotation metadata flags

**Performance Considerations**:

- **Photos**: Fast (typically < 1 second per photo)
- **Videos**: Processing time depends on video length, resolution, and available hardware
- Videos with overlays require multi-pass encoding:
  1. Rotation correction (if needed)
  2. Overlay embedding
  3. Dual-track MKV creation
  4. Metadata embedding
- Hardware acceleration is automatically detected and used when available (NVIDIA NVENC, AMD AMF, Intel QSV)
- Software encoding (libx264/libx265) is used as fallback if hardware acceleration is unavailable

**Dual-Track Videos**:

Videos with embedded overlays are saved as multi-track MKV files. This format allows you to:

- View the default track with the overlay embedded
- Switch to the original video track without the overlay in compatible players

**Switching tracks in VLC Media Player:**

1. Open the video file
2. Go to: `Video` > `Video Track` > Select track
3. Choose Track 0 (with overlay) or Track 1 (original)

**Common Issues**:

**Missing overlays**: If a memory or message doesn't have an associated overlay file, the base media is processed normally without overlay embedding.

**Video overlay embedding fails**: If overlay embedding fails, Memoria automatically falls back to copying the original video file with its original extension.

**Hardware acceleration errors**: If hardware-accelerated encoding fails, Memoria automatically falls back to software encoding. Check the logs for details.

## Processing Your Export

### Single Snapchat Export

```bash
./memoria.py /path/to/snapchat-username-20251007 -o /path/to/output
```

Memoria will automatically:

1. Detect whether your export contains memories, messages, or both
2. Preprocess raw exports to organize files, hash for deduplication, and build standardized metadata
3. Process all media with overlay embedding and metadata writing
4. Organize output files by conversation or memory type

The processing is fully automatic - just point Memoria at your export directory.

### Output Structure

```
/path/to/output/
├── Snapchat Memories/
│   └── username/
│       └── memories/
│           ├── photo_with_overlay_001.jpg
│           ├── video_with_overlay_002.mkv    # Videos with overlays
│           ├── video_no_overlay_003.mp4      # Videos without overlays
│           └── ...
└── Snapchat Messages/
    └── username/
        └── messages/
            ├── conversation_1/
            │   ├── photo_001.jpg
            │   ├── video_002.mkv    # Video with overlay
            │   └── ...
            ├── conversation_2/
            │   └── ...
            └── issues/               # All issue artifacts
                ├── failure-report.json
                ├── failed-matching/
                │   ├── media/
                │   └── metadata/
                └── needs_matching/   # Ambiguous overlay-video matching cases
                    └── 2023-01-15_10-30-45_UTC/
                        ├── media/
                        ├── overlays/
                        └── match_info.json
```

**Note**: Videos with overlays are converted to MKV format with dual video tracks. Videos without overlays retain their original format.

### Multiple Snapchat Accounts

```
/path/to/exports/
├── snapchat-personal_user-20251007/
└── snapchat-old_account-20251007/
```

Process them all:

```bash
./memoria.py --originals /path/to/exports -o /path/to/output
```

### Immich Albums

When uploading to Immich, Snapchat content is organized as:

- **Memories**: `Snapchat/{username}/memories`
- **Messages**: `Snapchat/{username}/messages`

See [Immich Upload](Immich-Upload) for configuration options.

## Processing Performance

Use `--threads` to control parallelism:

```bash
# Process with 8 parallel threads
./memoria.py /path/to/snapchat-export -o /path/to/output --threads 8
```

For details on overlay embedding performance, see the [Overlay Embedding](#overlay-embedding) section.

## Tips

1. **Request Complete Data**: Turn on **Export your Memories**, **Export Chat Media** and **Export JSON Files** when you [request your data](#requesting-your-snapchat-data). All three are off by default.

2. **Overlay Quality**: Snapchat provides overlays at the resolution they were created, which generally matches the media resolution.

3. **Processing Time**:
   - Photos process quickly (< 1 second each)
   - Videos with overlays require multi-pass encoding and take significantly longer
   - Use `--threads` to parallelize processing across multiple CPU cores
   - Hardware acceleration (if available) speeds up video processing considerably

4. **Temporary Files**: Video overlay embedding creates temporary files during processing - these are automatically cleaned up after successful processing.

5. **Messages Preprocessing**: For message exports, Memoria automatically:
   - Matches media files to conversations based on Media IDs, UUIDs, or timestamps
   - Handles duplicate media (same file shared in multiple conversations)
   - Records **unmatched media** (processable but missing conversation context) and still emits output files with minimal context
   - Creates an `issues/needs_matching/` folder for ambiguous overlay-to-video matching cases
   - Generates a preprocessing log with details about any matching issues

6. **Multiple Exports**: If you request multiple Snapchat exports over time, each will be processed independently. Deduplication across exports is not currently implemented.

7. **Storage Space**: Ensure you have sufficient disk space:
   - Video processing requires temporary space roughly 2-3x the video size
   - MKV files with dual tracks are slightly larger than original videos
   - The output directory will contain all processed media files

8. **ZIP Files**: Snapchat's ZIP files are unpacked before the processing, which needs as much space again in `PREPROCESSING_DIR`.

## Troubleshooting

### "No overlays directory found" (Memories)

For Snapchat Memories, both `media/` and `overlays/` directories are required for detection, even if no overlays exist. Create an empty `overlays/` directory if you don't have any overlay files.

### Video overlay embedding fails

If video processing fails, check:

- **ffmpeg is installed**: Run `ffmpeg -version` to verify
- **Sufficient disk space**: Video processing needs 2-3x the video size in temporary space
- **Video file integrity**: Try playing the video in VLC to check if it's corrupted
- **Check logs**: Look for specific error messages in the console output or log files

Memoria automatically falls back to copying the original video file if overlay embedding fails, so processing will continue.

### Messages: Media files not matching to conversations

If you see many files without conversation attribution, you’re typically looking at **unmatched media** (processable, but missing conversation context).

- **`issues/failed-matching/media/`**: Orphaned media (matching failure: media exists on disk but no metadata match)
- **`issues/failure-report.json`**: Detailed report explaining why items couldn't be matched

Check the failure report for specific reasons:

- Files deleted from Snapchat after being sent but before export
- Media IDs in `chat_history.json` don't match actual filenames  
- Export glitches or incomplete data

See the [Unmatched and Orphaned Media](#unmatched-and-orphaned-media) section for detailed information.

### Messages: Ambiguous overlay matching

If you see an `issues/needs_matching/` folder in your output:

- This contains cases where multiple videos have multiple overlays at the same timestamp
- Choose the right overlays with **Match Snapchat overlays** in the web interface

See the [Ambiguous Overlay Matching](#ambiguous-overlay-matching) section for detailed information.

### Hardware acceleration errors

If you see hardware acceleration errors but processing continues:

- This is normal - Memoria automatically falls back to software encoding
- Software encoding is slower but produces identical quality
- To force software encoding from the start, you can modify encoder detection (advanced)

### EXIF metadata corruption

If you see messages about rebuilding EXIF structures:

- This is normal for some files exported from Snapchat
- Memoria automatically detects and rebuilds corrupted EXIF data
- The final files will have proper EXIF metadata embedded

## Related Documentation

- [Getting Started](Getting-Started) - Initial setup guide
- [Usage](Usage) - Detailed usage options
- [Immich Upload](Immich-Upload) - Immich upload configuration

---

## Technical Reference: Messages Schema

This section describes the message data schema for Snapchat Messages exports.

### Messages Location

```text
snapchat-username-YYYYMMDD/
└── messages/
    ├── json/
    │   ├── chat_history.json
    │   └── snap_history.json
    ├── chat_media/
    │   ├── 2019-02-12_b~EiQSFTM0SEdmSTFNRzBDdkhlelFQS1hLUhoAGgAyAXxIAlAEYAE.jpg
    │   ├── 2019-02-13_media~zip-38FDD84B-5891-4975-84BD-08763E785D32.mp4
    │   ├── 2019-02-13_overlay~zip-31FBA148-B00D-4E1D-A802-25249ADDF1A8.png
    │   └── ...
    ├── html/
    │   ├── chat_history.html
    │   └── snap_history.html
    └── index.html
```

### Schema: chat_history.json

The `chat_history.json` file is structured as a dictionary where **keys are conversation IDs** and **values are arrays of message objects**.

```json
{
  "conversation_id_1": [ ...messages... ],
  "conversation_id_2": [ ...messages... ]
}
```

### Message Object Fields

| Field | Type | Description | Example |
|-------|------|-------------|---------|
| `From` | string | Username of the message sender | `"friend_username"` |
| `Media Type` | string | Type of message content | `"TEXT"`, `"MEDIA"`, `"STICKER"` |
| `Created` | string | Timestamp when message was sent (UTC) | `"2024-04-20 01:29:22 UTC"` |
| `Conversation Title` | string or null | Name of the conversation (null for DMs) | `"Group Chat Name"` |
| `IsSender` | boolean | Whether the export user sent this message | `true` or `false` |
| `Content` | string or null | Text content of the message | `"Check this out!"` |
| `Media IDs` | string | References to media files (pipe-separated for multiple) | `"b~abc... \| b~def..."` |

### Media Type Values

| Type | Description |
|------|-------------|
| `TEXT` | Text-only message |
| `MEDIA` | Generic media attachment (most common for photos/videos) |
| `STICKER` | Sticker message |
| `SHARE` | Shared content |
| `STATUSERASEDMESSAGE` | System message indicating message was erased |
| `STATUSPARTICIPANTREMOVED` | System message for participant removal |

### Media File Naming Patterns

All media files have a `YYYY-MM-DD_` date prefix:

1. **Media IDs**: `2019-02-12_b~EiQSFTM0SEdmSTFNRzBD...jpg`
2. **Media from zip**: `2019-02-13_media~zip-UUID.mp4`
3. **Overlays**: `2019-02-13_overlay~zip-UUID.png`
4. **Thumbnails**: `2019-02-18_thumbnail~zip-UUID.jpg`

### Schema: snap_history.json

Has the same top-level structure but simpler message objects:

| Field | Type | Description |
|-------|------|-------------|
| `From` | string | Username of the sender |
| `Media Type` | string | `"IMAGE"` or `"VIDEO"` |
| `Created` | string | Timestamp (UTC) |
| `Conversation Title` | string or null | Conversation name |
| `IsSender` | boolean | Whether you sent this snap |

**Key differences from chat_history.json:**

- No `Media IDs` field
- No `Content` field
- Uses `IMAGE`/`VIDEO` instead of `MEDIA`

### Overlay Matching

Overlay files (PNG images with text/drawings/stickers) are stored separately with no explicit links to media files in the JSON. Memoria matches them using **file modification timestamps**.

**Critical:** Timestamps must be preserved from the original export for overlay matching to work correctly.

### SCOF Container Format

Some overlay files from Snapchat exports are wrapped in a proprietary binary container format called **SCOF** (Snapchat Overlay Format). These files have a `.png` or `.webp` extension but are not directly decodable as images because they start with a binary header instead of the expected image signature.

**How to identify SCOF files:**

- The file starts with bytes `14 00 00 00 53 43 4F 46` (where `53 43 4F 46` = ASCII "SCOF")
- Standard image decoders (PIL, ImageMagick) will fail with "cannot identify image file"
- The actual image payload (always PNG in observed samples) is embedded at **byte offset 136**

**SCOF header structure (136 bytes):**

| Offset | Size | Description |
|--------|------|-------------|
| 0x00 | 4 | Header size indicator (always `0x14` = 20) |
| 0x04 | 4 | Magic bytes: `SCOF` |
| 0x08 | 4 | Version/flags (observed: `0x00000A00`) |
| 0x0C-0x4F | varies | Container metadata (section table, offsets) |
| 0x50 | 4 | Image width (little-endian u32) |
| 0x54 | 4 | Image height (little-endian u32) |
| 0x58-0x87 | varies | Additional flags/padding |
| 0x88 (136) | - | **Start of embedded PNG payload** |

**What Memoria does:**

Memoria automatically detects SCOF-wrapped overlays and extracts the embedded PNG payload before compositing. No manual intervention is required.

**Prevalence:**

SCOF containers are relatively rare (observed in ~0.2% of overlay files in test exports). Most overlays are standard PNG or WebP files.

### Platform-Specific Notes

- **Multiple Media IDs**: A single message can reference multiple media files separated by ` | `
- **Overlay Matching**: Based on file modification timestamps (no explicit JSON links)
- **System Messages**: Messages with `Media Type` starting with `STATUS` are system-generated
- **Timestamp Format**: Already standardized as `YYYY-MM-DD HH:MM:SS UTC`
