import { OLDER_OUTPUT } from '../../services/api';
import { formatRelativeTime } from '../../utils/dateFormat';
import { canRun, describeExportFiles, describeExportMessages, isActive } from '../../utils/runs';
import { getPlatformName } from '../../utils/platformTheme';
import { Button, IconButton } from '../ui/Button';
import { Checkbox } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import { EmptyState, ErrorState, ListSkeleton } from '../ui/StateView';
import OverlayMatching from './OverlayMatching';
import { Status } from './RunStatus';
import styles from '../../styles/Runs.module.css';

/** How one part of an export is doing. Leads to the run that did it. */
function Part({ label, status, run }) {
  // "Not added" is about now, not about a run from before everything was deleted
  const isFromRun = run && (status.icon || status.busy);
  return (
    <span className={styles.part}>
      <span>{label}:</span>
      {isFromRun ? (
        <a className={styles.lastRun} href={`#exports?run=${run.id}`}>
          <Status status={status} />
          <span className={styles.time}>{formatRelativeTime(run.created_at)}</span>
        </a>
      ) : <Status status={status} />}
    </span>
  );
}

/** What an export has, and what became of it. */
function ExportDetail({ item }) {
  const { processors, messages, last_run: lastRun, can_process: canProcess } = item;
  if (item.is_checking) return <Status status={{ label: 'Checking', busy: true }} />;
  if (!processors.length && !messages) return 'Not recognized';
  const isContacts = messages?.platforms.includes('contacts');
  // Named after its platforms if nothing else recognizes the export
  const contents = processors.length ? processors : messages.platforms.map(getPlatformName);
  return (
    <>
      {!isContacts && <span className={styles.line}>{contents.join(', ')}</span>}
      {messages && (
        <Part
          label={isContacts ? 'Contacts' : 'Viewer'}
          status={describeExportMessages(messages)}
          run={messages.last_run}
        />
      )}
      {(canProcess || lastRun) && (
        <Part label="Media" status={describeExportFiles(lastRun)} run={lastRun} />
      )}
    </>
  );
}

/**
 * The exports, to run one or several.
 *
 * @param {Object} exports - From useLoad
 * @param {Object} status - Says why exports can't be processed
 * @param {string[]} selected - Names of the exports to run together
 * @param {function} onSelect - Called with the new names
 * @param {function} onRun - Called with the exports to run
 * @param {function} onChange - Called when a run was added
 * @param {function} onShowRuns - Goes to the list of runs, on a phone
 */
function ExportsPage({ exports, status, selected, onSelect, onRun, onChange, onShowRuns }) {
  const items = exports.data?.exports || [];
  const isBusy = (item) => [item.last_run, item.messages?.last_run].some((run) => run && isActive(run));
  const isReady = (item) => canRun(item) && !isBusy(item);
  const chosen = items.filter((item) => isReady(item) && selected.includes(item.name));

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
        Put each export in its own folder.
      </EmptyState>
    );
  } else {
    content = (
      <Group footer={!status.enabled && status.message}>
        {items.map((item) => (
          <Row
            key={item.name}
            leading={isReady(item) ? (
              <Checkbox
                aria-label={`Select ${item.name}`}
                checked={selected.includes(item.name)}
                onChange={() => toggle(item.name)}
              />
            ) : <span className={styles.noCheckbox} />}
            label={<span dir="auto">{item.name}</span>}
            detail={<ExportDetail item={item} />}
            value={isReady(item) ? (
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
          <h2 className={styles.title}>Exports</h2>
          {chosen.length > 0 ? (
            <Button variant="primary" onClick={() => onRun(chosen)}>
              Run {chosen.length} selected
            </Button>
          ) : (
            <Button icon="clock" className={styles.phoneOnly} onClick={onShowRuns}>Runs</Button>
          )}
          <IconButton
            icon="refresh"
            label="Look for exports again"
            busy={exports.loading || Boolean(exports.data?.checking)}
            onClick={exports.reload}
          />
        </div>
        <OverlayMatching
          id={OLDER_OUTPUT}
          place=" in older output"
          uploads={status.immich_configured}
          onAdded={onChange}
        />
        {content}
      </div>
    </div>
  );
}

export default ExportsPage;
