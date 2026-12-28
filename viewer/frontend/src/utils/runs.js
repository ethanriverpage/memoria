/**
 * What to say about runs of memoria.
 */

import { plural } from './format.js';

export const isActive = (run) => run.state === 'queued' || run.state === 'running';

/** Whether a run, or the check of its output, is still going to change. */
export const isChanging = (run) => isActive(run) || Boolean(run.is_checking);

export const isUploadProblem = (run) => ['incomplete', 'not_attempted'].includes(run.upload_result);

/** The exports of a run, such as "imessage-mac" or "imessage-mac and 2 more". */
export function getRunName({ exports: names }) {
  return names.length > 1 ? `${names[0]} and ${names.length - 1} more` : names[0];
}

const STATES = {
  queued: { label: 'Waiting', icon: 'clock' },
  running: { label: 'Running', busy: true },
  succeeded: { label: 'Processed', icon: 'check', tone: 'success' },
  failed: { label: 'Failed', icon: 'alert', tone: 'danger' },
  cancelled: { label: 'Cancelled', icon: 'close' },
  interrupted: { label: 'Interrupted', icon: 'alert', tone: 'danger' },
};

const UPLOAD_LABELS = {
  complete: ', uploaded',
  incomplete: ', upload incomplete',
  not_attempted: ', not uploaded',
};

/**
 * A run in a few words, for lists.
 *
 * @returns {{label: string, icon: string, busy: boolean, tone: 'success'|'danger'|undefined}}
 */
export function describeStatus(run) {
  const status = STATES[run.state];
  if (run.cancelling) return { ...status, label: 'Stopping' };
  if (run.files_missing && !isActive(run)) {
    return { label: `${describeMissingStatus(run, status)}, ${run.files_missing.toLocaleString()} missing`, icon: 'alert', tone: 'danger' };
  }
  if (run.upload_of) return describeUploadStatus(run, status);
  const label = status.label + (UPLOAD_LABELS[run.upload_result] || '');
  // Files that were processed but not uploaded are not what was asked for
  if (run.state === 'succeeded' && isUploadProblem(run)) {
    return { label, icon: 'alert', tone: 'danger' };
  }
  // Neither a success nor a failure
  if (run.state === 'succeeded' && run.files_set_aside) {
    const count = run.files_set_aside.toLocaleString();
    const done = run.upload ? 'Uploaded' : 'Processed';
    return { label: `${done}, ${count} ${run.upload ? 'left out' : 'set aside'}`, icon: 'alert' };
  }
  return { ...status, label };
}

/** What a run did before a check found files missing. */
function describeMissingStatus(run, status) {
  if (run.state === 'succeeded') return run.upload_result === 'complete' ? 'Uploaded' : status.label;
  return run.upload_of && run.state === 'failed' ? 'Upload incomplete' : status.label;
}

/** The same for a run that only uploads. */
function describeUploadStatus(run, status) {
  if (isActive(run)) {
    return { ...status, label: run.state === 'queued' ? 'Waiting to upload' : 'Uploading' };
  }
  if (run.state === 'succeeded') {
    return run.files_set_aside
      ? { label: `Uploaded, ${run.files_set_aside.toLocaleString()} left out`, icon: 'alert' }
      : { ...status, label: 'Uploaded' };
  }
  const result = run.upload_result === 'incomplete' ? 'upload incomplete' : 'not uploaded';
  return {
    ...status,
    label: run.state === 'failed'
      ? `${result[0].toUpperCase()}${result.slice(1)}` : `${status.label}, ${result}`,
  };
}

const FAILURES = {
  did_not_start: 'The run could not start',
  export_unavailable: 'The run could not start because an export is missing',
  input_not_found: 'The run could not start because an export is missing',
  input_not_a_folder: 'The run could not start because an export is not a folder',
  output_not_writable: "The run could not start because the output folder can't be written",
  output_missing: 'The upload could not start because the output is gone',
  not_enough_space: "The run could not start because there isn't enough free space",
  no_exports_found: 'The run found nothing to process',
  exports_failed: 'Some of the data could not be processed',
  stopped_unexpectedly: 'The run stopped unexpectedly',
  unexpected_error: 'The run stopped because of an unexpected error',
};

