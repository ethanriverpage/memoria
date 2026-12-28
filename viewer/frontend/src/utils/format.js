/**
 * Formatting shared by all tabs: counts, sizes, durations and names.
 */

/** A count with its noun, such as "1 message" or "1,204 messages". */
export function plural(count, singular, pluralForm = `${singular}s`) {
  const number = count || 0;
  return `${number.toLocaleString()} ${number === 1 ? singular : pluralForm}`;
}

/** A file size such as "1.4 MB", or an empty string if unknown. */
export function formatFileSize(bytes) {
  if (!bytes) return '';
  const units = ['B', 'KB', 'MB', 'GB'];
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? size : size.toFixed(1)} ${units[unit]}`;
}

/** The length of a recording, such as "2:05". */
export function formatPlaybackTime(seconds) {
  if (!seconds || !Number.isFinite(seconds)) return '0:00';
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
}

/** How long something takes, such as "45s", "3m 20s" or "1h 5m". */
export function formatElapsed(totalSeconds) {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

const IDENTITY_TYPES = {
  phone: 'Phone',
  email: 'Email',
  username: 'Username',
  account_id: 'Account',
};

/** The label for a kind of identity. */
export function formatIdentityType(type) {
  return IDENTITY_TYPES[type] || type;
}

/**
 * The initials of a name: "MO" for "Maya Okafor". Empty for phone numbers and
 * other names that don't start with a letter.
 */
export function getInitials(name) {
  const words = (name || '').trim().split(/\s+/).filter((word) => /^\p{L}/u.test(word));
  if (!words.length || !/^\p{L}/u.test(name.trim())) return '';
  // Scripts without letter case, such as Chinese or Arabic, don't use initials
  const letters = words.map((word) => [...word][0]);
  const isCased = letters[0].toLowerCase() !== letters[0].toUpperCase();
  const last = letters[letters.length - 1];
  const useLast = isCased && letters.length > 1 && last.toLowerCase() !== last.toUpperCase();
  return (useLast ? letters[0] + last : letters[0]).toUpperCase();
}
