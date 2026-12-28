/**
 * What the page says about writing contact names into captions.
 */
import { plural } from './format.js';

const WORK = {
  preview: 'Checking captions',
  preview_undo: 'Checking captions',
  apply: 'Changing captions',
  undo: 'Putting captions back',
};

/** Whether a job is still going on. */
export function isCaptionJobActive(job) {
  return ['starting', 'running', 'waiting'].includes(job?.state);
}

/** What a job is doing now. */
export function describeCaptionWork(job) {
  if (job.state === 'starting') return 'Starting';
  if (job.state === 'waiting') return 'Waiting for an upload to finish';
  return WORK[job.action];
}

/**
 * How a job ended.
 *
 * @returns {{icon: string, title: string, detail: string|null}|null} Null if nothing ended
 */
export function describeCaptionResult(job) {
  if (!job || isCaptionJobActive(job)) return null;
  const { action, state, counts, message } = job;
  const writes = action === 'apply' || action === 'undo';
  const done = `${plural(job.changed, 'caption')} ${action === 'undo' ? 'put back' : 'changed'}`;
  if (state === 'failed') {
    return {
      icon: 'alert',
      title: writes ? `Failed, ${done}` : "Couldn't check captions",
      detail: message || null,
    };
  }
  if (state === 'cancelled') {
    return { icon: 'close', title: writes ? `Stopped, ${done}` : 'Stopped', detail: null };
  }
  if (counts.failed > 0) {
    return { icon: 'alert', title: done, detail: `${counts.failed.toLocaleString()} failed` };
  }
  if (writes) return { icon: 'check', title: done, detail: null };
  return {
    icon: counts.changes > 0 ? 'edit' : 'check',
    title: counts.changes > 0
      ? `${counts.changes.toLocaleString()} of ${plural(counts.captions, 'caption')} would change`
      : 'All captions are up to date',
    detail: null,
  };
}

/** Whether the last job was a preview that found something, with the same option. */
export function canApplyPreview(job, matchNames) {
  return job?.action === 'preview' && job.state === 'finished'
    && job.counts.changes > 0 && job.match_names === matchNames;
}