function describeFiles({ succeeded, failed }) {
  if (failed) return `Processed ${succeeded.toLocaleString()} of ${plural(succeeded + failed, 'file')}`;
  return succeeded ? `Processed ${plural(succeeded, 'file')}` : 'Found no files to process';
}

/** How many files went to Immich, or null if it isn't known. */
function countUploaded(uploads) {
  const files = uploads.filter(({ status }) => status === 'succeeded').map((item) => item.files);
  return files.includes(null) ? null : files.reduce((sum, count) => sum + count, 0);
}

/**
 * What the uploads found in Immich, in one phrase, such as "3,032 new, 18,471 already in
 * Immich". Null for runs that didn't compare their files with Immich.
 *
 * @param {Array} uploads - Albums of a run
 */
export function describeCounts(uploads) {
  const counted = uploads.filter((item) => item.new !== undefined);
  if (!counted.length || counted.length < uploads.length) return null;
  const sum = (key) => counted.reduce((total, item) => total + (item[key] || 0), 0);
  const parts = [`${sum('new').toLocaleString()} new`];
  if (sum('already_uploaded')) parts.push(`${sum('already_uploaded').toLocaleString()} already in Immich`);
  if (sum('in_trash')) parts.push(`${sum('in_trash').toLocaleString()} in Immich's trash`);
  if (sum('unsupported')) parts.push(`${sum('unsupported').toLocaleString()} of a type that Immich doesn't take`);
  const missing = sum('files') - ['new', 'already_uploaded', 'in_trash', 'unsupported']
    .reduce((total, key) => total + sum(key), 0);
  if (missing > 0) parts.push(`${missing.toLocaleString()} not uploaded`);
  return parts.join(', ');
}

function describeUpload({ files, uploads }) {
  const albums = plural(new Set(uploads.map(({ album }) => album)).size, 'album');
  const uploaded = countUploaded(uploads);
  if (uploaded === null || uploaded === files.succeeded) return `them to ${albums}`;
  return `${uploaded.toLocaleString()} of them to ${albums}`;
}

/**
 * How a finished run went, in a sentence that also covers its upload.
 *
 * Files that are missing in Immich are all that matters then. explainOutcome has the rest.
 */
export function describeOutcome(run) {
  const { files_missing: missing, files_expected: expected } = run;
  if (!missing) return describeRun(run);
  if (missing < expected) {
    return `${missing.toLocaleString()} of ${plural(expected, 'file')} ${are(missing)} missing in Immich.`;
  }
  return missing === 1
    ? 'The file is missing in Immich.' : `All ${plural(missing, 'file')} are missing in Immich.`;
}

const are = (count) => (count === 1 ? 'is' : 'are');

function describeRun(run) {
  const sentence = describeResult(run);
  const count = run.files_set_aside;
  if (!count || run.state !== 'succeeded') return sentence;
  return `${sentence} ${count.toLocaleString()} ${count === 1 ? 'was' : 'were'} ${run.upload ? 'left out' : 'set aside'} because of ${count === 1 ? 'a problem' : 'problems'}.`;
}

function describeResult(run) {
  if (run.upload_of) {
    const { uploads } = run.progress;
    if (run.state === 'succeeded') {
      const counts = describeCounts(uploads);
      if (counts) return `The upload ${run.files_missing ? 'reported' : 'is complete:'} ${counts}.`;
      const uploaded = countUploaded(uploads);
      const albums = plural(new Set(uploads.map(({ album }) => album)).size, 'album');
      return `Uploaded ${uploaded === null ? 'the files' : plural(uploaded, 'file')} to ${albums}.`;
    }
    if (run.state === 'failed' && !FAILURES[run.reason]) {
      return run.upload_result === 'incomplete'
        ? 'The upload is incomplete.' : 'Nothing was uploaded.';
    }
  }
  const { files } = run.progress;
  const result = run.upload_result;
  if (run.state === 'succeeded') {
    const processed = describeFiles(files);
    const counts = describeCounts(run.progress.uploads);
    if (result === 'complete' && counts) {
      return `${processed}, and the upload ${run.files_missing ? 'reported' : 'is complete:'} ${counts}.`;
    }
    if (result === 'complete') return `${processed} and uploaded ${describeUpload(run.progress)}.`;
    if (result === 'incomplete') return `${processed}, but the upload is incomplete.`;
    if (result === 'not_attempted') {
      return `${processed}, ${files.succeeded ? 'but' : 'so'} nothing was uploaded.`;
    }
    return files.succeeded ? `${processed} without uploading them.` : `${processed}.`;
  }

  let ended;
  if (run.state === 'failed') {
    ended = FAILURES[run.reason] || 'The run failed';
    if (run.reason === 'exports_failed' && !files.succeeded) {
      ended = 'The data could not be processed';
    }
  } else {
    const verb = run.state === 'cancelled' ? 'cancelled' : 'interrupted';
    ended = `The run was ${verb} before it ${run.started_at ? 'finished' : 'started'}`;
  }
  if (!run.started_at) return `${ended}.`;
  if (result === 'incomplete') return `${ended}, and the upload is incomplete.`;
  if (result === 'not_attempted') return `${ended}, and nothing was uploaded.`;
  return `${ended}.`;
}

