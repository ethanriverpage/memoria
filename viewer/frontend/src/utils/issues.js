/**
 * What to say about files that runs couldn't process.
 */

import { formatFileSize, plural } from './format.js';

const KINDS = {
  unmatched_media: 'Unmatched media',
  not_accounted: 'Not accounted for',
  failed_file: "Couldn't be processed",
  missing_media: 'Missing from the export',
};

export const getKindName = (kind) => KINDS[kind];

/** Whether a file can be shown as a picture in a grid. */
export const isVisual = (file) => file.has_file && ['image', 'video'].includes(file.media_type);

const isEmpty = ({ total }) => total === 0;

/**
 * What to say if there is nothing in the list. "No issues" needs a check that found none.
 *
 * @param {Object} data - Counts from the API
 * @param {boolean} isFiltered - Whether filters hide some
 * @param {boolean} isReviewed - Whether only reviewed ones are shown
 * @returns {{icon: string, title: string}|null} Null if there are issues
 */
export function describeEmpty(data, isFiltered, isReviewed) {
  if (!isEmpty(data)) return null;
  if (isFiltered) return { title: 'No matches' };
  if (isReviewed) return { title: 'Nothing reviewed yet' };
  if (data.is_reading) return { icon: 'clock', title: 'Reading the reports' };
  if (data.has_checks && !data.unchecked.length) return { icon: 'check', title: 'No issues' };
  if (data.has_checks) return { icon: 'check', title: 'No issues in the exports that were checked' };
  return { icon: 'clock', title: data.unchecked.length ? 'Not checked yet' : 'Nothing processed yet' };
}

const REASONS_LEFT_OUT = {
  emoji: 'emoji or sticker',
  hidden: 'hidden file',
  link_preview: 'link preview',
  other_program: 'file of another program',
  page_icon: 'page icon',
  profile_picture: 'profile picture',
  thumbnail: 'thumbnail',
  unused_overlay: 'unused overlay',
};

/** The files that a run left out on purpose: {total, detail}. */
export function describeLeftOut(accounts = []) {
  const counts = {};
  for (const { left_out: leftOut } of accounts) {
    for (const [reason, count] of Object.entries(leftOut || {})) {
      counts[reason] = (counts[reason] || 0) + count;
    }
  }
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  return {
    total: entries.reduce((sum, [, count]) => sum + count, 0),
    detail: entries
      .map(([reason, count]) => (reason === 'other_program'
        ? plural(count, 'file of another program', 'files of other programs')
        : plural(count, REASONS_LEFT_OUT[reason] || 'other file')))
      .join(', '),
  };
}

/** The details of a file as [label, value], without those that aren't known. */
export function listDetails(file, formatDate) {
  return [
    ['Name', file.name],
    ['Export', file.export],
    ['Folder', file.folder],
    // That of the export can be the day it was made
    ['File date', file.file_date && formatDate(file.file_date)],
    ['Size', formatFileSize(file.size)],
  ].filter(([, value]) => value);
}
