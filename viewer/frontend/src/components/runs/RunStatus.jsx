import { describeStatus } from '../../utils/runs';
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

/** How a run is doing, in a few words. */
export function RunStatus({ run }) {
  const status = describeStatus(run);
  return (
    <span className={styles.status}>
      <StatusIcon status={status} size={14} />
      {status.label}
    </span>
  );
}