const NO_FILES = 'There were no files to upload.';
const SOME_FAILED = 'Files that could not be processed were not uploaded.';

const UPLOAD_REASONS = {
  immich_not_configured:
    'The address or key of Immich is missing. Set both where the site runs, then {retry}.',
  immich_cli_missing:
    "The Immich command line tool isn't installed where the site runs. Install it, then {retry}.",
  immich_auth_failed:
    'Immich refused the connection. Check that it is running and that its address and key are right, then {retry}.',
  upload_failed:
    'Immich reported an error. Check that it is running and has free space, then {retry}.',
  upload_check_failed:
    "Immich didn't say which files it already has, so the upload stopped to avoid duplicates. Check that Immich is running and that its key has all permissions, then {retry}.",
  upload_memory_failed:
    "The list of earlier uploads couldn't be used, so the upload stopped to avoid duplicates. Check the file at UPLOAD_DATABASE_PATH and the free space where the site runs, then {retry}.",
  uploads_unfinished: 'The upload took too long and was stopped. To finish it, {retry}.',
  upload_not_attempted: 'Some processed files were not sent to Immich. To send them, {retry}.',
  processing_failed: SOME_FAILED,
  export_failed: SOME_FAILED,
  preprocessing_failed: SOME_FAILED,
  output_not_writable: NO_FILES,
  no_processor_matched: NO_FILES,
  processor_not_in_export: NO_FILES,
  no_upload_targets: NO_FILES,
};

/** Whether the output of a run can go to Immich without processing it again. */
export function canUploadAgain(run) {
  const later = run.later_upload;
  // A later upload can be complete and still leave files missing, says the check
  const isSettled = later && (
    isActive(later) || (later.upload_result === 'complete' && !run.upload_again?.missing)
  );
  return run.upload_again?.status === 'available' && !isSettled;
}

/** What to do about files that a check didn't find in Immich. */
function explainMissing(run) {
  const isUploading = run.later_upload && isActive(run.later_upload);
  if (!run.files_missing || isUploading) return null;
  // The reason of a failed upload already says so
  if (isUploadProblem(run) && UPLOAD_REASONS[run.upload_reason]?.includes('{retry}')) return null;
  if (canUploadAgain(run)) return 'Upload again to send what is missing.';
  if (run.upload_again?.status === 'output_missing') return null; // Said below
  return 'Run this export again to send what is missing.';
}

/**
 * The result of a check in one phrase.
 *
 * "Couldn't check" and "missing" have to look different: only the second is about files.
 *
 * @param {Object} check - Must be over
 * @returns {{title: string, icon: string, tone: 'success'|'danger'|undefined}}
 */
export function describeCheck({ state, status, reason, counts }) {
  if (state === 'cancelled') return { title: 'The check was cancelled before it finished', icon: 'close' };
  if (state === 'interrupted') return { title: "The check didn't finish", icon: 'close' };
  if (reason === 'nothing_to_check') return { title: 'There was nothing to check', icon: 'check' };
  if (!counts) return { title: "Couldn't check the archive", icon: 'close' };
  const { found, missing, in_trash: trashed, unreadable } = counts;
  if (status === 'missing') {
    return { title: `${plural(missing, 'file')} ${are(missing)} missing in Immich`, icon: 'alert', tone: 'danger' };
  }
  if (status !== 'complete') {
    return { title: `Couldn't check ${plural(unreadable, 'file')}`, icon: 'close' };
  }
  const total = found + trashed;
  if (!total) return { title: 'There are no files of a type that Immich takes', icon: 'check' };
  if (trashed) {
    return {
      title: `${found.toLocaleString()} of ${plural(total, 'file')} ${are(found)} in Immich, ${trashed.toLocaleString()} ${are(trashed)} in its trash`,
      icon: 'alert',
    };
  }
  return {
    title: total === 1 ? 'The file is in Immich' : `All ${plural(total, 'file')} are in Immich`,
    icon: 'check',
    tone: 'success',
  };
}

