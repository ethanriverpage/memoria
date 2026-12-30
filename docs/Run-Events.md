# Run Events

`--events-file PATH` makes memoria write down what it is doing, so that another program can follow a run:

```bash
./memoria.py /path/to/export -o /output --events-file /path/to/events.jsonl
```

Each line is one JSON object. New lines are added at the end, so several runs can share a file: use `run_id` to tell them apart. If the file can't be written, memoria says so once and the run continues.

The [web interface](Web-Runs#runs-of-the-command-line) can list a run without this option.

Events contain counts, processor names, export folder names and album names. They never contain message text, contact names, media file names or error details. Only you can read a file that memoria creates.

A program that starts memoria can choose the `run_id` with the environment variable `MEMORIA_RUN_ID`, such as `run_0123456789ab` (12 hexadecimal digits). Other values are ignored.

If the main process of a `--parallel` run is killed, its workers can go on for minutes and still write events. To stop a run, stop its whole process group.

## Fields of every event

| Field | Meaning |
|-------|---------|
| `v` | Version of the format, now `1` |
| `time` | UTC time in ISO 8601 |
| `run_id` | ID of the run |
| `type` | One of the types below |

Ignore types and fields that you don't know. They may be added without a new version.

## Types

| Type | Fields |
|------|--------|
| `run_started` | `mode` (`process`, `upload_only`, `remember_uploaded`, `check_uploaded` or `find_copies`), `exports`, `parallel`, `dedup`, `upload` (whether uploading was asked for), `processor` (the `--processor` filter or `null`) |
| `export_started` | `export` |
| `processor_started` | `export`, `processor` |
| `progress` | `export`, `processor`, `step`, `action`, `done`, `total` |
| `processor_finished` | `export`, `processor`, `status`, `files` |
| `export_checked` | `exports`, `status`, `unaccounted`, `unreadable_folders`, `left_out` |
| `upload_started` | `album`, `processor`, `files` |
| `upload_finished` | `album`, `processor`, `files`, `status`, and unless `--no-skip-uploaded` is used also `new`, `already_uploaded`, `in_trash` and `unsupported` |
| `output_checked` | `output`, `status`, `reason`, and unless nothing could be compared also `files`, `found`, `missing`, `in_trash`, `unsupported`, `unreadable`, `not_in_album` and `album_unknown` |
| `copies_found` | `files`, `in_immich`, `extra`, `moved`, `left` |
| `warning` | `code`, `message`, and `export`, `exports`, `processor` or `album` if it is about one |
| `run_finished` | `status`, `reason`, `unit`, `succeeded`, `failed`, `uploads_succeeded`, `uploads_failed` |

- `status` is `succeeded` or `failed`, except in `output_checked` and `export_checked`. A processor or run can also be `interrupted`.
- Exports that are processed together have no `export_started`. Their `processor_started` has `export: null` and a list in `exports`.
- `progress` counts items within one `action`, such as "Copying files". The next action starts at 0 again. `total` is `null` if it isn't known. There are about two of these per second for each processor.
- `progress` with `export: null` and `processor: null` is about the whole run, while memoria compares files between exports or with Immich.
- `files` in `processor_finished` has `succeeded`, `failed` and `total`. It is `null` if the processor stopped before it handled any files, or had none to handle.
- `export_checked` is the comparison of an export with what became of its files, after all its processors. It is missing with `--processor` and if memoria was stopped.
  - `status` is `complete`, `incomplete` if a folder couldn't be read or a processor failed, or `failed` if the comparison itself failed.
  - `unaccounted` is the number of media files that nothing else says anything about. `left_out` counts files that were left out on purpose, by reason: `emoji`, `hidden`, `link_preview`, `other_program`, `page_icon`, `profile_picture`, `thumbnail` and `unused_overlay`.
- `files` in the upload events is the number of files offered to Immich. It includes files that Immich already had, and is `null` if they could not be counted.
- Unless `--no-skip-uploaded` is used, comparing the files comes before `upload_started`. `upload_finished` then says what became of them:
  - `new`: uploaded, and Immich confirmed it.
  - `already_uploaded`: Immich had the photo or video already, or it is in another file of the same upload.
  - `in_trash`: it is in the trash of Immich, so it was left there.
  - `unsupported`: Immich doesn't take this type of file, such as voice messages.
  - If the upload failed, the rest of `files` didn't arrive. The counts are missing if it stopped before anything was uploaded or counted, and always with `--no-skip-uploaded`.
- `output_checked` is the result of `--check-uploaded` for one processed output. `output` is the name of its folder.
  - `status` is `missing` if Immich said that it doesn't have a file, `unchecked` if nothing is known to be missing but not everything could be checked, and otherwise `complete`.
  - `reason` says why something could not be checked: `files_unreadable`, `immich_auth_failed`, `immich_unavailable` (also for a partial answer), `memory_unavailable` (the list of earlier uploads), `nothing_to_check` or `output_unreadable`. Without the counts, nothing is known about any file.
  - Every file counts once in `found`, `missing`, `in_trash`, `unsupported` or `unreadable`. `not_in_album` are files in `found` that are not in the album of the export, and `album_unknown` those whose album could not be checked, because several exports were processed together.
  - It is missing if the check was stopped. A check without it is not finished.
- `copies_found` is the result of `--find-copies`. `extra` is the number of copies that can be moved to the trash, and `moved` how many were. `left` counts copies that stay, by reason: `other_time`, `live_photo`, `marked`, `other_details` and `not_ready`.
- An album is also `succeeded` if every file was in Immich already.
- `unit` says what `succeeded` and `failed` count: `export`, `processor` (with cross-processor deduplication), `upload` (with `--upload-only`) or `file` (files that Immich has, with `--remember-uploaded` and `--check-uploaded`. With the latter, `failed` counts files that are missing or could not be checked. With `--find-copies`, these are the copies).
- A failed upload doesn't make a run fail, except with `--upload-only`. Check `uploads_failed`.
- `run_finished` ends everything that is still open. It is missing if memoria was killed.

There are no events if the command itself is wrong, for example because of an unknown processor name.

## Warning codes

| Code | Meaning |
|------|---------|
| `catalog_failed` | The files of an export could not be listed, so its duplicates may be kept |
| `consolidation_failed` | Several exports could not be processed together. They are processed one by one instead |
| `details_not_added` | Everything was uploaded, but some photos may lack a caption or the exact time from another copy |
| `export_failed` | An export stopped with an error |
| `immich_auth_failed` | Immich refused the connection |
| `immich_cli_missing` | The Immich command line tool is not installed |
| `immich_not_configured` | The Immich URL or key is missing |
| `no_processor_matched` | No processor recognizes the export |
| `no_upload_targets` | There is nothing to upload, for the whole run or for one export |
| `output_not_writable` | The output folder could not be created |
| `preprocessing_failed` | The export could not be prepared |
| `processor_not_in_export` | The processor chosen with `--processor` doesn't match the export |
| `tagging_failed` | Files were uploaded, but not tagged with their platform |
| `upload_check_failed` | Immich didn't say which files it has, or didn't take them into the album. The album is not complete |
| `upload_memory_failed` | the list of earlier uploads could not be used. The album is not complete |
| `upload_not_attempted` | Files were processed, but no upload was tried for them |
| `uploads_unfinished` | Uploads were still running an hour after processing, and were stopped |

## Reasons

`reason` in `run_finished` is set if the run could not start or ended unexpectedly: `input_not_found`, `input_not_a_folder`, `no_exports_found`, `unknown_processor`, `immich_unavailable`, `memory_unavailable` (the list of earlier uploads), `nothing_to_upload`, `copies_changed` (`--find-copies` found another number than `--move-to-trash` says), `trash_off` (Immich has no trash to move copies to), `immich_auth_failed` (with `--find-copies`, Immich refused the key), `unexpected_error`, or with `--check-uploaded` one of the reasons of `output_checked`.
