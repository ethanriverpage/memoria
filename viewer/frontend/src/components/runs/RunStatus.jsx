import { Spinner } from '../ui/Button';
import Icon from '../ui/Icon';
import styles from '../../styles/Runs.module.css';

/** The icon for how a run is doing. Decorative: say it in words next to it. */
export function StatusIcon({ status: { icon, busy, tone }, size = 18 }) {
  return (
    <span className={`${styles.statusIcon} ${tone ? styles[tone] : ''}`}>
      {busy ? <Spinner /> : <Icon name={icon} size={size} />}
    </span>
  );
}

/** A status from utils/runs in a few words. */
export function Status({ status }) {
  return (
    <span className={styles.status}>
      {(status.icon || status.busy) && <StatusIcon status={status} size={14} />}
      {status.label}
    </span>
  );
}
