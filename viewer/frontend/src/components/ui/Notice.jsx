import { Button } from './Button';
import Icon from './Icon';
import styles from '../../styles/Notice.module.css';

/**
 * A short message in place, next to what it is about.
 *
 * @param {'info'|'warning'|'error'} tone - A warning says what to know before going on
 * @param {{label: string, onClick: function}} action - Optional button, such as Retry
 */
function Notice({ tone = 'info', action, children }) {
  const isError = tone === 'error';
  return (
    <div className={`${styles.notice} ${isError ? styles.error : ''}`} role={isError ? 'alert' : 'status'}>
      <Icon name={tone === 'info' ? 'check' : 'alert'} size={16} />
      <div className={styles.text}>{children}</div>
      {action && <Button variant="plain" onClick={action.onClick}>{action.label}</Button>}
    </div>
  );
}

export default Notice;