/** What a check found besides its main result. */
export function listCheckDetails(counts) {
  const problems = counts.missing || counts.unreadable;
  return [
    { label: 'In Immich', count: problems ? counts.found : 0 },
    {
      label: "In Immich's trash",
      detail: 'Immich deletes them after a while. Restore them there to keep them.',
      count: counts.in_trash,
    },
    {
      label: "Couldn't be read",
      detail: 'It isn\'t known whether they are in Immich.',
      count: counts.missing ? counts.unreadable : 0,
    },
    {
      label: 'Not in the album of this export',
      detail: 'They are in Immich, but outside the album.',
      count: counts.not_in_album,
    },
    {
      label: 'Album not checked',
      detail: 'Several exports were processed together.',
      count: counts.album_unknown,
    },
    {
      label: "Of a type that Immich doesn't take",
      detail: 'They are only in the output.',
      count: counts.unsupported,
    },
  ].filter(({ count }) => count > 0);
}

/** A check for screen readers. Changes only when there is something new to say. */
export function announceCheck(check) {
  if (!check) return '';
  if (check.cancelling) return 'Stopping the check';
  if (check.state === 'queued') return 'The archive check is waiting';
  return check.state === 'running' ? 'Checking the archive' : describeCheck(check).title;
}

function explainUpload(run) {
  if (!run.started_at || !isUploadProblem(run)) return null;
  const retry = run.upload_again?.status === 'available' ? 'upload again' : 'run this export again';
  return UPLOAD_REASONS[run.upload_reason]?.replace('{retry}', retry);
}

/** What else to know about a finished run, and what to do next. */
export function explainOutcome(run) {
  const uploadReason = explainUpload(run);
  return [
    run.files_missing > 0 && describeRun(run),
    run.message,
    // Goes without saying if nothing was uploaded at all
    (uploadReason !== SOME_FAILED || run.upload_result === 'incomplete') && uploadReason,
    explainMissing(run),
    run.files_set_aside > 0
      && 'Files with problems are in the "issues/failed-processing" folders of the output. They are never uploaded.',
    run.upload_again?.status === 'output_missing' && run.reason !== 'output_missing'
      && "The output is no longer in the output folder, so it can't be uploaded again. Run the export again to make a new one.",
    run.output_is_partial
      && 'The output is only partial. Its folder has what was made until then, so don\'t rely on it as a full copy.',
  ].filter(Boolean);
}

/** What a run is doing now: {title, done, total, announcement}. Titles change often. */
export function describeActivity(run) {
  if (run.cancelling) return { title: 'Stopping', announcement: 'Stopping the run' };
  if (run.state === 'queued') return { title: 'Waiting', announcement: 'The run is waiting' };
  const { current, uploads } = run.progress;
  if (current) {
    const { processor, action, done, total } = current;
    return {
      title: processor ? `${processor}: ${action}` : action,
      done,
      total,
      announcement: processor ? `Processing ${processor}` : action,
    };
  }
  const upload = uploads.find(({ status }) => status === 'running');
  if (upload) {
    const title = `Uploading to ${upload.album}`;
    return { title, announcement: title };
  }
  return { title: 'Preparing', announcement: 'Preparing' };
}

/** Add up problems with the same reason, most frequent first. */
export function groupProblems(problems) {
  const groups = new Map();
  for (const { reason, count, processors } of problems) {
    const group = groups.get(reason) || { reason, count: 0, processors: [] };
    group.count += count;
    group.processors = [...new Set([...group.processors, ...processors])];
    groups.set(reason, group);
  }
  return [...groups.values()].sort((a, b) => b.count - a.count);
}
