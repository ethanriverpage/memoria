import { formatDateSeparator } from '../../utils/dateFormat';
import styles from '../../styles/DateSeparator.module.css';

/**
 * Centered date label above the first message of each day.
 */
export function DateSeparator({ timestamp, date }) {
  // Accept either a timestamp string or a date object
  const displayDate = formatDateSeparator(date || timestamp);

  if (!displayDate) {
    return null;
  }

  return (
    <h3 className={styles.dateSeparator}>{displayDate}</h3>
  );
}

export default DateSeparator;
