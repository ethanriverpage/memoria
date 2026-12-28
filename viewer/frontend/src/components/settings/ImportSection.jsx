import { useEffect, useState } from 'react';
import { clearData, getImportHistory, scanExports } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { formatRelativeTime } from '../../utils/dateFormat';
import { plural } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import { PlatformIcon } from '../common/PlatformIcon';
import { Button, IconButton } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Checkbox } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import { EmptyState, ErrorState, ListSkeleton } from '../ui/StateView';
import ImportProgress from './ImportProgress';
import styles from '../../styles/Settings.module.css';

const HISTORY_LENGTH = 5;

const RESULTS = {
  completed: { label: 'Completed', icon: 'check' },
  failed: { label: 'Failed', icon: 'alert' },
  cancelled: { label: 'Cancelled', icon: 'close' },
  running: { label: 'Running', icon: 'refresh' },
};

/** Address books have contacts rather than messages. */
const describeSize = ({ platform, estimated_messages: count }) =>
  `About ${plural(count, platform === 'contacts' ? 'contact' : 'message')}`;

/** Past imports and what they added. */
function ImportHistory({ items }) {
  if (!items?.length) return null;
  return (
    <Group title="Past imports">
      {items.slice(0, HISTORY_LENGTH).map((item) => {
        const { label, icon } = RESULTS[item.status] || { label: item.status, icon: 'file' };
        const details = [
          `${plural(item.messages_imported, 'message')} added`,
          item.messages_skipped > 0 && `${item.messages_skipped.toLocaleString()} skipped`,
          item.contacts_created > 0 && `${plural(item.contacts_created, 'contact')} added`,
        ].filter(Boolean).join(', ');
        return (
          <Row
            key={item.import_id}
            leading={<Icon name={icon} />}
            label={label}
            detail={
              <>
                {details}
                {item.error_message && <p className={styles.warning}>{item.error_message}</p>}
              </>
            }
            value={formatRelativeTime(item.started_at)}
          />
        );
      })}
    </Group>
  );
}

/**
 * Choose exports and import them.
 *
 * @param {Object} importer - From useImport
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Called when all data was deleted
 */
function ImportSection({ importer, dataVersion, onDataChange }) {
  const { status, running, connectionLost, start, cancel } = importer;
  const scan = useLoad(scanExports);
  const history = useLoad(getImportHistory, dataVersion);
  const [selected, setSelected] = useState([]);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState(null);
  // 'replace' or 'clear' while asking for confirmation
  const [confirming, setConfirming] = useState(null);

  const exports = scan.data?.exports || [];
  useEffect(() => {
    setSelected((scan.data?.exports || []).map(({ path }) => path));
  }, [scan.data]);

  const toggle = (path) => setSelected((prev) => (
    prev.includes(path) ? prev.filter((other) => other !== path) : [...prev, path]
  ));

  const handleStart = async () => {
    if (replaceExisting) {
      setConfirming('replace');
      return;
    }
    setStarting(true);
    setError(null);
    try {
      await start(selected, false);
    } catch (err) {
      setError(err.message);
    } finally {
      setStarting(false);
    }
  };

  const handleReplace = async () => {
    await start(selected, true);
    setReplaceExisting(false);
  };

  const handleClear = async () => {
    await clearData();
    scan.reload();
    onDataChange();
  };

  const renderExports = () => {
    if (scan.error) {
      return (
        <ErrorState title="Couldn't look for exports" error={scan.error} onRetry={scan.reload} />
      );
    }
    if (!scan.data) return <ListSkeleton rows={3} />;
    if (exports.length === 0) {
      return (
        <EmptyState
          icon="file"
          title="No exports found"
          action={{ label: 'Look again', onClick: scan.reload }}
        >
          Put your iMessage, Instagram, Google Chat or Snapchat exports into the import folder.
        </EmptyState>
      );
    }
    return (
      <>
        <Group
          title="Exports"
          accessory={
            <IconButton
              icon="refresh"
              label="Look for exports again"
              size={16}
              busy={scan.loading}
              onClick={scan.reload}
            />
          }
        >
          {exports.map((item) => (
            <Row
              key={item.path}
              as="label"
              leading={
                <>
                  <Checkbox
                    checked={selected.includes(item.path)}
                    onChange={() => toggle(item.path)}
                  />
                  <PlatformIcon platform={item.platform} decorative />
                </>
              }
              label={getPlatformName(item.platform)}
              detail={<span title={item.path}>{item.path.split('/').pop()}</span>}
              value={describeSize(item)}
            />
          ))}
        </Group>
        <Group footer="Without this, only messages that aren't in the archive yet are added.">
          <Row
            as="label"
            leading={
              <Checkbox
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
              />
            }
            label="Delete existing messages first"
          />
        </Group>
        <div className={styles.actions}>
          <Button
            variant="primary"
            onClick={handleStart}
            busy={starting}
            disabled={selected.length === 0}
          >
            {selected.length ? `Import ${plural(selected.length, 'export')}` : 'Import'}
          </Button>
        </div>
        {error && <Notice tone="error">Couldn&apos;t start the import. {error}</Notice>}
      </>
    );
  };

  return (
    <>
      {running ? (
        <ImportProgress status={status} connectionLost={connectionLost} onCancel={cancel} />
      ) : (
        <>
          {status?.status === 'failed' && (
            <div style={{ marginBottom: 24 }}>
              <Notice tone="error">The last import failed. {status.error}</Notice>
            </div>
          )}
          {renderExports()}
        </>
      )}

      <div style={{ marginTop: 32 }}>
        <ImportHistory items={history.data?.items} />
        {history.error && (
          <Notice tone="error" action={{ label: 'Try again', onClick: history.reload }}>
            Couldn&apos;t load past imports. {history.error}
          </Notice>
        )}
      </div>

      {!running && (
        <div style={{ marginTop: 32 }}>
          <Group footer="Your export files stay where they are.">
            <Row
              label="Delete all data"
              detail="Messages, contacts, merges, history and settings"
              value={
                <Button variant="dangerPlain" onClick={() => setConfirming('clear')}>Delete</Button>
              }
            />
          </Group>
        </div>
      )}

      {confirming === 'replace' && (
        <ConfirmDialog
          title="Delete existing messages?"
          confirmLabel="Delete and import"
          danger
          onConfirm={handleReplace}
          onClose={() => setConfirming(null)}
        >
          This deletes all imported messages, then imports {plural(selected.length, 'export')}.
          Contacts are kept.
        </ConfirmDialog>
      )}
      {confirming === 'clear' && (
        <ConfirmDialog
          title="Delete all data?"
          confirmLabel="Delete everything"
          danger
          onConfirm={handleClear}
          onClose={() => setConfirming(null)}
        >
          This deletes all messages, attachments and contacts, with their names, photos and merges.
          It also deletes the import history and settings. You can&apos;t undo this, but you can
          import your export files again.
        </ConfirmDialog>
      )}
    </>
  );
}

export default ImportSection;
