# Synthetic exports for memoria

Made-up exports in the same shape as the real ones, for testing memoria without personal data. `exports/` is a ready-made set.

## Make a set

Needs Pillow and ffmpeg. HEIC files also need macOS or `pip install pillow-heif`.

```bash
python generate_all.py my-exports --size medium --seed 2
```

`--size` is `small`, `medium` or `large`. The same seed describes the same data every time. The scripts never overwrite a folder that already has files in it.

Each `generate_<platform>.py` also runs by itself, and the notes at the top of each one list the format details it reproduces.

## What you get

| Folder | Contents |
|---|---|
| `google-alexrivera-20251007` | Google Photos, Chat, Voice and Profile |
| `discord-alexrivera-20251204` | Discord data package |
| `imessage-iph13p-20251101` | iPhone backup (`SMS/sms.db`) |
| `imessage-mac-20251202` | The same conversations from a Mac (`chat.db`) |
| `instagram-alexrivera-20251007` | Current Instagram export |
| `instagram-alexrivera-20221116` | An older export of the same account, in the format used before 2023 |
| `instagram-alexrivera-20210105` | Instaloader download |
| `snapchat-alexrivera-20251017` | Snapchat "My Data" messages |
| `snapchat-alexrivera-20240610` | Saved Snapchat Memories |

All of it belongs to one fictional person, Alex Rivera. The exports share one camera roll, so some photos turn up in several of them.

## Run memoria on it

```bash
CROSS_PROCESSOR_DEDUP=true ./memoria.py --originals fixtures/exports -o /tmp/memoria-out --skip-upload
```

- **Discord:** real packages contain links, not files. The links here use Discord's real address with invented IDs, so memoria will contact Discord and every download will fail. To test Discord, generate a set with `--offline-media`, which uses local files instead.
- **Copying:** use `cp -Rp` or `rsync -a`. Snapchat overlays are matched to videos only by file modification time.

## Problems included on purpose

- Google Photos: a missing sidecar, cut-off file names, two different `IMG_0003.JPG` files, an edited copy, album duplicates
- Google Chat: two attachments with one name, `?account_id=` names
- iMessage: a missing file, an unfinished download, an iCloud placeholder that is not a playable video, text stored only in `attributedBody`
- Instagram: an expired photo, a deleted user
- Snapchat: a missing file, files no message mentions, a message with two videos and two overlays, an overlay in Snapchat's SCOF wrapper

## Limits

- The formats come from memoria's own schema notes and parsers, plus general knowledge of these exports. They have not been compared with a real export file by file.
- The iMessage tables have the real names but only some of Apple's columns.
- Pictures are abstract shapes and videos last one second.
- Pages and folders memoria ignores, such as ads and login history, are left out.
