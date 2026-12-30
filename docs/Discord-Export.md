# Discord Export Guide

This guide covers processing Discord data exports, including downloading attachments and embedding metadata.

## Table of Contents

1. [Overview](#overview)
2. [Downloading Your Discord Data](#downloading-your-discord-data)
3. [Both Sides of a Chat](#both-sides-of-a-chat)
4. [Export Structure](#export-structure)
5. [Processing Your Export](#processing-your-export)
6. [Embedded Metadata](#embedded-metadata)
7. [Attachment Downloads](#attachment-downloads)
8. [Troubleshooting](#troubleshooting)

## Overview

Memoria can process Discord data exports obtained via Discord's "Request My Data" feature, and [whole chats from DiscordChatExporter](#both-sides-of-a-chat). The processor:

- Downloads media attachments from Discord CDN URLs, or takes the files that DiscordChatExporter downloaded
- Extracts message context (channel, server, timestamp)
- Embeds metadata directly into files
- Organizes by channel and conversation type

---

## Important Notes

> **Sent Messages Only:**
>
> Discord exports only include messages **sent by you**. Received messages from other users are NOT included in the export. This is a limitation of Discord's export system, not Memoria. For photos that others sent, see [Both Sides of a Chat](#both-sides-of-a-chat).

> **Attachment URLs May Expire:**
>
> Discord CDN URLs may expire over time. Download your export and process it promptly after receiving it. If URLs have expired, those attachments cannot be downloaded.

> **Preprocessing Required:**
>
> Discord exports require a preprocessing step to download attachments from CDN URLs. This happens automatically during processing, but may take time depending on the number of attachments and your internet connection speed.

---

## Downloading Your Discord Data

### Step 1: Request Your Export

1. Open Discord (app or web)
2. Go to **User Settings** (gear icon)
3. Open **Data & Privacy**
4. Under **Request your data**, click **Request Data**
5. Select what to include:
   - **Messages** (required for media extraction)
   - **Servers** (optional, for server context)
6. Click **Request My Data**

Your account needs a verified email address. See [Discord's instructions](https://support.discord.com/hc/en-us/articles/360004027692-Requesting-a-Copy-of-your-Data) if the menus look different.

### Step 2: Wait for Export

- Discord will email you when your data package is ready
- This can take up to 30 days, and you can't make another request until it's done
- The download link in the email works for 30 days

### Step 3: Download and Extract

1. Download the ZIP file from the email link
2. Extract the archive to a directory
3. Rename following Memoria's naming convention:

```
discord-username-YYYYMMDD/
```

Example:

```
discord-johndoe-20251215/
```

**Note**: Use your Discord username (not display name) and the date you downloaded the export.

[The web interface](Web-Runs#what-the-viewer-shows) imports messages from the same folder. Only those that you sent, as the export has no others, and without their attachments, as it has only links to them.

---

## Both Sides of a Chat

Memoria also reads the JSON files of [DiscordChatExporter](https://github.com/Tyrrrz/DiscordChatExporter), a separate tool that saves whole chats, with what others wrote and sent. [The web interface](Web-Runs#what-the-viewer-shows) shows the messages, and `memoria.py` and runs process the photos, videos and audio files.

> **This can cost you your account:**
>
> Discord [forbids](https://support.discord.com/hc/en-us/articles/115002192352-Automated-User-Accounts-Self-Bots) using the tool with the token of your own account, and can close accounts for it. A bot is allowed, but can only read servers that it was added to, not your direct messages. The token gives full access to your account, so never share it. Memoria doesn't need it.

1. Export the chats with **JSON** as the format. Turn on **Download assets** (`--media`) to get photos and other files too. Otherwise there are only links. The web interface shows these attachments as missing, and processing skips them.
2. Put everything into one folder, including the folders with a name that ends in `_Files`:

```
discord-username-YYYYMMDD/
├── Direct Messages - Blake [123].json
├── Direct Messages - Blake [123].json_Files/
└── Club - general [456].json
```

3. Use your Discord username (not display name) in the name of the folder. The files don't say whose they are, so this is how your own messages are recognized.
4. Add the export on the site, or process the folder [like any other](#processing-your-export).

In the web interface:

- Chats in several parts, and later exports of the same chat, are put together. Nothing is added twice.
- It works with a data package from Discord as well. Photos that the package only had links to are shown once an export has the files. Messages that are already there keep the text of the package.
- Reactions are shown at the time of the message, as the files don't have their own.
- What a message replies to isn't shown.

When processing:

- The description has the username of who sent a file, or "me" if it was you.
- Links are never opened. The log says how many attachments were skipped because they are only links.
- The folder can have a data package from Discord as well. Attachments that DiscordChatExporter downloaded are not downloaded again.
- Photos that a data package had already are recognized by their content, also in a later run, so Immich doesn't get them twice. A message that mentions somebody can be in the description twice, as only DiscordChatExporter writes the name.
- Stickers, emoji, profile pictures and previews of links are left out.

---

## Export Structure

### Required Structure

```
discord-username-YYYYMMDD/
├── Messages/
│   ├── index.json              # Channel ID to name mapping
│   └── c{channel_id}/          # One folder per channel
│       ├── channel.json        # Channel metadata
│       └── messages.json       # Array of message objects
├── Servers/                    # Optional
│   ├── index.json              # Server ID to name mapping
│   └── {server_id}/
│       └── guild.json          # Server metadata
└── README.txt                  # Export overview
```

### Key Files

- **`Messages/index.json`**: Maps channel IDs to human-readable names
- **`Messages/c{channel_id}/messages.json`**: Contains your sent messages with attachment URLs
- **`Messages/c{channel_id}/channel.json`**: Channel type and context (DM, group DM, or server channel)

### Channel Types

Discord exports include three types of channels:

1. **Direct Messages (DM)**: 1:1 conversations
2. **Group DMs**: Multi-person direct message groups
3. **Server Channels**: Text channels in Discord servers

---

## Processing Your Export

### Single Export

```bash
./memoria.py /path/to/discord-username-20251215 -o /path/to/output
```

### Output Structure

```
/path/to/output/
└── messages/
    ├── discord-johndoe-general-20231015.jpg
    ├── discord-johndoe-general-20231015_2.mp4
    ├── discord-johndoe-john_doe-20231020.png
    └── ...
```

### Filename Format

Files are renamed with descriptive, sortable names:

```
discord-{username}-{channel}-{YYYYMMDD}[-{seq}].{ext}
```

Examples:

- `discord-johndoe-general-20231015.jpg` (server channel)
- `discord-johndoe-john_doe-20231020.png` (DM with contact name)
- `discord-johndoe-group-20231022.mp4` (group DM)
- `discord-johndoe-general-20231015_2.jpg` (sequence number for same-day duplicates)

---

## Embedded Metadata

Memoria embeds comprehensive metadata into all processed Discord files.

### For Images

| Tag | Content |
|-----|---------|
| `DateTimeOriginal` | Message timestamp |
| `CreateDate` | Message timestamp |
| `ModifyDate` | Message timestamp |
| `ImageDescription` | Source information with channel context |
| `IPTC:Caption-Abstract` | Same as ImageDescription |

### For Videos

| Tag | Content |
|-----|---------|
| `creation_time` | Message timestamp |
| `Comment` | Source information with channel context |
| `Description` | Same as Comment |

### Description Format

**Server Channel:**

```
Source: Discord/johndoe
  - me in "#general in ServerName": "Check this out!"
```

**Direct Message:**

```
Source: Discord/johndoe
  - me in "DM with friend": "Here's the photo"
```

**Group DM:**

```
Source: Discord/johndoe
  - me in "Group DM": "Shared with the group"
```

Your messages have `me` as their sender, and those from others their username. Only [DiscordChatExporter](#both-sides-of-a-chat) exports messages from others.

Files from before this was added have no sender. If you upload them, or another copy, memoria adds `me` to the captions in Immich. This works with the processed files, so you don't need the original export or links that still work. The files themselves aren't changed.

---

## Attachment Downloads

### How It Works

During preprocessing, Memoria:

1. **Parses messages.json** files to extract attachment URLs
2. **Downloads attachments** from Discord CDN in parallel
3. **Saves to media/** directory with unique filenames
4. **Creates metadata.json** linking files to messages

### Download Process

- Downloads happen automatically during preprocessing
- Uses parallel threads (configurable with `--threads`)
- Retries failed downloads up to 3 times
- Skips non-media files (PDFs, archives, etc.)

### Supported Media Types

- **Images**: `.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`
- **Videos**: `.mp4`, `.webm`, `.mov`
- **Audio**: `.mp3`, `.wav`, `.ogg`, `.flac`

### Download Statistics

After preprocessing, you'll see statistics:

```
PREPROCESSING STATISTICS
======================================================================
Total channels processed:              12
Total messages scanned:             1234
Messages with attachments:            456
Total attachments found:             789
Downloads successful:                745
Downloads failed:                     44
Downloads skipped (non-media):        12
Banned files skipped:                  0
======================================================================
```

### Failed Downloads

Failed downloads are logged in `preprocessing.log` and tracked in the failure tracker. Common reasons:

- **URL expired**: Discord CDN URLs may expire over time
- **404 Not Found**: Attachment was deleted from Discord
- **403 Forbidden**: URL authentication failed
- **Network timeout**: Connection issues during download

---

## Troubleshooting

### "No processors matched input directory"

Verify your export structure:

- `Messages/` directory must exist
- `Messages/index.json` must be present
- At least one `Messages/c{channel_id}/` folder with `messages.json` must exist

Or, with DiscordChatExporter, its JSON files must be directly in the folder. HTML, TXT and CSV files can't be read.

### "No media files found to process"

Possible causes:

- All attachment URLs expired (download export promptly)
- No messages with attachments in your export
- All attachments were non-media files (skipped)
- The files of DiscordChatExporter only have links. Export the chats again with **Download assets**

Check the preprocessing log for details.

### Downloads failing

If many downloads fail:

1. **Check internet connection**: Downloads require active internet
2. **URLs may be expired**: Discord CDN URLs can expire; process export soon after receiving it
3. **Rate limiting**: Discord may rate-limit rapid downloads; reduce `--threads` count
4. **Check preprocessing.log**: Detailed error messages for each failed download

### "Failed to download: File not found (404)"

This means the Discord CDN URL has expired or the attachment was deleted. These cannot be recovered. Process your export promptly after receiving it to minimize expired URLs.

### Channel names showing as "Unknown channel"

If a server was left or channel was deleted, Discord may not include full metadata. The channel will appear as "Unknown channel" or "Unknown channel in {server_name}".

### Processing is slow

Discord preprocessing involves:

- Downloading attachments from the internet (I/O bound)
- Parsing JSON files
- Creating metadata structure

To speed up:

- Use `--threads N` to parallelize downloads (default: auto-calculated)
- Ensure stable internet connection
- Process on a machine with good network bandwidth

### Banned files skipped

Memoria automatically skips files matching banned patterns (system files, thumbnails, etc.). This is normal and expected.

---

## Immich Albums

When uploading to Immich, Discord content is organized as:

- **Album**: `Discord/{username}`

Example:

- `Discord/johndoe`

See [Immich Upload](Immich-Upload) for configuration options.

---

## Related Documentation

- [Getting Started](Getting-Started) - Initial setup guide
- [Usage](Usage) - Detailed usage options
- [Immich Upload](Immich-Upload) - Immich upload configuration

---

## Technical Reference: Export Schema

This section describes the Discord data package schema relevant to media extraction.

### Export Source

Discord data is obtained from User Settings > Data & Privacy > Request Data. The export is delivered as a ZIP file containing JSON files organized by category.

**Note:** Discord exports only include messages sent by the requesting user. Received messages from other users are NOT included.

### Full Export Structure

```text
discord-username-YYYYMMDD/
├── README.txt                    # Export overview and folder descriptions
├── Account/
│   ├── avatar.png                # User's avatar image
│   ├── user.json                 # Account information (large file)
│   └── applications/             # Bot/application configurations
├── Activities/                   # Discord activities data
├── Activity/
│   ├── reporting/
│   │   └── events-YYYY-00000-of-00001.json  # Event logs
│   └── tns/
│       └── events-YYYY-00000-of-00001.json  # Trust & Safety events
├── Ads/
│   ├── quests_user_status.json
│   └── traits.json               # Ad targeting traits
├── Messages/
│   ├── index.json                # Channel ID to name mapping
│   └── c{channel_id}/            # One folder per channel
│       ├── channel.json          # Channel metadata
│       └── messages.json         # Array of message objects
├── Servers/
│   ├── index.json                # Server ID to name mapping
│   └── {server_id}/
│       ├── audit-log.json
│       └── guild.json            # Server metadata
└── Support_Tickets/              # Zendesk support tickets (if any)
```

### Schema: messages.json

Each `messages.json` file contains an array of message objects sent by the exporting user.

#### Message Object Fields

| Field | Type | Description | Example |
|-------|------|-------------|---------|
| `ID` | integer | Discord snowflake ID (unique message identifier) | `100000000000000001` |
| `Timestamp` | string | UTC timestamp in `YYYY-MM-DD HH:MM:SS` format | `"2021-10-13 15:35:46"` |
| `Contents` | string | Text content of the message | `"Check this out!"` |
| `Attachments` | string | Space-separated CDN URLs for attachments | `"https://cdn.discordapp.com/..."` |

#### Example Message Objects

**Text-Only Message:**

```json
{
  "ID": 100000000000000001,
  "Timestamp": "2021-10-13 15:35:46",
  "Contents": "my only 10/10 i've watched so far",
  "Attachments": ""
}
```

**Message with Attachment:**

```json
{
  "ID": 1000000000000000002,
  "Timestamp": "2025-09-21 20:37:15",
  "Contents": "",
  "Attachments": "https://cdn.discordapp.com/attachments/100000000000000003/1000000000000000004/File.jpg?ex=0&is=6931a2d3&hm=..."
}
```

**Multiple Attachments:** Separated by a single space character.

### Schema: channel.json

Each channel folder contains a `channel.json` file describing the channel type and context.

#### Channel Types

| Type | Description | Example Context |
|------|-------------|-----------------|
| `DM` | Direct message (1:1) | Two recipient user IDs |
| `GROUP_DM` | Group direct message | Multiple recipient user IDs |
| `GUILD_TEXT` | Server text channel | Server (guild) ID and name |
| `PUBLIC_THREAD` | Public thread in a channel | Thread name and parent server |
| `PRIVATE_THREAD` | Private thread in a channel | Thread name and parent server |

#### DM Channel Example

```json
{
  "id": "100000000000000005",
  "type": "DM",
  "recipients": ["100000000000000006", "100000000000000007"]
}
```

#### Guild (Server) Text Channel Example

```json
{
  "id": "100000000000000008",
  "type": "GUILD_TEXT",
  "name": "offtopic",
  "guild": {
    "id": "100000000000000009",
    "name": "Example Server"
  }
}
```

### Schema: index.json (Messages)

Maps channel IDs to human-readable names:

```json
{
  "100000000000000010": "Unknown channel in Another Server",
  "100000000000000005": "Direct Message with username#0",
  "100000000000000008": "offtopic in Example Server",
  "100000000000000011": "general in Third Server"
}
```

### Attachment URL Structure

Discord attachment URLs follow this pattern:

```text
https://cdn.discordapp.com/attachments/{channel_id}/{attachment_id}/{filename}?ex={expiry}&is={issued}&hm={hash}
```

The query parameters (`ex`, `is`, `hm`) are for authentication and may expire.

### Discord Snowflake IDs

Discord uses snowflake IDs which encode creation timestamps:

```python
def snowflake_to_timestamp(snowflake: int) -> datetime:
    """Convert Discord snowflake ID to datetime."""
    DISCORD_EPOCH = 1420070400000  # 2015-01-01 00:00:00 UTC in ms
    timestamp_ms = (snowflake >> 22) + DISCORD_EPOCH
    return datetime.utcfromtimestamp(timestamp_ms / 1000)
```

### Platform-Specific Notes

- **Sent Messages Only**: Export includes ONLY messages sent by the requesting user
- **No Reactions Data**: Message reactions are not included
- **No Edit History**: Only the final version of edited messages
- **Attachment Expiry**: CDN URLs may expire; download promptly
- **Multiple Attachments**: Separated by single space in the `Attachments` field
- **Unknown Channels**: Some channels show as "Unknown channel" if server was left
- **Spoiler Media**: Filename prefixed with `SPOILER_` for spoilered attachments
