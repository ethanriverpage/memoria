/**
 * What to say about runs of memoria.
 */

import { plural } from './format.js';

export const isActive = (run) => run.state === 'queued' || run.state === 'running';

/** Whether there is something to do with an export from the API. */
export const canRun = (item) => (
  !item.is_checking && Boolean(item.messages || item.can_process)
);

/** Whether a run, or a check of its output, is still going to change. */
export const isChanging = (run) => (
  isActive(run) || Boolean(run.is_checking || run.is_cleaning_up)
);

export const isUploadProblem = (run) => ['incomplete', 'not_attempted'].includes(run.upload_result);

/** The exports of a run, such as "imessage-mac" or "imessage-mac and 2 more". */
export function getRunName({ exports: names, upload_of: uploadOf }) {
  if (!names.length && uploadOf) return 'Matched Snapchat videos';
  if (!names.length) return 'Import'; // An old one that only had contacts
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

/** Whether a run adds nothing but files with contacts, which are listed on their own. */
export const isContactsRun = ({ exports: names }) => (
  names.length > 0 && names.every((name) => name.toLowerCase().endsWith('.vcf'))
);

/** What was added to the viewer, such as "1,204 added". */
function describeAdded({ added, contacts_added: contacts, contacts_updated: updated }, isContacts) {
  if (isContacts && !contacts) return updated ? `${plural(updated, 'contact')} updated` : 'No new contacts';
  if (added || !contacts) return added ? `${added.toLocaleString()} added` : 'Nothing new';
  return `${plural(contacts, 'contact')} added`;
}

const isUnfinished = (part) => part.state === 'failed' || part.state === 'interrupted';

/**
 * A run in a few words, for lists.
 *
 * @returns {{label: string, icon: string, busy: boolean, tone: 'success'|'danger'|undefined}}
 */
export function describeStatus(run) {
  const { messages } = run;
  if (!messages) return describeFilesStatus(run);
  if (isActive(run)) {
    const status = describeFilesStatus(run);
    return messages.state === 'running' && !run.cancelling
      ? { ...status, label: isContactsRun(run) ? 'Adding contacts' : 'Adding to the viewer' } : status;
  }
  if (!run.process) return describeMessages(messages, isContactsRun(run));
  // Neither part may hide how the other one went
  const status = describeFilesStatus(run);
  if (isUnfinished(messages) && run.state !== 'failed') {
    return { label: `${status.label}, not added to the viewer`, icon: 'alert', tone: 'danger' };
  }
  if (run.state === 'succeeded' && messages.failed) {
    return { label: `${status.label}, ${describeFailed(messages)}`, icon: 'alert', tone: status.tone === 'danger' ? 'danger' : undefined };
  }
  if (run.state === 'succeeded' || messages.state !== 'succeeded') return status;
  const label = run.state === 'failed' ? 'Processing failed' : status.label;
  return { ...status, label: `${label}, added to the viewer` };
}

const describeFailed = ({ failed }) => `${failed.toLocaleString()} not added to the viewer`;

/** The same for the viewer alone, or for the contacts of a file with contacts. */
export function describeMessages(messages, isContacts = false) {
  const status = STATES[messages.state];
  if (messages.state === 'running') return { ...status, label: 'Adding' };
  if (messages.state !== 'succeeded') return status;
  const label = describeAdded(messages, isContacts);
  return messages.failed
    ? { label: `${label}, ${messages.failed.toLocaleString()} failed`, icon: 'alert' }
    : { ...status, label };
}

/** What the viewer has of an export, from the list of exports. */
export function describeExportMessages({
  platforms, added, is_complete: isComplete, last_run: lastRun,
}) {
  const isContacts = platforms.includes('contacts');
  const last = lastRun?.messages;
  if (last && (isActive(last) || isUnfinished(last))) return describeMessages(last);
  // The number of contacts says nothing about this file
  const isAdded = added !== null && (!isContacts || last?.state === 'succeeded');
  if (!isAdded) return last?.state === 'cancelled' ? describeMessages(last) : { label: 'Not added' };
  let label = added ? `${added.toLocaleString()} added` : 'Nothing new';
  if (last?.failed) return { label: `${label}, ${last.failed.toLocaleString()} failed`, icon: 'alert' };
  if (isContacts) label = 'Added';
  // It was added by a version that couldn't show everything in it
  if (!isComplete && last?.state !== 'cancelled') return { label: `${label}, more available` };
  return last?.state === 'cancelled'
    ? { ...STATES.cancelled, label: `${label}, cancelled` } : { ...STATES.succeeded, label };
}

/** The same for the photos and videos of an export. */
export function describeExportFiles(lastRun) {
  if (!lastRun) return { label: 'Not processed' };
  // The messages go first
  const isWaiting = lastRun.messages && isActive(lastRun.messages) && !lastRun.cancelling;
  return describeFilesStatus(isWaiting ? { ...lastRun, state: 'queued' } : lastRun);
}

/** The same for what memoria does with the files. */
function describeFilesStatus(run) {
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
  if (run.state === 'succeeded' && countLost(run)) {
    return { label: `${label}, ${describeLost(run)}`, icon: 'alert' };
  }
  if (run.state === 'succeeded' && run.files_set_aside) {
    const count = run.files_set_aside.toLocaleString();
    const done = run.upload ? 'Uploaded' : 'Processed';
    return { label: `${done}, ${count} ${run.upload ? 'left out' : 'set aside'}`, icon: 'alert' };
  }
  return { ...status, label };
}

/** Files that nothing is known about, or folders that could have some. */
export const countLost = (run) => (run.files_unaccounted || 0) + (run.folders_unreadable || 0);

function describeLost({ files_unaccounted: files, folders_unreadable: folders }) {
  return files
    ? `${files.toLocaleString()} not accounted for` : `${plural(folders, 'folder')} unreadable`;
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
  did_not_start: "Couldn't start",
  export_unavailable: "Couldn't start",
  input_not_found: "Couldn't start",
  input_not_a_folder: "Couldn't start",
  output_not_writable: "Couldn't start",
  output_missing: "Couldn't start",
  not_enough_space: "Couldn't start",
  no_exports_found: 'Nothing to process',
  processing_off: "Couldn't start",
  exports_failed: "Some data couldn't be processed",
  stopped_unexpectedly: 'Stopped unexpectedly',
  unexpected_error: 'Stopped by an error',
};

function describeFiles({ succeeded, failed }) {
  if (failed) return `Processed ${succeeded.toLocaleString()} of ${plural(succeeded + failed, 'file')}`;
  return succeeded ? `Processed ${plural(succeeded, 'file')}` : 'No files found';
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

/** How a finished run went, in a few words. The sections below have the numbers. */
export function describeOutcome(run) {
  const { messages } = run;
  if (!messages) return describeFilesOutcome(run);
  if (!run.process) {
    if (run.state === 'succeeded') return describeMessages(messages, isContactsRun(run)).label;
    if (run.state !== 'failed') {
      return run.started_at ? STATES[run.state].label : 'Cancelled before it started';
    }
    return FAILURES[run.reason]
      || (isContactsRun(run) ? "The contacts couldn't be added" : "Couldn't add it to the viewer");
  }
  let outcome = describeFilesOutcome(run);
  // Such as an export that is gone
  if (isUnfinished(messages) && run.reason && messages.reason === run.reason) return outcome;
  if (outcome === "Couldn't start") outcome = "Couldn't process the files";
  if (isUnfinished(messages)) return `${outcome}, not added to the viewer`;
  if (run.state === 'succeeded' && messages.failed) return `${outcome}, ${describeFailed(messages)}`;
  return run.state !== 'succeeded' && messages.state === 'succeeded'
    ? `${outcome}, added to the viewer` : outcome;
}

function describeFilesOutcome(run) {
  const { files_missing: missing, files_expected: expected } = run;
  if (missing === 1 && expected === 1) return 'The file is missing in Immich';
  if (missing) {
    const count = missing < expected ? `${missing.toLocaleString()} of` : 'All';
    return `${count} ${plural(expected, 'file')} ${are(missing)} missing in Immich`;
  }
  if (run.state === 'succeeded') return describeSuccess(run);
  if (run.upload_of && run.state === 'failed' && !FAILURES[run.reason]) {
    return run.upload_result === 'incomplete' ? 'Upload incomplete' : 'Nothing was uploaded';
  }

  let ended = STATES[run.state].label;
  if (run.state === 'failed') {
    ended = FAILURES[run.reason] || 'The run failed';
    if (run.reason === 'exports_failed' && !run.progress.files.succeeded) {
      ended = "The data couldn't be processed";
    }
  } else if (!run.started_at) {
    return `${ended} before it started`;
  }
  if (!run.started_at) return ended;
  if (run.upload_result === 'incomplete') return `${ended}, upload incomplete`;
  return run.upload_result === 'not_attempted' ? `${ended}, nothing uploaded` : ended;
}

const are = (count) => (count === 1 ? 'is' : 'are');

const UPLOAD_OUTCOMES = {
  complete: 'Upload complete',
  incomplete: 'Upload incomplete',
  not_attempted: 'Nothing was uploaded',
};

function describeSuccess(run) {
  const { files } = run.progress;
  const upload = (files.total || run.upload_of) && UPLOAD_OUTCOMES[run.upload_result];
  const parts = [upload || describeFiles(files)];
  if (upload && files.failed) parts.push(`${files.failed.toLocaleString()} failed`);
  if (countLost(run)) parts.push(describeLost(run));
  if (run.files_set_aside) {
    parts.push(`${run.files_set_aside.toLocaleString()} ${run.upload ? 'left out' : 'set aside'}`);
  }
  return parts.join(', ');
}

export const OUTPUT_GONE = 'The output is gone.';

const UPLOAD_REASONS = {
  immich_not_configured: "Immich isn't set up. Connect it in Settings.",
  immich_cli_missing: "The Immich command line tool isn't installed.",
  immich_auth_failed: 'Immich refused the connection. Check its address and key.',
  upload_failed: 'Immich reported an error. Check that it is running and has free space.',
  upload_check_failed: "Immich didn't say which files it has. Check the permissions of its key.",
  upload_memory_failed: "The list of earlier uploads can't be used. Check UPLOAD_DATABASE_PATH.",
  uploads_unfinished: 'The upload took too long.',
  no_upload_targets: 'There were no files to upload.',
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

/** The files that the main result of a check is about, if any: missing or unreadable. */
export function getCheckKind({ status, counts }) {
  if (status === 'missing') return 'missing';
  return status === 'unchecked' && counts?.unreadable ? 'unreadable' : null;
}

/** What a check found besides its main result. Files with a kind can be listed. */
export function listCheckDetails(counts) {
  return [
    { label: "In Immich's trash", count: counts.in_trash },
    { label: "Couldn't be read", kind: 'unreadable', count: counts.missing ? counts.unreadable : 0 },
    { label: 'Not in the album', kind: 'not_in_album', count: counts.not_in_album },
    { label: 'Album not checked', count: counts.album_unknown },
    { label: "Of a type that Immich doesn't take", count: counts.unsupported },
  ].filter(({ count }) => count > 0);
}

/** What a check that isn't over is doing. */
export function describeCheckActivity(check) {
  if (check.cancelling) return 'Stopping the check';
  return check.state === 'queued' ? 'Waiting to check the archive' : 'Checking the archive';
}

/** The same for a search for copies in Immich, or for moving them. */
export function describeCopiesActivity({ state, cancelling, expected }) {
  if (cancelling) return 'Stopping';
  if (expected === null) return state === 'queued' ? 'Waiting to look for copies' : 'Looking for copies';
  return state === 'queued' ? 'Waiting to move copies' : 'Moving copies to the trash';
}

const countCopies = (count) => plural(count, 'copy', 'copies');

/**
 * What became of a search for copies in Immich, or of moving them.
 *
 * @param {Object} copies - Must be over
 * @returns {{title: string, detail: string|undefined, icon: string, tone: 'success'|undefined}}
 */
export function describeCopies({ state, reason, counts, expected, started_at: startedAt }) {
  const isMove = expected !== null;
  if (!counts) {
    let title = isMove ? "Couldn't move the copies" : "Couldn't look for copies";
    if (state === 'cancelled') title = isMove ? 'Moving was cancelled' : 'The search was cancelled';
    if (state === 'interrupted') title = isMove ? "Moving didn't finish" : "The search didn't finish";
    // Nobody knows how far it came
    const isPartial = isMove && startedAt && state !== 'failed';
    return {
      title,
      detail: isPartial ? 'Some copies may be in the trash of Immich already.' : undefined,
      icon: 'close',
    };
  }
  const { extra, moved } = counts;
  if (isMove && reason !== 'copies_changed') {
    if (moved === extra) {
      return { title: `${countCopies(moved)} moved to the trash of Immich`, icon: 'check', tone: 'success' };
    }
    return {
      title: `${moved.toLocaleString()} of ${countCopies(extra)} moved to the trash of Immich`,
      detail: 'Check that the key has the asset.delete permission, and look for copies again.',
      icon: 'alert',
    };
  }
  if (!extra) return { title: 'No copies to move', icon: 'check' };
  return { title: `${countCopies(extra)} can be moved to the trash`, icon: 'alert' };
}

const COPIES_LEFT = {
  other_time: 'From another minute',
  live_photo: 'Part of a Live Photo',
  marked: 'Favorite, archived, stacked, edited or rated',
  other_details: 'With details that the other one lacks',
  not_ready: 'Not read by Immich yet',
};

/** How many copies stay in Immich for each reason: [{label, count}]. */
export function listCopiesLeft(counts) {
  return Object.entries(COPIES_LEFT)
    .map(([key, label]) => ({ label, count: counts?.left?.[key] || 0 }))
    .filter(({ count }) => count > 0);
}

/** Copies for screen readers, like announceCheck. */
export function announceCopies(copies) {
  if (!copies) return '';
  return isActive(copies) ? describeCopiesActivity(copies) : describeCopies(copies).title;
}

/** A check for screen readers. Changes only when there is something new to say. */
export function announceCheck(check) {
  if (!check) return '';
  if (check.cancelling) return 'Stopping the check';
  if (check.state === 'queued') return 'The archive check is waiting';
  return check.state === 'running' ? 'Checking the archive' : describeCheck(check).title;
}

/** What the headline of a finished run doesn't say. The buttons say what to do next. */
export function explainOutcome(run) {
  const isGone = run.upload_again?.status === 'output_missing' && run.reason !== 'output_missing';
  return [
    run.message,
    run.started_at && isUploadProblem(run) && UPLOAD_REASONS[run.upload_reason],
    isGone && OUTPUT_GONE,
  ].filter(Boolean);
}

const PHASES = {
  waiting: 'Waiting for the database',
  scanning: 'Looking through the export',
  clearing: 'Emptying the viewer',
  loading_cache: 'Preparing',
  importing: 'Adding to the viewer',
  finalizing: 'Finishing up',
  matching_contacts: 'Matching contacts',
  importing_contacts: 'Adding contacts',
  complete: 'Finishing up',
};

/** What to do with the exports of a run, such as "Add to the viewer and process". */
export function describeTask(run) {
  if (run.upload_of) return run.upload_of === run.id ? 'Upload' : 'Upload again';
  const files = run.upload ? 'Process and upload' : 'Process only';
  if (!run.messages) return files;
  if (!run.process) return isContactsRun(run) ? 'Add contacts' : 'Add to the viewer';
  return run.upload ? 'Add to the viewer, process and upload' : 'Add to the viewer and process';
}

/** What a run is doing now: {title, done, total, announcement}. Titles change often. */
export function describeActivity(run) {
  if (run.cancelling) return { title: 'Stopping', announcement: 'Stopping the run' };
  if (run.state === 'queued') return { title: 'Waiting', announcement: 'The run is waiting' };
  if (run.messages?.state === 'running') {
    const { phase, done, total } = run.messages.current || {};
    return {
      title: PHASES[phase] || 'Preparing',
      // The total is an estimate, which some exports don't have
      ...(phase === 'importing' && { done, total: Math.max(total, done) }),
      announcement: isContactsRun(run) ? 'Adding contacts' : 'Adding to the viewer',
    };
  }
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

/** Paths by folder: [{folder, files: [{name, count}]}]. The folder is '' if it isn't known. */
export function groupFiles(paths) {
  const folders = new Map();
  for (const path of paths) {
    const end = path.lastIndexOf('/');
    const folder = path.slice(0, Math.max(end, 0));
    const name = path.slice(end + 1);
    if (!folders.has(folder)) folders.set(folder, new Map());
    const names = folders.get(folder);
    names.set(name, (names.get(name) || 0) + 1);
  }
  return [...folders].map(([folder, names]) => ({
    folder,
    files: [...names].map(([name, count]) => ({ name, count })),
  }));
}

/** Add up problems with the same reason, most frequent first. */
export function groupProblems(problems) {
  const groups = new Map();
  for (const { kind, reason, count, processors } of problems) {
    const group = groups.get(reason) || { reason, count: 0, processors: [], hasFiles: false };
    // The others are about a whole export
    group.hasFiles ||= kind !== 'failed_export';
    group.count += count;
    group.processors = [...new Set([...group.processors, ...processors])];
    groups.set(reason, group);
  }
  return [...groups.values()].sort((a, b) => b.count - a.count);
}

/**
 * What to do with exports unless the user chooses something else.
 *
 * @param {Array} exports - From the API
 * @param {Object} wanted - The parts of an earlier run. Without it, what hasn't been done.
 * @param {boolean} canUpload - Whether Immich is configured
 * @returns {{messages: boolean, process: boolean, upload: boolean}}
 */
export function chooseDefaults(exports, wanted, canUpload) {
  const withMessages = exports.filter((item) => item.messages);
  const withFiles = exports.filter((item) => item.can_process);
  let messages = wanted?.messages
    ?? withMessages.some((item) => describeExportMessages(item.messages).tone !== 'success');
  let process = wanted?.process ?? withFiles.some((item) => item.last_run?.state !== 'succeeded');
  messages &&= withMessages.length > 0;
  process &&= withFiles.length > 0;
  if (!messages && !process) {
    messages = withMessages.length > 0;
    process = withFiles.length > 0;
  }
  return { messages, process, upload: Boolean(wanted?.upload && process && canUpload) };
}

/** How many of the chosen exports a step is for. Null if it is all of them. */
export const countParts = (count, total) => (
  count < total ? `${count.toLocaleString()} of ${plural(total, 'export')}` : null
);
