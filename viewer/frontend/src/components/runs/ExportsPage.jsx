import { formatRelativeTime } from '../../utils/dateFormat';
import { isActive } from '../../utils/runs';
import { Button, IconButton } from '../ui/Button';
import { Checkbox } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import { BackButton } from '../ui/ListDetail';
import { EmptyState, ErrorState, ListSkeleton } from '../ui/StateView';
import { RunStatus } from './RunStatus';
import styles from '../../styles/Runs.module.css';

/** What an export has, and how its last run went. */
function ExportDetail({ processors, last_run: lastRun }) {
  if (!processors.length) return 'Not recognized';
  return (
    <>
      <span className={styles.line}>{processors.join(', ')}</span>
      {lastRun ? (
        <a className={styles.lastRun} href={`#runs?run=${lastRun.id}`}>
          <RunStatus run={lastRun} />
          <span>{formatRelativeTime(lastRun.created_at)}</span>
        </a>
      ) : 'Not run yet'}
    </>
  );
}

/**
 * The exports, to run one or several.
 *
 * @param {Object} exports - From useLoad
 * @param {string[]} selected - Names of the exports to run together
 * @param {function} onSelect - Called with the new names
 * @param {function} onRun - Called with the exports to run
 * @param {function} onBack - Goes to the list of runs, on a phone
 */
function ExportsPage({ exports, selected, onSelect, onRun, onBack }) {
  const items = exports.data?.exports || [];
  const isKnown = ({ processors }) => processors.length > 0;
  const canRun = (item) => isKnown(item) && !(item.last_run && isActive(item.last_run));
  const chosen = items.filter((item) => canRun(item) && selected.includes(item.name));

  const toggle = (name) => onSelect(
    selected.includes(name) ? selected.filter((other) => other !== name) : [...selected, name]
  );

  let content;
  if (exports.error) {
    content = (
      <ErrorState title="Couldn't load the exports" error={exports.error} onRetry={exports.reload} />
    );
  } else if (!exports.data) {
    content = <ListSkeleton rows={4} />;
  } else if (!items.length) {
    content = (
      <EmptyState
        icon="file"
        title="No exports found"
        action={{ label: 'Look again', onClick: exports.reload }}
      >
        Put each export into its own folder in the exports folder.
      </EmptyState>
    );
  } else {
    content = (
      <Group
        footer={!items.every(isKnown) && "Folders that aren't recognized are damaged, or not in a format that memoria can process."}
      >
        {items.map((item) => (
          <Row
            key={item.name}
            leading={canRun(item) ? (
              <Checkbox
                aria-label={`Select ${item.name}`}
                checked={selected.includes(item.name)}
                onChange={() => toggle(item.name)}
              />
            ) : <span className={styles.noCheckbox} />}
            label={<span dir="auto">{item.name}</span>}
            detail={<ExportDetail {...item} />}
            value={canRun(item) ? (
              <Button aria-label={`Run ${item.name}`} onClick={() => onRun([item])}>Run</Button>
            ) : undefined}
          />
        ))}
      </Group>
    );
  }

  return (
    <div className={styles.page}>
      <div className={styles.column}>
        <div className={styles.titleRow}>
          <BackButton label="Back to runs" onClick={onBack} />
          <h2 className={styles.title}>Exports</h2>
          {chosen.length > 0 && (
            <Button variant="primary" onClick={() => onRun(chosen)}>
              Run {chosen.length} selected
            </Button>
          )}
          <IconButton
            icon="refresh"
            label="Look for exports again"
            busy={exports.loading}
            onClick={exports.reload}
          />
        </div>
        {content}
      </div>
    </div>
  );
}

export default ExportsPage;
