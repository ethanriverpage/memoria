/**
 * Date formatting utilities for message display.
 * Provides consistent date/time formatting across the viewer UI.
 */

import {
  format,
  parseISO,
  isToday,
  isYesterday,
  isThisWeek,
  isThisYear,
  isFuture,
  isSameDay,
} from 'date-fns';

/**
 * Parse a date string or Date object safely.
 * @param {string|Date} date - Date to parse
 * @returns {Date} Parsed Date object
 */
function safeParseDate(date) {
  if (!date) return new Date();
  if (date instanceof Date) return date;
  try {
    return parseISO(date);
  } catch {
    return new Date(date);
  }
}

/**
 * Format timestamp for sidebar preview (relative time).
 * Shows: "3:45 PM" (today), "Yesterday", "Monday", "Jan 15", or "Jan 15, 2024"
 * @param {string|Date} date - Timestamp to format
 * @returns {string} Formatted relative time
 */
export function formatRelativeTime(date) {
  try {
    const d = safeParseDate(date);

    if (isToday(d)) {
      return format(d, 'h:mm a');
    }
    if (isYesterday(d)) {
      return 'Yesterday';
    }
    if (isThisWeek(d) && !isFuture(d)) {
      return format(d, 'EEEE'); // "Monday", "Tuesday", etc.
    }

    // "Jan 15", or "Jan 15, 2024" in another year
    return format(d, isThisYear(d) ? 'MMM d' : 'MMM d, yyyy');
  } catch {
    return '';
  }
}

/**
 * Format timestamp for message bubble.
 * Shows time in 12-hour format: "3:45 PM"
 * @param {string|Date} date - Timestamp to format
 * @returns {string} Formatted time
 */
export function formatMessageTime(date) {
  try {
    const d = safeParseDate(date);
    return format(d, 'h:mm a');
  } catch {
    return '';
  }
}

/**
 * Format date for date separator between message groups.
 * Shows: "Today", "Yesterday", "Monday", or "January 15, 2024"
 * @param {string|Date} date - Date to format
 * @returns {string} Formatted date for separator
 */
export function formatDateSeparator(date) {
  try {
    const d = safeParseDate(date);

    if (isToday(d)) {
      return 'Today';
    }
    if (isYesterday(d)) {
      return 'Yesterday';
    }
    if (isThisWeek(d) && !isFuture(d)) {
      return format(d, 'EEEE'); // Day name
    }
    if (isThisYear(d)) {
      return format(d, 'EEEE, MMMM d'); // "Monday, January 15"
    }

    return format(d, 'EEEE, MMMM d, yyyy'); // "Monday, January 15, 2024"
  } catch {
    return '';
  }
}

/**
 * Check if a date separator should be shown between two messages:
 * before the first one, and whenever the calendar day changes.
 *
 * @param {string|Date|null} prevDate - Previous message timestamp
 * @param {string|Date} currDate - Current message timestamp
 * @returns {boolean} Whether to show separator
 */
export function shouldShowDateSeparator(prevDate, currDate) {
  if (!prevDate) return true;

  try {
    const prev = safeParseDate(prevDate);
    const curr = safeParseDate(currDate);
    return !isSameDay(prev, curr);
  } catch {
    return false;
  }
}

/**
 * Format a full timestamp for tooltips or details.
 * Shows: "Tuesday, July 17th, 2018 11:12:58 PM"
 * @param {string|Date} date - Timestamp to format
 * @returns {string} Full formatted timestamp
 */
export function formatFullTimestamp(date) {
  try {
    const d = safeParseDate(date);
    return format(d, "EEEE, MMMM do, yyyy h:mm:ss a");
  } catch {
    return '';
  }
}

/**
 * Format a date range for display (e.g., conversation date range).
 * @param {string|Date} startDate - Start of range
 * @param {string|Date} endDate - End of range
 * @returns {string} Formatted date range
 */
export function formatDateRange(startDate, endDate) {
  try {
    const start = safeParseDate(startDate);
    const end = safeParseDate(endDate);

    const startStr = format(start, 'MMM d, yyyy');
    const endStr = format(end, 'MMM d, yyyy');

    if (startStr === endStr) {
      return startStr;
    }

    return `${startStr} - ${endStr}`;
  } catch {
    return '';
  }
}

/**
 * Format date for compact display (e.g., "Jan 15, 2024").
 * @param {string|Date} date - Date to format
 * @returns {string} Formatted date string
 */
export function formatDateShort(date) {
  if (!date) return '-';
  try {
    const d = safeParseDate(date);
    return format(d, 'MMM d, yyyy');
  } catch {
    return '-';
  }
}

/**
 * Check if two timestamps are within the same minute.
 * Used to hide redundant timestamps on consecutive messages.
 * @param {string|Date} date1 - First timestamp
 * @param {string|Date} date2 - Second timestamp
 * @returns {boolean} Whether both timestamps are in the same minute
 */
export function isSameMinute(date1, date2) {
  if (!date1 || !date2) return false;
  try {
    const d1 = safeParseDate(date1);
    const d2 = safeParseDate(date2);
    return (
      d1.getFullYear() === d2.getFullYear() &&
      d1.getMonth() === d2.getMonth() &&
      d1.getDate() === d2.getDate() &&
      d1.getHours() === d2.getHours() &&
      d1.getMinutes() === d2.getMinutes()
    );
  } catch {
    return false;
  }
}

/**
 * Format a date with its time, such as "Jan 5, 3:04 PM".
 *
 * @param {string|Date} date - The date to format
 * @returns {string}
 */
export const formatDateAndTime = (date) => `${formatDateShort(date)}, ${formatMessageTime(date)}`;
