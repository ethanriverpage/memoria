# Frequently Asked Questions

## General

### Does Memoria modify my original export files?

No. Memoria copies files and processes the copies. Your original export directory is never touched or modified in any way.

### Can I process the same export multiple times?

Yes. Files from the same originals are written again under the same names, and files from other exports stay. See [Several runs into one folder](Usage#several-runs-into-one-folder). If you only want to re-upload without reprocessing, use `--upload-only` mode.

### Why is processing so slow?

Large exports (10,000+ files) involve copying gigabytes of data and embedding metadata into each file using exiftool. This is inherently I/O and CPU intensive. Use `--threads N` to parallelize processing across multiple CPU cores for better performance.

### How do I know if processing is working?

Use `--verbose` to see detailed progress logs. Without verbose mode, Memoria prints summary statistics as it processes.

### Can I stop processing and resume later?

No, Memoria doesn't support resuming interrupted processing. If you stop mid-process, you'll need to start over. However, your original export is never modified, so you can safely retry.

### Do I need to use Immich?

No. Immich integration is optional. Use `--skip-upload` to process files without uploading. You can then manually import the processed files into any photo management system that reads EXIF metadata.

### What happens to files that fail processing?

Failed files are logged and skipped. Processing continues with remaining files. Check the logs (with `--verbose`) to see which files failed and why.

## Google Photos

### Where did my album folders go?

By design, album folders are flattened into a single directory per username. Album names are preserved in EXIF metadata (specifically in `ImageDescription` and `IPTC:Caption-Abstract` fields) and used to create Immich albums during upload.

This prevents massive duplication - Google Photos exports often contain the same photo in multiple albums, resulting in 30-60% duplicate files.

See: [Common Gotchas](Common-Gotchas#album-folders-are-not-preserved)

### Why are some of my photos missing?

They're not missing - they're deduplicated. When the same photo appears in multiple albums or conversations, Memoria keeps only one copy. Check the deduplication summary at the end of processing:

- "Media files copied" shows unique files processed
- "Deduplicated files (not copied)" shows duplicate instances skipped

Within-processor deduplication is built into the `PreprocessorBase` class and happens automatically during preprocessing. All metadata from duplicate occurrences is merged into the primary file.

See: [Deduplication](Deduplication)

### Can I disable deduplication?

No. Deduplication is a core design decision and cannot be disabled. Processing duplicates would waste disk space, processing time, and upload bandwidth with no practical benefit.

If you specifically need duplicate files preserved in separate album folders, Memoria is not the right tool for your use case.

### What are Live Photos and Motion Photos?

Live Photos (iOS) and Motion Photos (Android) are photos with a short video component. Google Photos exports these as separate files (`.jpg` + `.mp4`). Memoria processes both components and links them with matching sequence numbers.

### Some photos don't have JSON metadata files. What happens?

Memoria falls back to EXIF data already embedded in the file. Older uploads to Google Photos may not have companion JSON files, but most photos already contain EXIF data from the camera.

### Why does the JSON timestamp differ from EXIF data in my photos?

When there's a conflict, Memoria uses the JSON timestamp because it represents the "taken time" as recorded by Google Photos, which may have been manually corrected by the user.

## Google Chat

### How are group messages organized?

All chat media (both groups and direct messages) is organized into a single directory per username. The description in each file says which conversation it came from.

Example: `google-username-chat-20230115.jpg`

### Why are some group names different from what I see in the app?

If a group was renamed, Google exports use the most recent name. The original name at the time of the message is not preserved.

### Are deleted messages included?

No. Google's export only includes messages and media that still exist in your account. Deleted messages and their media are not included.

## Google Voice

### Where are my call recordings?

Google Voice exports typically only include media files from text conversations. Call recordings and voicemails are not usually included unless they were shared as messages.

### What are the phone number formats in filenames?

Filenames include the phone number as it appears in the export, typically in E.164 format (e.g., `+1234567890`).

## iMessage

### What's the difference between Mac and iPhone exports?

Both contain the same type of data (SQLite database + attachments), but the directory structure differs:

- **Mac**: `chat.db` at root with `Attachments/` directory
- **iPhone**: `SMS/sms.db` with `SMS/Attachments/` directory

Memoria automatically detects and handles both formats.

### How do I get contact names instead of phone numbers?

Export your contacts as a vCard file (`contacts.vcf`) and place it alongside your message exports. Memoria will parse the vCard and map phone numbers/emails to display names. The web interface uses it too, when it imports the export.

See: [iMessage Export](iMessage-Export#contacts-file)

### I moved my exports. Why are pictures missing in the web interface?

It shows them from the exports. Tell it where they are now with `memoria.py update-paths`.

See: [Moving exports](Web-Runs#moving-exports)

### Can I process multiple iMessage exports together?

Yes. Memoria supports cross-export consolidation for iMessage. When you process multiple exports together (using `--originals`), identical files are deduplicated across all exports while preserving metadata from each occurrence.

### What are Live Photos and how are they handled?

Live Photos combine a still image (HEIC) with a short video (MOV). iMessage stores these as separate files in the same directory. Memoria processes both components and marks the video with `[Live Photo Video]` in the metadata.

### Why are some messages showing "me" as the sender?

Memoria displays "me" for messages you sent in iMessage, Instagram, Snapchat, Discord and Google Voice. The iMessage database doesn't store your name. The device identifier (e.g., `mac`, `iphone14`) is used in filenames and album names instead.

### My iPhone backup is encrypted. Can Memoria process it?

No. Encrypted iPhone backups must be decrypted first using tools like iMazing, iPhone Backup Extractor, or open-source alternatives. After decryption, extract the SMS directory and Memoria can process it normally.

## Discord

### Why are only my sent messages included?

Discord's "Request My Data" export only includes messages sent by you. Received messages from other users are not included. This is a limitation of Discord's export system, not Memoria. The web interface can also read [whole chats from DiscordChatExporter](Discord-Export#both-sides-of-a-chat), which has its own risks.

### Why are some attachments missing or failed to download?

Discord CDN URLs may expire over time. If you wait too long after receiving your export, some attachment URLs may no longer be valid. Process your export promptly after downloading it to minimize expired URLs.

Additionally, attachments that were deleted from Discord before you requested your export will not be available.

### How long does preprocessing take?

Discord preprocessing involves downloading attachments from the internet, which can take time depending on:
- Number of attachments
- Your internet connection speed
- Discord CDN response times

Large exports with hundreds of attachments may take 30 minutes to several hours. Use `--threads N` to parallelize downloads and speed up the process.

### What happens to non-media attachments?

Non-media files (PDFs, archives, executables, etc.) are automatically skipped during preprocessing. Only media files (images, videos, audio) are downloaded and processed.

### Can I see which downloads failed?

Yes. Check the `preprocessing.log` file in the preprocessing output directory. It contains detailed information about each failed download, including the reason (expired URL, 404, network error, etc.).

### Why are some channel names "Unknown channel"?

If you left a server or a channel was deleted, Discord may not include full metadata in the export. These channels will appear as "Unknown channel" or "Unknown channel in {server_name}" in the metadata.

### Are server names included in filenames?

Server names are included in the metadata but not in filenames. Filenames use the channel name (e.g., `discord-username-general-20231015.jpg`). The full context including server name is available in the EXIF metadata description field.

## Instagram

### Some conversation media is missing. Why?

Instagram only includes media that hasn't expired. Photos and videos sent with "View Once" or that expired from temporary messages won't be in the export.

### How do I know which export format I have?

Instagram has changed export formats over time:

- **New format**: Contains `media/posts/YYYYMM/` directories
- **Messages**: Contains `your_instagram_activity/messages/inbox/`
- **Old format**: Photos/videos in root with UTC timestamps in filenames

Memoria automatically detects which format you have.

### Do I need to export in JSON or HTML format?

HTML. Memoria reads Instagram's messages, posts and account details from the HTML files, and doesn't detect a JSON export. If you already have a JSON export, request a new one in HTML.

This only applies to exports from Instagram itself. JSON files saved by Instaloader work fine.

### Are Instagram Stories included?

Only if they were saved to your archive. Regular 24-hour stories that disappeared are not included in Instagram's export.

### My old Instagram export has .json.xz files. What should I do?

Nothing. These are compressed metadata files saved by Instaloader, and Memoria reads them automatically.

## Snapchat

### Can Memoria automatically download my Snapchat memories?

No, you need to request and download the export yourself. But you can put Snapchat's ZIP files into a folder as they are. Memoria unpacks and sorts them.

See: [Snapchat Export](Snapchat-Export)

### Why are overlays embedded instead of kept separate?

Embedding overlays (text, drawings, stickers) into the media file ensures they're always displayed together and never get separated or lost. This creates a single, portable file that looks correct in any viewer.

### Do video overlays require re-encoding?

Yes. Embedding overlays in video files requires re-encoding with ffmpeg, which can take time for large videos. Image overlays are much faster.

### Some memories don't have overlays. Is this a problem?

No. Not all memories have overlays. Memoria processes the base media normally when no overlay is present.

### How does Snapchat overlay matching work?

Snapchat exports provide media files and overlay files (PNG images with text/drawings/stickers) separately without explicit links between them.

**For Snapchat Memories**: The export includes `metadata.json` which explicitly links each media file to its overlay file. Matching is straightforward.

**For Snapchat Messages**: No metadata links exist. Memoria matches overlays to media files by comparing **file modification timestamps**. If a video and overlay have the same timestamp, they're matched together.

**Why this matters**: File modification timestamps must be preserved from the original export. If timestamps are changed during processing, overlay matching fails and snaps lose their text/drawings/stickers.

**How Memoria handles it**: The preprocessor reads and stores ALL timestamps before any file operations, ensuring accurate matching even after files are copied.

### Why are some Snapchat messages in the "issues/needs_matching" folder?

When a message contains multiple videos with multiple overlays all at the same timestamp, Memoria can't automatically determine which overlay belongs to which video. These ambiguous cases are saved to `{output_dir}/issues/needs_matching/`. Click **Match Snapchat overlays** in the run in the [web interface](Web-Runs#matching-snapchat-overlays) to choose the right ones.

Each case folder contains:
- `media/` - the video files
- `overlays/` - the overlay images
- `match_info.json` - metadata explaining the ambiguity

For example: A message sent at 10:30:45 containing 2 videos and 2 overlays - all timestamped 10:30:45 - creates 4 possible pairings. Only somebody who looks at them can tell which ones are right.

This is relatively rare - most messages contain only 1 video or don't have overlays.

## Immich Integration

### Do I need to create albums in Immich first?

No. Memoria automatically creates albums during upload using the naming scheme:

- `Google/{username}/photos`
- `Google/{username}/chat`
- `iMessage/{device}`
- `Instagram/{username}/messages`
- `Snapchat/{username}/memories`
- etc.

### Can I customize album names?

Not currently. Album names are automatically generated based on platform, username, and content type.

### What if I want to upload to multiple Immich servers?

You'll need to run the upload process separately for each server. Use `--upload-only` mode with different `--immich-url` and `--immich-key` values.

### Does Immich detect duplicates?

Yes. Immich has its own deduplication system based on content hashing. If you upload the same file twice, Immich will recognize it as a duplicate.

### Why are uploads so slow in parallel mode?

This is intentional. When processing multiple exports in parallel (`--parallel`), uploads happen sequentially to prevent network saturation and reduce server load. Processing continues in parallel, but uploads queue up one export at a time.

See: [Immich Upload](Immich-Upload)

## Original Filename Tracking

### Can I find the original filename of a processed file?

Yes. The original source filename is embedded in the `XMP:PreservedFileName` metadata field. You can read it with:

```bash
exiftool -XMP:PreservedFileName your_file.jpg
```

For MKV files (Snapchat overlays), use:

```bash
ffprobe -show_entries format_tags=ORIGINAL_FILENAME your_file.mkv
```

### Why are original filenames preserved?

Files are renamed during processing to timestamp-based names for consistency and organization. However, original filenames often contain useful context (e.g., `IMG_1234.jpg`, `Screenshot_2023-01-15`) that helps trace files back to their source. This information is now embedded in metadata for future reference.

### Which formats support original filename embedding?

- **Supported**: JPEG, PNG, GIF, WebP, HEIC, HEIF, TIFF, DNG, AVIF, MP4, MOV, AVI, M4V, MKV
- **Not supported**: BMP, WebM (these formats have limited metadata capabilities)

## Timestamps and Dates

### Why are some of my photos dated to today instead of when they were taken?

This should not happen with Memoria's built-in processors. If you see this:

- Check if you're using a custom processor that might not handle timestamps correctly
- Verify the original export files had proper metadata or filesystem timestamps
- Report it as a bug if using official processors

Memoria's processors are specifically designed to read timestamps BEFORE any file operations to prevent this exact issue.

### What timestamp sources does Memoria use?

In order of preference:

1. Platform-specific JSON/metadata files (highest priority)
2. EXIF data already embedded in the file
3. Filesystem modification times (fallback for files lacking metadata)

All timestamps are extracted during preprocessing, before any file operations that could modify them.

### Can I adjust timestamps during processing?

No. Memoria preserves original timestamps exactly as they appear in the export. If you need to adjust timestamps:

- Use photo management software after processing
- Use exiftool directly to modify timestamps
- Or edit EXIF data in the output files after processing completes

## Performance

### How many threads should I use?

The default is `CPU cores - 1`, which works well for most cases. If you have fast storage (NVMe SSD) and large exports, you can experiment with higher values, but avoid over-subscribing your CPU.

See: [Parallel Processing](Parallel-Processing)

### Can I process multiple exports faster?

Yes. Use `--originals /path/to/exports --parallel` to process exports simultaneously. The process count is auto-calculated based on CPU cores and thread count. Override with `MEMORIA_PROCESSES=N` if needed.

Example for 16-core system:

- `--parallel --threads 4` (auto-sized, good)
- `MEMORIA_PROCESSES=2 --parallel --threads 7` (good)

### Processing is using too much RAM. What can I do?

Reduce parallelism:

- Lower `--threads` count
- Lower `MEMORIA_PROCESSES` count
- Process one export at a time (omit `--parallel`)

### My disk is slow. Will parallel processing help?

Probably not. Parallel processing is best for fast NVMe SSDs. On HDDs or network storage, parallel I/O can cause thrashing and actually slow things down. Use sequential processing with moderate `--threads`.

## Troubleshooting

### "exiftool is not installed"

Install exiftool for your platform:

- **macOS**: `brew install exiftool`
- **Linux**: `sudo apt-get install libimage-exiftool-perl`
- **Windows**: Download from <https://exiftool.org/>

### "ffmpeg not found"

Install ffmpeg:

- **macOS**: `brew install ffmpeg`
- **Linux**: `sudo apt-get install ffmpeg`
- **Windows**: Download from <https://ffmpeg.org/>

### "No processors matched input directory"

Possible causes:

- Directory structure doesn't match any supported platform format
- Export is incomplete or corrupted
- Directory naming doesn't follow conventions

Solutions:

- Run `./memoria.py --list-processors` to see available processors
- Check platform-specific guides for required directory structure
- Verify export was fully extracted

### Import errors when running memoria.py

Try installing in development mode:

```bash
pip install -e .
```

This makes the `common` module and processors properly available.

### Processing completed but output directory is empty

Check:

- Did processing actually succeed? Look for error messages
- Are you looking in the correct output directory?
- Did you use `--skip-upload` when you meant to process files?

### Immich upload fails with "unauthorized"

- Verify your API key is correct
- Ensure your Immich server is accessible from your machine

### "Too many open files" error

Increase system limits:

```bash
ulimit -n 4096
```

This is common when processing very large exports with high parallelism.

## Related Documentation

- [Common Gotchas](Common-Gotchas) - Important behaviors to know
- [Getting Started](Getting-Started) - Installation and setup
- [Usage](Usage) - Complete command-line reference
- Platform guides: [Google](Google-Export), [iMessage](iMessage-Export), [Discord](Discord-Export), [Instagram](Instagram-Export), [Snapchat](Snapchat-Export)
