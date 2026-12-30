import { useState } from 'react';
import { uploadAgain } from '../../services/api';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import Notice from '../ui/Notice';
import UploadTarget from './UploadTarget';

/**
 * Ask before uploading the output of a run again.
 *
 * @param {boolean} canUpload - Whether Immich is configured
 * @param {function} onStarted - Called with the new run
 */
function UploadAgainDialog({ run, canUpload, onStarted, onClose }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const handleStart = async () => {
    setBusy(true);
    setError(null);
    try {
      onStarted(await uploadAgain(run.id));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Upload again"
      onClose={() => !busy && onClose()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="primary" onClick={handleStart} busy={busy} disabled={!canUpload}>
            Upload again
          </Button>
        </>
      }
    >
      <UploadTarget albums={run.upload_again.albums} />
      {!canUpload && (
        <Notice tone="error">Immich isn&apos;t set up. Connect it in Settings.</Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default UploadAgainDialog;
