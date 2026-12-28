# Runs from the Web Page

`memoria serve` can process exports and upload them to Immich, with the same code as the command line. This needs the packages in `requirements-viewer.txt` and a password. It works on macOS and Linux.

```bash
./memoria.py serve --set-password
./memoria.py serve --run-exports /path/to/exports --run-output /path/to/output
```

- `--run-exports` is a folder with one folder per export. Hidden folders, and links to places outside it, are not shown. Settings > Import reads the messages from [the same folder](#messages-and-contacts).
- `--run-output` is an existing, separate folder. Every run gets its own folder in it, named after the time it was asked for.

Runs are off if one of these is missing, or with `--no-login`.

## The Runs tab

- **New run** lists the exports. Folders that memoria doesn't recognize have no Run button.
- Choose "Process only" or "Process and upload". Before an upload, the page lists the albums that can receive files. Photos and videos that Immich already has, also from another backup, are [not uploaded again](Immich-Upload#skip-what-immich-already-has).
- If you choose several exports, each gets its own run, so that its files go to its own albums.
- If a run was processed but not uploaded, **Upload again** sends its output to Immich without processing it again or making another copy. That is a new run, which links to the original one. It needs the output, so "Run again" is what is left if you deleted it.
- After every upload, the page checks whether everything in the output really is in Immich, and shows the result in the run. **Check archive** does it again at any time. If files are missing, **Upload again** sends them, even if the upload itself had succeeded. See [the archive check](#the-archive-check).
- A run shows its current step while it works, and then how it went. Open it from the list at any time, also on another device.

## Messages and contacts

Settings > Import reads messages into the site, where you can browse and search them. It uses the exports as you downloaded them, not the output of runs, and never writes to them.

- It uses the folder from `--exports`, or else the one from `--run-exports`, or else `import` in the data folder. It works without `--run-output`, and with `--no-login`.
- Every export is a folder of its own there, as for runs. Exports that are sorted into folders by platform, such as `imessage/imessage-mac-20251202/`, are found too.
- It can read iMessage, Instagram, Snapchat and Google Chat. Folders without such messages are not listed, such as a Snapchat export that only has Memories.
- `contacts.vcf` in an export is imported with it, before its messages. One next to the exports is listed separately. If files have different names for the same number, the last export in the list wins. Importing a file again adds nothing twice.
- If an iMessage database has changes in a `chat.db-wal` file, it is copied into the temporary folder of the system while it is read. Set `TMPDIR` if there is not enough space.
- Photos and videos stay in the exports, and the site shows them from there. So keep the exports, and tell the site if you move them.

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

- Every run keeps a full copy of its exports in the output folder. A run fails right away if its exports are larger than the free space there. Snapchat's ZIP files count twice, as they are unpacked first.
- One run at a time. Others wait in the order they were asked for.
- A run goes on if the site stops, and the site finds it again after a restart. If you use a service manager or a container, make sure that it doesn't stop all processes together with the site (`KillMode=process` in systemd).
- Cancelling asks the run to stop, and forces it after 15 seconds. What it made so far is kept, but it is incomplete.
- Settings come from the environment and from `.env` in the folder where you start the site, as on the command line. Runs use the same list of earlier uploads as the command line (`UPLOAD_DATABASE_PATH`). The settings include the Immich key, which is never shown, stored or logged. `MEMORIA_PARALLEL` is ignored.
- What a run did is in `runs.db` and `runs/` in the data folder. The logs there contain file names, so keep the folder private.

## States

| State | Meaning |
|-------|---------|
| `queued` | Waits for another run |
| `running` | Is working, or is being stopped |
| `succeeded` | Everything was processed. This says nothing about uploads |
| `failed` | Something could not be processed, or memoria stopped unexpectedly |
| `cancelled` | You cancelled it |
| `interrupted` | It ended while the site was off, or something else stopped it |

Files that memoria could process only in part, for example because they are damaged, are in the `issues/failed-processing` folders of the output. They count as processed, but they are never uploaded. `files_set_aside` in a run says how many there are, and the page shows such a run as done with problems.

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
- The page shows only numbers. To see which files are missing, use `--check-uploaded` with `-v` on the folder of the output.
- The output of several exports that were processed together can be checked, but not their albums, and it can't be uploaded again. Neither can partial output. Run the export again then.

`files_missing` in a run says how many files are missing by that rule, and `files_expected` how many should be in Immich. Both are 0 if none are known to be missing. `is_checking` says whether a check is waiting or under way.

`check` in a run is the newest check of its output, or `null`. Its `state` is `queued`, `running`, `finished`, `failed`, `cancelled` or `interrupted`. Only a `finished` one has a `status`: `complete`, `missing` or `unchecked`. `counts` and `reason` are those of [`output_checked`](Run-Events). `counts` is `null` if nothing is known about any file. `earlier_check` is the newest one with counts, if that is another one. `can_check` is `available`, `output_missing`, or `null` if nothing was uploaded.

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

All of it needs the login. Errors have a `code` and a `message` in `detail.error`.

| Request | What it does |
|---------|--------------|
| `GET /api/runs/status` | Whether runs are on, why not, whether Immich is configured, and the free bytes in the output folder |
| `GET /api/runs/exports` | Exports with their processors, the albums that can receive their files, and their last run |
| `POST /api/runs` | Adds a run: `{"exports": ["name"], "upload": false}` |
| `GET /api/runs?limit=&before=` | Runs, newest first. `before` is the last `id` of the previous page |
| `GET /api/runs/{id}` | A run with its progress |
| `POST /api/runs/{id}/cancel` | Cancels a run |
| `POST /api/runs/{id}/upload-again` | Adds a run that uploads the output of this one again |
| `POST /api/runs/{id}/check` | Checks whether the output is in Immich. Returns the run |
| `POST /api/runs/{id}/check/cancel` | Cancels that check. Returns the run |
| `GET /api/runs/{id}/events?since=&limit=` | [Events](Run-Events) after a position. Continue with `next` until `finished` |
| `GET /api/runs/{id}/problems` | Number of problems for each reason |
