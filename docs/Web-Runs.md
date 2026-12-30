# Exports in the Web Interface

`memoria serve` can add the messages, photos and videos of your exports to the site, process their photos and videos, and upload them to Immich. It uses the same code as the command line and needs the packages in `requirements-viewer.txt`.

```bash
./memoria.py serve --set-password
./memoria.py serve --run-exports /path/to/exports --run-output /path/to/output
```

- `--run-exports` is a folder with one folder per export. Hidden folders, and links to places outside it, are not shown.
- `--run-output` is an existing, separate folder. Every run that processes gets its own folder in it, named after the time it was asked for.
- `--older-output` is optional: a folder with output that you made on the command line. Its [unclear Snapchat overlays](#matching-snapchat-overlays) can then be matched on the page too, which changes the files in it. The site also [shows its photos and videos](#processed-photos-and-videos). It needs a password, and has to be separate from the other two.

Processing and uploading need both folders and a password, and work on macOS and Linux. Adding exports to the viewer works without them, see [Messages and contacts](#messages-and-contacts).

## The Exports tab

It lists every export once, with what the viewer has of it and what happened to its media. Next to it are the runs. Click **Run** and choose the steps:

| Step | Offered for |
|------|-------------|
| Add to the viewer | Every export that has [something to show](#what-the-viewer-shows), and `contacts.vcf` |
| Process photos and videos | Everything that the command line can process |
| Upload to Immich | The same, if [Immich is set up](Immich-Upload) and you process |

- Before an upload, the page lists the albums that can receive files. Photos and videos that Immich already has, also from another backup, are [not uploaded again](Immich-Upload#skip-what-immich-already-has).
- What is in each export is remembered, also after a restart. "Checking" is next to those that are new or have changed: looking into large ones can take minutes, above all on a network drive. The refresh button looks into all of them again.
- If you choose several exports, each gets its own run, so that its files go to its own albums.
- "Empty the viewer first" deletes the messages, photos and videos of all exports from the site before anything is added, but not contacts or your export files.
- If a run was processed but not uploaded, **Upload again** sends its output to Immich without processing it again or making another copy. That is a new run, which links to the original one. It needs the output, so "Run again" is what is left if you deleted it.
- After every upload, the page checks whether everything in the output really is in Immich, and shows the result in the run. **Check archive** does it again at any time. If files are missing, **Upload again** sends them, even if the upload itself had succeeded. See [the archive check](#the-archive-check).
- A run shows its current step while it works, and then how each step went. Open it from the list at any time, also on another device.

**Settings > General > Delete all data** deletes messages, media, contacts, merges and settings. It keeps your exports, the output and the list of runs.

## Messages and contacts

Adding an export lets you browse and search it on the site. It reads the exports as you downloaded them, and never writes to them.

- It uses the folder from `--exports`, or else the one from `--run-exports`, or else `import` in the data folder. It works without Immich, without `--run-output`, with `--no-login`, and on Windows.
- Every export is a folder of its own there. Exports that are sorted into folders by platform, such as `imessage/imessage-mac-20251202/`, are found too, but only for the viewer.
- `contacts.vcf` in an export is added with it, before its messages. One next to the exports is listed separately. If files have different names for the same number, the last one that you add wins. Adding a file again adds nothing twice.
- If an iMessage database has changes in a `chat.db-wal` file, it is copied into the temporary folder of the system while it is read. Set `TMPDIR` if there is not enough space.
- Photos and videos are not copied. The site shows the [processed ones](#processed-photos-and-videos) from the output, and all others from the exports. So keep both, and tell the site if you move the exports.

### What the viewer shows

| Export | Messages | Media tab |
|--------|----------|-----------|
| iMessage, Google Chat | All | Attachments |
| Google Voice | Text messages, but not calls and voicemails | Attachments |
| Instagram | Direct messages | Attachments, and posts, reels, stories and profile photos |
| Snapchat | Chats | Attachments, and Memories. Their overlays only if they were [processed](#processed-photos-and-videos) |
| Discord | Only those that you sent, as Discord exports no others. All with [DiscordChatExporter](Discord-Export#both-sides-of-a-chat) | Nothing, as the export has only links to attachments. Attachments with DiscordChatExporter |
| Google Photos | | Everything, with its albums |

- One folder can have several of these, such as one from Google. They are added together.
- A photo that is in several albums or exports is shown once, with all of its albums.
- Exports that you added with an earlier version may have more to show now. The Exports tab then says "more available": add them again, which adds nothing twice.
- Searching the Media tab for a person only finds what belongs to messages.

### Processed photos and videos

If a photo or video was processed, the site shows that file instead of the one in the export. So you see Snapchat overlays, for example. It doesn't matter whether you process an export before or after you add it.

- It uses the output of all complete runs, also [those of the command line](#runs-of-the-command-line), and the folder from `--older-output`. If there are several versions, it shows the newest, but prefers one with an overlay.
- It shows the original if there is no processed file, for example for PDFs, if you deleted the output, or if the output is from a version that didn't record where its files came from. Process the export again in that case.
- If the same Snapchat video was sent with different overlays, or also without one, nothing says which message had which. The site then shows it without.
- Browsers can't play the MKV files of videos with overlays, so the site converts them to MP4 the first time you open them. This needs ffmpeg and takes a few seconds. The converted videos are in `playable/` in the data folder, which is kept below 5 GB. You can delete it at any time.
- Output is looked through when the site starts and after each run. If you change the folder from `--older-output` yourself, restart the site.

### Moving exports

If you move exports that were imported already, the site still looks for their files in the old place. `update-paths` changes that:

1. Stop `memoria serve`.
2. Move or copy the exports to their new place.
3. See what would change. It gets the old folder and the new one, and `--data` if you use that for the site:

   ```bash
   ./memoria.py update-paths /old/import/imessage/NAME /exports/NAME
   ```

4. Do it again with `--apply`. If you sorted exports by platform before and put them next to each other now, repeat this for each of them.
5. Start `memoria serve` with the new folder.

A path only changes if there is a file at the new path that has the same size. The command says how many paths it changed, and for how many there was nothing or another file. All changes are made together or not at all, and it never moves or deletes files. With `--apply`, it refuses to work while the site is running.

You can import a moved export again, which adds only messages that are not there yet.

## How runs work

- A run adds the messages first, then it processes, then it uploads. If the messages can't be added, the files are still processed and uploaded, and the other way round.
- One run at a time. Others wait in the order they were asked for.
- A run that processes keeps a full copy of its export in the output folder. It fails right away if the export is larger than the free space there. Snapchat's ZIP files count twice, as they are unpacked first. A run that only adds messages makes no copy.
- A step goes on if the site stops, and the site finds it again after a restart. If it ended in the meantime, the next step starts then. If you use a service manager or a container, make sure that it doesn't stop all processes together with the site (`KillMode=process` in systemd). On Windows, adding messages stops together with the site.
- Cancelling stops the whole run. What it made so far is kept, but it is incomplete. Processing and uploading are forced to stop after 15 seconds. Messages that were already added stay, and are made ready to browse first, which can take a few minutes.
- Only one job at a time can change the messages. While they are being added, merging, deleting data and similar changes are refused, and `update-paths` too. A run waits until such a job is done.
- Settings come from the environment and from `.env` in the folder where you start the site, as on the command line. Runs use the same list of earlier uploads as the command line (`UPLOAD_DATABASE_PATH`). What is missing there comes from [Settings](#immich). The Immich key is never shown or logged. `MEMORIA_PARALLEL` is ignored.
- What a run did is in `runs.db` and `runs/` in the data folder. The logs and the results of checks there contain file names, so keep the folder private.

## On the command line

`memoria.py runs` does the same as the Exports tab, while `memoria serve` is running:

```bash
./memoria.py runs exports                       # What there is to run
./memoria.py runs start NAME --upload --follow  # Process and upload an export
./memoria.py runs                               # List the runs
./memoria.py runs follow run_0123456789ab
./memoria.py runs cancel run_0123456789ab
```

- `start` processes the export. `--upload` also uploads it, and `--add-to-viewer` also adds its messages and media to the site. With `--no-process`, it does only the latter. Several exports each get their own run.
- `follow` ends with the run. Its exit code is 0 if all of it worked, and 1 if not. Ctrl+C only stops following: use `cancel` to stop the run.
- For a site on this computer, it needs no password if it can read the data folder. Set `--data` or `MEMORIA_DATA` if that isn't the default one. Otherwise it asks for the password.
- `--url` is the address of the site, if it isn't `http://127.0.0.1:8000`.

### Runs of the command line

The site also lists runs that you start without it, such as `./memoria.py /path/to/exports/NAME -o /output`, and shows their exports as processed or uploaded.

- The exports have to be in the folder of `--run-exports`. Runs with `--processor` are left out, as they do only a part of an export, and so are `--upload-only` and what only compares files with Immich.
- The run needs the data folder of the site: the default one, or else `--data` or `MEMORIA_DATA`. The site must have used it before, but doesn't have to be running.
- They appear when they are over. The site can't follow or cancel them, and doesn't wait for them before it starts its own.
- Photos and videos from their output are [shown on the site](#processed-photos-and-videos). As other runs can use the same output folder, the site doesn't list problems with single files, check the archive, upload again or match overlays for them. Use [`--check-uploaded`](Immich-Upload#checking-that-everything-arrived), `--upload-only` and `--older-output` for that.
- `--no-record` leaves a run out.

## Finding out what went wrong

- **Issues** has everything that runs couldn't process, also from the folder of `--older-output`: media without details, files that nothing says anything about, files that couldn't be processed, and what is missing from the export. The number in the tab is what you didn't mark as reviewed.
  - The same file in several runs is one issue. It goes away once a later run of that export processes it.
  - **Mark as reviewed** only hides files in the list, and can be undone. It never changes or deletes a file.
  - Exports whose output is from an older version were never checked for lost files. They are listed as such until you process them again.
- Click a problem in a run to see its files. Files of the export and of the output are shown with their folder in there, others only with their name.
- **Log** in the details of a run downloads its log. It names files, conversations and albums. Paths of your folders are shortened, and what could have the text of messages is left out: the output of other programs, and commands with captions. The whole log is in `runs/` in the data folder.
- Both need a password, so they are off with `--no-login`.

## States

| State | Meaning |
|-------|---------|
| `queued` | Waits for another run, or for an earlier step |
| `running` | Is working, or is being stopped |
| `succeeded` | Everything was processed. This says nothing about messages or uploads |
| `failed` | Something could not be processed, or memoria stopped unexpectedly |
| `cancelled` | You cancelled it |
| `interrupted` | It ended while the site was off, or something else stopped it |

If a run only adds to the viewer, this is the state of that. In a run that also processes, `messages` has its own `state` with the same values. Its `succeeded` means that all messages were added or were there already.

Files that memoria could process only in part, for example because they are damaged, are in the `issues/failed-processing` folders of the output. They count as processed, but they are never uploaded. `files_set_aside` in a run says how many there are, and the page shows such a run as done with problems.

After processing, memoria checks what became of each media file of the export. `files_unaccounted` is the number of files that nothing says anything about, and `folders_unreadable` the number of folders that couldn't be checked. The page shows a run with either as done with problems too.

The upload has its own result, as memoria also succeeds if files were processed but not uploaded:

| Upload result | Meaning |
|---------------|---------|
| `not_requested` | You chose to process only |
| `complete` | Every album was uploaded without errors, or Immich had all of its files already |
| `incomplete` | Some files were not uploaded, or it isn't known |
| `not_attempted` | Nothing was uploaded, for example because Immich refused the key |

## The archive check

It does the same as [`--check-uploaded`](Immich-Upload#checking-that-everything-arrived): it looks up every file of the output that belongs in Immich, and changes nothing. Its result never changes the result of the run or its upload.

- Runs and checks don't work at the same time. A waiting check goes before waiting runs, as it is short. You can cancel it, and it goes on if the site stops.
- There is no automatic check after an upload that you cancelled, or one that sent nothing. "Check archive" works after a cancelled upload too.
- If files are missing, the lists of runs and exports say so too, such as "Uploaded, 3 missing", and the details start with them, until a later upload of the output is complete. A check without a result changes nothing there.
- "Couldn't check" means that nothing is known, for example because Immich didn't answer. It never means that files are missing.
- The check needs the output. If you deleted it, the page keeps the last result, but can't check again.
- Click a number to see which files are missing, couldn't be read or are not in their album. The names are kept until the next check with a result. For checks of earlier versions, check the archive again.
- The output of several exports that were processed together can be checked, but not their albums, and it can't be uploaded again. Neither can partial output. Run the export again then.

`files_missing` in a run says how many files are missing by that rule, and `files_expected` how many should be in Immich. Both are 0 if none are known to be missing. `is_checking` says whether a check is waiting or under way.

`check` in a run is the newest check of its output, or `null`. Its `state` is `queued`, `running`, `finished`, `failed`, `cancelled` or `interrupted`. Only a `finished` one has a `status`: `complete`, `missing` or `unchecked`. `counts` and `reason` are those of [`output_checked`](Run-Events). `counts` is `null` if nothing is known about any file. `earlier_check` is the newest one with counts, if that is another one. `can_check` is `available`, `output_missing`, or `null` if nothing was uploaded.

## Cleaning up copies

**Look for copies** in a run that uploaded something does the same as [`--find-copies`](Immich-Upload#clean-up-copies) for its output: it counts the extra copies that Immich has of the same photos and videos, and changes nothing. The page shows how many can be moved, and how many stay for each reason.

- **Move to trash** asks first, with the number. If there is another number by the time it starts, nothing is moved, and you can confirm the new one.
- It compares the files of one output only. For copies across several outputs, use the command line with the folder that has all of them.
- It waits and goes on like an archive check, and is never at the same time as one. If you cancel it while it moves copies, those that were moved stay in the trash.
- It needs the output, a trash in Immich, and a key that may delete assets.

`copies` in a run is the newest search or move, or `null`. `state`, `reason` and `current` are like those of `check`, and `counts` is from [`copies_found`](Run-Events). `expected` is the number that was confirmed, or `null` for a search. `movable` is the number that can be moved now, which is 0 after a move until you look again. `is_cleaning_up` says whether one is waiting or under way.

## Matching Snapchat overlays

If a Snapchat message has several videos or overlays, memoria [can't tell which belong together](Snapchat-Export#ambiguous-overlay-matching). The run then has **Match Snapchat overlays**. Choose the overlay of each video, or None, and it is shown on the video right away. Several videos can have the same overlay, such as two copies of one video. **Skip** leaves a message for later.

- Saving goes on in the background while you look at the next message. If you close the page meanwhile, it is finished all the same.
- The video with its overlay replaces the one without in the output. If you choose None for all of them, only the copies in `issues/needs_matching` are deleted. Your export is never changed.
- If the run uploaded its files, the new videos are uploaded too. This starts about a minute after the last one was saved, as a run of its own that has nothing but these videos. The ones without overlay stay in Immich, so delete them there if you don't want both.
- It isn't possible while the output is being uploaded or checked, or its copies are cleaned up.
- It works for output of earlier versions as well.
- Overlays that are completely transparent are left out, as there is nothing to add. If a message has no others, you aren't asked about it.
- For output of the command line, start the site with `--older-output DIR`. If there is something to match anywhere in that folder, **Match Snapchat overlays** is above the list of exports. Don't upload or process that output at the same time, as the site can't know about it. If Immich is configured, the new videos are uploaded, and nothing else from that folder.
- The site shows the new videos right away, also in chats.
- Processing the same export again starts over with the videos without overlay. The site goes on showing the ones that you matched, as long as you keep their output.

## Immich

Settings > General connects the site to Immich, for uploads, checks and captions. Enter the address and an API key. Before they are saved, the site checks that Immich accepts the key and that it has the [permissions](Immich-Upload#the-list-of-uploads) it needs. You can also choose how many files are uploaded at once, and whether they get a tag with their platform. Runs that have started keep the settings they had.

- What is set in the environment or in `.env` wins, and the page says so. If the key is set there, the address has to be set there too, so that nobody can send your key to another address.
- This needs a password for the site, and doesn't work on Windows.
- The address and key are in `immich.json` in the data folder, which only you can read. The key is never sent back to the page. **Delete all data** deletes the file too.

| Request | What it does |
|---------|--------------|
| `GET /api/immich` | The settings in use, without the key. `from_environment` lists those that can't be changed here |
| `PUT /api/immich` | Checks and saves the connection: `{"url": "https://immich.example.com", "key": "..."}` |
| `PATCH /api/immich` | Changes how to upload: `{"concurrency": 4, "tag_platforms": true}`. Both are optional |
| `DELETE /api/immich` | Forgets the address and key |

## Contact names in captions

Settings > Captions [writes the names of your contacts into the captions in Immich](Immich-Upload#contact-names-in-captions). It isn't a run, but it waits while a run uploads. It works without `--run-exports` and `--run-output`.

| Request | What it does |
|---------|--------------|
| `GET /api/captions` | Whether it can be used, how many captions can be put back, and the current or last job |
| `POST /api/captions` | Starts a job: `{"action": "preview", "match_names": false}`. The action is `preview`, `apply` or `undo` |
| `POST /api/captions/cancel` | Stops the job. Captions that were changed stay |
| `GET /api/captions/names` | Who gets a name, with an example, and who was left alone, from the last job that finished |

## API

`upload_again` in a run is `null` if there is no reason to upload it again. Otherwise its `status` is `available` or `output_missing`, and `missing` says how many files a check found missing. `upload_of` is the ID of the original run, and `later_upload` the newest run that uploaded the same output.

`from_command_line` says whether a run was [started without the site](#runs-of-the-command-line). Its `output` is the whole path of the folder, or only its name with `--no-login`.

`messages` in a run is `null` if it adds nothing to the viewer. Its numbers include photos and videos without a message. Otherwise it has the `state`, a `reason` and `error` if it failed, what it is doing now in `current`, and the numbers `added`, `skipped` (they were there already), `failed`, `contacts_added` and `contacts_updated`. `process` says whether the run processes.

All of it needs the login, unless the site runs with `--no-login`. Names of files and logs are never available then (`LOGIN_OFF`), and `shows_files` and `has_log` in a run are `false`. Errors have a `code` and a `message` in `detail.error`.

| Request | What it does |
|---------|--------------|
| `GET /api/runs/status` | Whether processing is on, why not, whether Immich is configured, and the free bytes in the output folder. `messages` says whether messages can be added and are being added now, and its `version` changes when there are new ones |
| `GET /api/runs/exports` | Exports with their processors, the albums that can receive their files, what the viewer can show of them in `messages`, and their last run. `platforms` there says what it is, and `is_complete` whether all of that was added. What is in them is remembered, and `?refresh=true` looks again. This waits for exports that are new or have changed. With `?wait=false`, it returns what is known now: `checking` says whether that may still change, and `is_checking` in an export that nothing is known of it yet |
| `POST /api/runs` | Adds a run: `{"exports": ["name"], "messages": true, "process": true, "upload": false, "replace_messages": false}`. Without `messages` and `process`, it only processes |
| `GET /api/runs?limit=&before=` | Runs, newest first. `before` is the last `id` of the previous page |
| `GET /api/runs/{id}` | A run with its progress |
| `POST /api/runs/{id}/cancel` | Cancels a run |
| `POST /api/runs/{id}/upload-again` | Adds a run that uploads the output of this one again |
| `POST /api/runs/{id}/check` | Checks whether the output is in Immich. Returns the run |
| `POST /api/runs/{id}/check/cancel` | Cancels that check. Returns the run |
| `POST /api/runs/{id}/copies` | Looks for extra copies of the output in Immich. Returns the run |
| `POST /api/runs/{id}/copies/move` | Moves them to the trash of Immich: `{"expected": 120}` has the number that was found. Returns the run |
| `POST /api/runs/{id}/copies/cancel` | Cancels either of these. Returns the run |
| `GET /api/runs/{id}/events?since=&limit=` | [Events](Run-Events) after a position. Continue with `next` until `finished` |
| `GET /api/runs/{id}/problems` | Number of problems for each reason |
| `GET /api/runs/{id}/problems/files?reason=&limit=&offset=` | Names of the files with one of these reasons. `unnamed` is the number of files whose name isn't known |
| `GET /api/runs/{id}/check/files?kind=&limit=&offset=` | Names of files from the last check with a result. The kind is `missing`, `unreadable` or `not_in_album`. `has_files` in a check says whether they are known |
| `GET /api/runs/{id}/log` | The log as text, without the text of messages |
| `GET /api/runs/{id}/overlays` | Snapchat messages whose overlays aren't clear, with the number of videos and overlays of each |
| `GET /api/runs/{id}/overlays/{case}/videos/{n}` | A video of a message, counted from 0. `overlays/{n}` is an overlay as PNG, and `?cropped=true` leaves out the transparent part around it |
| `POST /api/runs/{id}/overlays/{case}` | Adds the overlays: `{"overlays": [1, null]}` has the overlay of each video, or `null`. Answers when the videos are written. `upload` is the run that uploads them, or `null` |

`{id}` can be `older` in these three, for the folder of `--older-output`.

The issues of all runs:

| Request | What it does |
|---------|--------------|
| `GET /api/issues` | Number of issues by kind and reason, and by platform and export. `left` is the number that isn't reviewed, `unchecked` has the exports that were never checked for lost files, and `is_reading` says whether reports are still being read |
| `GET /api/issues/files?limit=&offset=` | Files with an issue. `has_file` says whether there is one to show |
| `GET /api/issues/files/{id}` | The file, converted if browsers don't know its format. `?original=true` downloads it as it is |
| `GET /api/issues/files/{id}/thumbnail` | A small picture of it |
| `GET /api/issues/overlays` | Runs with Snapchat overlays that aren't clear |
| `POST /api/issues/reviewed` | Marks files: `{"reviewed": true, "ids": ["…"]}`, or all that match `kind`, `reason`, `platform`, `export` and `run`. Returns the `ids` that changed, to undo it |

The first two take `kind`, `reason`, `platform`, `export`, `run` and `reviewed` as filters. `platform` and `export` can be repeated. Everything but the first and the overlays needs a password. Files are only found by ID, and only those in the exports or in an `issues` folder of the output are sent.

The older requests under `/api/import` still work, and use the same queue: `start`, `status`, `cancel` and `history`.
