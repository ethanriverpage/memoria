## Immich Upload Integration

This project can automatically upload processed output to Immich using the Immich CLI. Uploads are enabled by default; pass `--skip-upload` to disable.

### Requirements

- Immich CLI installed (`npm i -g @immich/cli`) or Docker variant
- Immich instance URL and API key

See the official documentation for CLI features and flags: [Immich CLI](https://docs.immich.app/features/command-line-interface/)

### Configuration

Values can come from, in order of precedence:

1. CLI flags
2. Environment variables
3. `.env` file (loaded from `./.env` or `--env-file` path)

The [web interface](Web-Runs#immich) can save the address, the key, the number of uploads at once and platform tags in its settings. What is set in the environment or `.env` wins. The command line doesn't use the saved settings, except for `memoria captions`.

Supported keys:

- `--immich-url` / `IMMICH_INSTANCE_URL`
- `--immich-key` / `IMMICH_API_KEY`
- `--immich-concurrency` / `IMMICH_UPLOAD_CONCURRENCY` (default 4)
- `IMMICH_SKIP_HASH` (boolean, default true) - Skip hash computation during upload
- `IMMICH_IGNORE_PATTERNS` (comma-separated glob patterns) - Folders/files to exclude from upload
- `--no-skip-uploaded` - Upload everything, also photos and videos that Immich already has ([more](#skip-what-immich-already-has))
- `UPLOAD_DATABASE_PATH` (default `~/.local/share/memoria/uploads.db`) - The list of uploads, to recognize what Immich already has
- `--immich-tag-platforms` / `--no-immich-tag-platforms` / `IMMICH_TAG_PLATFORMS` (boolean, default true when Immich enabled) - Apply platform tags to uploaded assets

Example `.env`:

```
IMMICH_INSTANCE_URL=http://immich.example.com:2283/api
IMMICH_API_KEY=YOUR_API_KEY
IMMICH_UPLOAD_CONCURRENCY=4
IMMICH_SKIP_HASH=true
IMMICH_IGNORE_PATTERNS=issues/**,**/*matching/**
IMMICH_TAG_PLATFORMS=true
```

### Default Ignore Patterns

By default, the following folders are automatically excluded from uploads:

- `issues/**` - Folders named "issues", at any level
- `**/*matching/**` - Folders ending with "matching" (e.g., "needs matching")

You can override these defaults by setting `IMMICH_IGNORE_PATTERNS` in your `.env` file or environment variables.

### Usage

Default (uploads enabled):

```bash
python3 memoria.py /path/to/export -o /path/to/output \
  --immich-url http://immich.local:2283/api --immich-key <KEY>
```

Using `.env` only:

```bash
python3 memoria.py /path/to/export -o /path/to/output
```

Skip uploading:

```bash
python3 memoria.py /path/to/export --skip-upload
```

### Album naming

Albums follow a `Platform/username[/service]` structure:

- Discord: `Discord/{USERNAME}`
- Google Chat: `Google/{USERNAME}/chat`
- Google Photos: `Google/{USERNAME}/photos`
- Google Voice: `Google/{USERNAME}/voice`
- iMessage: `iMessage/{device}` (extracted from directory name, e.g., `iMessage/mac`, `iMessage/iph13p`; includes iMazing-format exports)
- Instagram Messages: `Instagram/{USERNAME}/messages`
- Instagram Public Media: `Instagram/{USERNAME}/{service}` where service is one of: `posts`, `archived_posts`, `profile`, `stories`, `reels`, `other` (Instaloader format goes to `posts`)
- Snapchat Messages: `Snapchat/{USERNAME}/messages`
- Snapchat Memories: `Snapchat/{USERNAME}/memories`

Usernames are extracted from the export directory name using the `platform-username-YYYYMMDD` convention.

---

## Upload-Only Mode

Upload previously processed exports to Immich without re-processing.

### Usage

```bash
./memoria.py --upload-only <processed_output_dir>
```

#### Arguments

- `--upload-only <processed_output_dir>`: Path to processed output directory (required)

#### Requirements

- Valid Immich configuration (URL and API key)
- Processed output directory must exist with Platform/Username/Service structure
- Cannot be used with `--originals` or `--skip-upload`

### How It Works

1. Scans the processed output directory for Platform/Username/Service structure
2. Builds album names directly from the directory structure
3. Uploads each discovered target with the correct album name

### Examples

```bash
# Process with cross-processor dedup
./memoria.py instagram-johndoe-20251027 -o /path/to/output

# Later, upload using directory structure scanning
./memoria.py --upload-only /path/to/output

# The above scans the structure and finds:
#   /path/to/output/Instagram/johndoe/messages -> Instagram/johndoe/messages
#   /path/to/output/Instagram/johndoe/posts    -> Instagram/johndoe/posts
```

### Directory Structure

Upload-only mode expects a Platform/Username/Service directory structure:

```
processed_output/
  Google/
    johndoe/
      photos/     -> Album: Google/johndoe/photos
      chat/       -> Album: Google/johndoe/chat
  Instagram/
    janedoe/
      messages/   -> Album: Instagram/janedoe/messages
      posts/      -> Album: Instagram/janedoe/posts
  Discord/
    user123/      -> Album: Discord/user123
```

### Troubleshooting Upload-Only Mode

**"No Platform/Username/Service structure found"**

- Verify the processed output has the expected structure (Platform/username/service)
- Check that platform names are recognized: Google, Instagram, Snapchat, Discord, iMessage

**"Upload-only mode requires valid Immich configuration"**

- Set `IMMICH_INSTANCE_URL` and `IMMICH_API_KEY` in environment or `.env`
- Or provide `--immich-url` and `--immich-key` arguments

---

## Skip What Immich Already Has

Backups of the same phone or account overlap. memoria writes dates and descriptions into each copy of a photo, so the copies differ as files, and Immich would keep them all. So memoria remembers what was uploaded, and uploads each photo and video only once. Use `--no-skip-uploaded` to upload everything instead.

What is in Immich already is added to the album of this export and gets its platform tag. The file in Immich isn't replaced, but it gets what only the other copy knows:

- **Captions:** messages and sources that its description lacks are added at the end. Descriptions that memoria didn't write stay as they are. If you remove such a line in Immich, another upload of that copy adds it again.
- **The exact time:** some exports leave out the seconds. If Immich has 12:30:00 and the other copy says 12:30:41, Immich gets the seconds.

If Immich doesn't take these details, the upload still counts as complete, and memoria warns you.

| The photo or video | What happens |
|--------------------|--------------|
| is not in Immich | It is uploaded, and remembered once Immich confirms it |
| is in Immich | It isn't uploaded, but joins the album |
| is in the trash of Immich | It isn't uploaded or restored. For a Live Photo, this goes by the photo |
| was in Immich, but is gone | It is uploaded again |
| can't be looked up, because Immich doesn't answer | The upload of this album stops and counts as failed. Run it again later |

Uploads with `--no-skip-uploaded` aren't remembered.

### Uploads from before

Run this once for each processed output that you uploaded with `--no-skip-uploaded` or an older version of memoria, or for a folder that holds all of them:

```bash
./memoria.py --remember-uploaded /path/to/processed/output
```

It finds the files that Immich has by their checksum, including those in `issues` folders that you uploaded by hand. It changes nothing in Immich, and you can stop and repeat it.

### How files are recognized

Two photos are the same if every pixel is the same at full size, even if a service saved them again in another way. Other files are the same if their picture, film or sound data is exactly the same. Names, dates, places and descriptions don't count, and neither does a rotation that is only noted in the file. Pictures that merely look alike are never treated as the same.

- ExifTool 12.60 or newer reads the data. With an older version, photos and most videos are uploaded without being recognized or remembered, and memoria says so.
- Pixels are compared for JPEG, PNG and WebP. Animations, 16-bit PNGs, damaged photos and the photos of Live Photos are compared by their data.
- Each photo is decoded only once, and the result is remembered. The first upload of a large output takes longer because of this.
- GIFs are compared by their decoded frames.
- Other files, such as WebM, MKV and BMP, have to be the same file.

### The list of uploads

The list is in `~/.local/share/memoria/uploads.db`, or where `UPLOAD_DATABASE_PATH` says. It is separate for each Immich server and account. It holds hashes, Immich asset IDs, the server address, the account ID, times and the location of `captions.db`, but no names of photos, contacts, messages or keys. Keep it: without it, use `--remember-uploaded` again.

Only one upload runs at a time on a computer. Others wait for it. Two computers don't know of each other.

The API key needs permission to read the user, to read, upload and update assets, to read and create albums, to add assets to albums, and to read, create and assign tags. The Immich CLI also needs to read the server information and asset statistics. In Immich, these are `user.read`, `server.about`, `asset.statistics`, `asset.read`, `asset.upload`, `asset.update`, `album.read`, `album.create`, `albumAsset.create`, `tag.read`, `tag.create` and `tag.asset`.

---

## Clean Up Copies

This finds copies that are in Immich already, such as those from uploads before memoria recognized them:

```bash
./memoria.py --find-copies /path/to/processed/output
```

The path can also be a folder with several outputs, or one of their subfolders. memoria compares the files there that Immich has, shows how many extra copies there are, and changes nothing in Immich. To move them to the trash of Immich, repeat the command with the number that it showed:

```bash
./memoria.py --find-copies /path/to/processed/output --move-to-trash 120
```

If it finds another number by then, it moves nothing. The [web interface](Web-Runs#cleaning-up-copies) can do the same for the output of a run.

A copy is only moved if it shows [exactly the same](#how-files-are-recognized) and is from the same minute. The one that stays is the one with a place, camera details or the more exact time. Before the others are moved, it gets their albums, tags, captions and seconds, and memoria checks that Immich saved them.

These always stay:

- Copies from another minute.
- Live Photos.
- Favorites, and archived, stacked, edited or rated photos.
- Copies with a place, camera details, a rotation, colors or a description of your own that the other one lacks.

You can restore copies from the trash until Immich deletes them, after 30 days by default. The added captions, albums and tags stay. If the trash is turned off in Immich, memoria moves nothing. The key also needs permission to delete assets, which is `asset.delete`.

---

## Upload Queuing in Parallel Mode

When using `--parallel` with Immich uploads enabled, upload queuing automatically ensures:

- **Processing happens in parallel** - Multiple exports processed simultaneously
- **Uploads happen sequentially** - One export uploads at a time
- **Concurrent operation** - Uploads begin as soon as first export completes

This maximizes efficiency while preventing network saturation and maintaining upload reliability.

### Architecture

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Export 1   │     │  Export 2   │     │  Export 3   │
│  Processing │────▶│  Processing │────▶│  Processing │
└─────────────┘     └─────────────┘     └─────────────┘
      │                    │                    │
      ▼                    ▼                    ▼
┌───────────────────────────────────────────────────┐
│           Upload Queue (shared)                   │
└───────────────────────────────────────────────────┘
                      │
                      ▼
            ┌──────────────────┐
            │  Upload Worker   │
            │  (one at a time) │
            └──────────────────┘
```

### How to Use

Upload queuing is **automatically enabled** with `--parallel`:

```bash
./memoria.py --originals /path/to/exports \
  -o /output \
  --parallel \
  --immich-url http://localhost:2283 \
  --immich-key YOUR_API_KEY
```

### Benefits

1. **Prevents Network Saturation** - Consistent bandwidth usage
2. **Maintains Upload Reliability** - Fewer timeouts and connection errors
3. **Maximizes Efficiency** - Uploads overlap with processing
4. **Better Resource Management** - Minimal file handles

### Performance Impact

**Example:** 4 exports, each 10 min processing + 5 min upload

| Approach | Processing | Uploads | Total | Speedup |
|----------|-----------|---------|-------|---------|
| Sequential | 40 min | 20 min | 60 min | 1.0x |
| Parallel + queued | 10 min | 20 min | ~25 min | 2.4x |

### Adjusting Upload Concurrency

Control files uploaded simultaneously within each export:

```bash
./memoria.py --originals /exports -o /output \
  --parallel \
  --immich-concurrency 8  # More concurrent uploads per export
```

**Recommendation**: Keep between 4-8 for best balance.

### Balancing Processing and Uploads

If processing is faster than uploads:

```bash
# More parallel exports to keep queue fed
MEMORIA_PROCESSES=6 ./memoria.py --originals /exports -o /output \
  --parallel --threads 2
```

If uploads are faster than processing:

```bash
# Fewer parallel exports with more threads each
MEMORIA_PROCESSES=2 ./memoria.py --originals /exports -o /output \
  --parallel --threads 7
```

### Disabling Upload Queuing

Use sequential mode (without `--parallel`), or skip uploads entirely:

```bash
./memoria.py --originals /exports -o /output --skip-upload
```

---

## Platform Tagging

After uploading media to Immich, Memoria automatically applies platform tags to help organize and filter your media by source.

### Supported Platform Tags

| Platform | Color |
|----------|-------|
| Google | `#34A853` (green) |
| Instagram | `#C13584` (magenta) |
| Snapchat | `#FFFC00` (yellow) |
| Discord | `#5865F2` (blurple) |
| iMessage | `#0A84FF` (blue) |

### How It Works

1. After each successful upload, Memoria queries Immich for assets in the album
2. Local files are matched to Immich assets by filename and size
3. Platform tags are applied based on the source processor

### Cross-Processor Deduplication

When using cross-processor deduplication, a single output file may have originated from multiple platforms (primary + secondary sources). In this case, the uploaded asset receives tags for **all contributing platforms**.

For example, if a photo appears in both Google Photos and Instagram Messages:
- The deduplicated output file is uploaded once
- It receives both `Google` and `Instagram` tags

### Configuration

Platform tagging is enabled by default when Immich uploads are enabled.

**Disable tagging:**
```bash
./memoria.py /path/to/export -o /output --no-immich-tag-platforms
```

**Via environment variable:**
```bash
IMMICH_TAG_PLATFORMS=false ./memoria.py /path/to/export -o /output
```

### Creating Platform Tags

Tags are automatically created if they don't exist. To pre-create platform tags with colors before processing, use the standalone test tool:

```bash
python standalone/test_immich_api.py --test setup-platform-tags
```

---

## Contact Names in Captions

A caption names people the way the export did, which is often a phone number. If you have merged that number with a contact in the web interface, memoria can write the contact's name into the captions in Immich.

In the web interface, open **Settings > Captions**. **Preview** shows whose names would be written, with an example for each, and who was left alone. Then change them, or put the original captions back later. It goes on if you close the page or the site stops, and **Stop** keeps what was changed so far. This needs a password for the site, and doesn't work on Windows.

The command line does the same:

```bash
# Show what would change
memoria captions

# Do it
memoria captions --apply
```

So this caption:

```text
Source: iMessage/iph13p
  - +14045550123 in "DM with +14045550123"
```

becomes:

```text
Source: iMessage/iph13p
  - Jordan Blake in "DM with Jordan Blake"
```

It uses the contacts of `memoria serve`, so run it on the same computer, with the same `--data` folder if you set one. It needs `IMMICH_INSTANCE_URL` and `IMMICH_API_KEY`, unless Immich is connected in the settings of the web interface. The key must be allowed to read albums and to read and update assets.

- Only the sender and the name of the chat are replaced, never the message. Names of groups stay, and are not listed as people without a contact.
- Your own contact is never written into captions.
- Only the descriptions in Immich change. The files there, and memoria's output, keep their captions.
- Run it again after you merge, separate or rename contacts, and after uploads. It starts from the original captions every time.
- Uploading another copy of a photo, or moving copies to the trash, keeps the names. Messages that only the other copy has are added, with numbers until you run the command again.
- Uploads from another computer don't know the original captions, so they can add lines with numbers again. The command removes those the next time.
- A caption that you edited in Immich afterwards is left alone. Lines that you added at the end stay.

The command only prints counts. The captions before and after are in `caption-changes.txt` in the data folder, together with the people it could not match. Settings > Captions shows how the command is doing too. Only one can run at a time.

### How people are recognized

Phone numbers, email addresses and usernames belong to one contact, so they are replaced. Discord and Google Voice are not in the web interface, but phone numbers from Google Voice are found.

Some captions only have a name, such as those from Google Chat, or from iMessage if the export came with contacts. A name can belong to several people. With `--match-names`, it is replaced if exactly one contact on that platform has it. If nobody there has it, contacts from other platforms and address books count too, and punctuation in full names is ignored. memoria then remembers which account that was, so the caption follows it even if the contact is renamed later.

### Undoing it

```bash
memoria captions --undo --apply
```

This puts the original captions back. They are kept in `captions.db` in the data folder, so don't delete or move that file. Uploads need it too: the list of uploads remembers where it is.

## Related Documentation

- [Usage](Usage) - Command-line options
- [Parallel Processing](Parallel-Processing) - Parallel export processing

## Checking that everything arrived

```bash
./memoria.py --check-uploaded /path/to/processed/output
```

This looks up every file that an upload of the output would send, and changes nothing: not in Immich, not in the output and not in the list of uploads. The path can also be a folder with several outputs.

| Result | Meaning |
|--------|---------|
| found | Immich has the file, or it has the same photo or video from another backup. The hidden video of a Live Photo counts too |
| missing | Immich said that it doesn't have it. Upload the output again |
| in the trash | It is only in the trash of Immich, which deletes it after a while. Restore it there if you want to keep it |
| of a type that Immich doesn't take | It was never uploaded, such as some voice messages |
| couldn't be checked | The file can't be read |
| not in the album | It was found, but isn't in the album of its export |

- Files in `issues` and the other ignored folders are left out, as in uploads.
- If Immich doesn't answer, refuses the key or answers for only some files, memoria says that it couldn't check. It never calls those files missing.
- The exit code is 0 only if nothing is missing and everything could be checked. Files in the trash or outside the album don't change it.
- Add `-v` to list the missing files, or `--check-names FILE` to write their names to a JSON file.
- The key needs permission to read assets, albums and the user, and to upload, as Immich asks for that to compare checksums.
