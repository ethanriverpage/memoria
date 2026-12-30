import { useState } from 'react';
import { startRun } from '../../services/api';
import { formatFileSize, plural } from '../../utils/format';
import { chooseDefaults, countParts } from '../../utils/runs';
import { Button } from '../ui/Button';
import Dialog, { ConfirmDialog } from '../ui/Dialog';
import { Checkbox } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import UploadTarget from './UploadTarget';

/**
 * Choose what to do with exports, and add a run for each of them.
 *
 * @param {Array} exports - From the API
 * @param {Object} status - Whether Immich is configured, and the free space
 * @param {{messages: boolean, process: boolean, upload: boolean}} defaults - What to do.
 *   Without it, what hasn't been done yet.
 * @param {function} onStarted - Called with the new runs once all of them are added
 * @param {function} onChange - Called when any run was added
 */
function StartRunDialog({ exports, status, defaults, onStarted, onChange, onClose }) {
  const canUpload = status.immich_configured;
  // Those that could not be added stay, to try them again
  const [remaining, setRemaining] = useState(exports);
  const [parts, setParts] = useState(() => chooseDefaults(exports, defaults, canUpload));
  const [replace, setReplace] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const withMessages = remaining.filter((item) => item.messages);
  const withFiles = remaining.filter((item) => item.can_process);
  const messages = parts.messages && withMessages.length > 0;
  const process = parts.process && withFiles.length > 0;
  const upload = parts.upload && process;
  const isSingle = remaining.length === 1;
  const isContacts = withMessages.every((item) => item.messages.platforms.includes('contacts'));
  // Not every export has something to do
  const chosen = remaining.filter((item) => (
    (messages && item.messages) || (process && item.can_process)
  ));
  const albums = [...new Set(withFiles.flatMap((item) => item.albums))];

  const start = async () => {
    setBusy(true);
    setError(null);
    const started = [];
    const failed = [];
    let message;
    // Only once, or each run would delete what the one before it added
    let isFirst = messages && replace;
    for (const [i, item] of chosen.entries()) {
      const addMessages = messages && Boolean(item.messages);
      // Contacts are no replacement for what gets deleted
      const replaceMessages = isFirst && addMessages && !item.messages.platforms.includes('contacts');
      const processFiles = process && item.can_process;
      try {
        started.push(await startRun(item.name, {
          messages: addMessages,
          process: processFiles,
          upload: upload && processFiles,
          replace_messages: replaceMessages,
        }));
        if (replaceMessages) isFirst = false;
      } catch (err) {
        failed.push(item);
        message ??= err.message;
        if (replaceMessages) {
          // It may have started all the same. Another one would delete what it adds
          failed.push(...chosen.slice(i + 1));
          break;
        }
      }
    }
    if (started.length) onChange();
    if (!failed.length) {
      onStarted(started);
      return;
    }
    setReplace(isFirst);
    setRemaining(failed);
    setBusy(false);
    setError(started.length
      ? `Added ${plural(started.length, 'run')}, but not ${failed.map((item) => item.name).join(', ')}. ${message}`
      : `Couldn't start. ${message}`);
  };

  const renderPart = (key, checked, label, detail, disabled = false) => (
    <Row
      as="label"
      leading={(
        <Checkbox
          checked={checked}
          disabled={disabled || busy}
          onChange={(e) => setParts({ ...parts, [key]: e.target.checked })}
        />
      )}
      label={label}
      detail={detail}
    />
  );

  return (
    <Dialog
      title={isSingle ? `Run ${remaining[0].name}` : `Run ${remaining.length} exports`}
      onClose={() => !busy && onClose()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button
            variant="primary"
            onClick={() => (messages && replace ? setConfirming(true) : start())}
            busy={busy}
            disabled={!chosen.length}
          >
            {chosen.length > 1 ? `Start ${chosen.length} runs` : 'Start'}
          </Button>
        </>
      }
    >
      <Group
        footer={process && status.free_space !== null
          && `Processing makes a full copy. ${formatFileSize(status.free_space) || 'No space'} free.`}
      >
        {withMessages.length > 0 && renderPart(
          'messages', messages, isContacts ? 'Add contacts to the viewer' : 'Add to the viewer',
          countParts(withMessages.length, remaining.length)
        )}
        {withFiles.length > 0 && renderPart(
          'process', process, 'Process photos and videos',
          countParts(withFiles.length, remaining.length)
        )}
        {withFiles.length > 0 && renderPart(
          'upload', upload, 'Upload to Immich',
          !canUpload && "Immich isn't set up. Connect it in Settings", !canUpload || !process
        )}
      </Group>
      {messages && !isContacts && (
        <Group>
          <Row
            as="label"
            leading={(
              <Checkbox
                checked={replace}
                disabled={busy}
                onChange={(e) => setReplace(e.target.checked)}
              />
            )}
            label="Empty the viewer first"
          />
        </Group>
      )}
      {upload && <UploadTarget albums={albums} />}
      {error && <Notice tone="error">{error}</Notice>}
      {confirming && (
        <ConfirmDialog
          title="Empty the viewer?"
          confirmLabel="Delete and start"
          danger
          onConfirm={() => {
            // The runs are added in the dialog behind, which shows what fails
            start();
          }}
          onClose={() => setConfirming(false)}
        >
          The messages, photos and videos of all exports are deleted from the viewer. Contacts and
          your export files are kept.
        </ConfirmDialog>
      )}
    </Dialog>
  );
}

export default StartRunDialog;
