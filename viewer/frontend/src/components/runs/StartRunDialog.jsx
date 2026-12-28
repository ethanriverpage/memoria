import { useId, useState } from 'react';
import { startRun } from '../../services/api';
import { formatFileSize, plural } from '../../utils/format';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import styles from '../../styles/Runs.module.css';

/**
 * Choose what to do with exports, and add a run for each of them.
 *
 * @param {Array} exports - From the API
 * @param {Object} status - Whether Immich is configured, and the free space
 * @param {boolean} defaultUpload
 * @param {function} onStarted - Called with the new runs once all of them are added
 * @param {function} onChange - Called when any run was added
 */
function StartRunDialog({
  exports, status, defaultUpload = false, onStarted, onChange, onClose,
}) {
  const canUpload = status.immich_configured;
  const [upload, setUpload] = useState(defaultUpload && canUpload);
  // Those that could not be added stay, to try them again
  const [remaining, setRemaining] = useState(exports);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const name = useId();

  const isSingle = remaining.length === 1;
  const albums = [...new Set(remaining.flatMap((item) => item.albums))];

  const handleStart = async () => {
    setBusy(true);
    setError(null);
    const started = [];
    const failed = [];
    let message;
    for (const item of remaining) {
      try {
        started.push(await startRun(item.name, upload));
      } catch (err) {
        failed.push(item);
        message ??= err.message;
      }
    }
    if (started.length) onChange();
    if (!failed.length) {
      onStarted(started);
      return;
    }
    setRemaining(failed);
    setBusy(false);
    setError(started.length
      ? `Added ${plural(started.length, 'run')}, but not ${failed.map((item) => item.name).join(', ')}. ${message}`
      : `Couldn't start. ${message}`);
  };

  const renderChoice = (value, label, detail, disabled) => (
    <Row
      as="label"
      leading={
        <input
          type="radio"
          className={styles.radio}
          name={name}
          checked={upload === value}
          disabled={disabled}
          onChange={() => setUpload(value)}
        />
      }
      label={label}
      detail={detail}
    />
  );

  let startLabel = upload ? 'Start and upload' : 'Start';
  if (!isSingle) startLabel = `Add ${remaining.length} runs`;

  return (
    <Dialog
      title={isSingle ? `Run ${remaining[0].name}` : `Run ${remaining.length} exports`}
      onClose={() => !busy && onClose()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="primary" onClick={handleStart} busy={busy}>{startLabel}</Button>
        </>
      }
    >
      {!isSingle && (
        <p className={styles.intro}>Each export gets its own run. They run one after another.</p>
      )}
      <Group
        footer={status.free_space !== null && `Each run keeps a full copy of its export. The output folder has ${formatFileSize(status.free_space) || 'no space'} free.`}
      >
        {renderChoice(false, 'Process only', 'Saves the files with their details in the output folder')}
        {renderChoice(
          true,
          'Process and upload',
          canUpload
            ? 'Also adds the files to albums in Immich'
            : "Not available, because Immich isn't configured. Set IMMICH_INSTANCE_URL and IMMICH_API_KEY where the site runs.",
          !canUpload
        )}
      </Group>
      {upload && (
        <>
          <Notice tone="warning">
            Photos that were already uploaded from another backup may appear twice.
          </Notice>
          <Group
            title={albums.length === 1 ? 'Files go to this album' : 'Files go to these albums'}
            footer={albums.length > 1 && 'An album is left out if there are no files for it.'}
          >
            <Row
              label={
                <ul className={styles.albums}>
                  {albums.map((album) => <li key={album} dir="auto">{album}</li>)}
                </ul>
              }
            />
          </Group>
        </>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default StartRunDialog;
