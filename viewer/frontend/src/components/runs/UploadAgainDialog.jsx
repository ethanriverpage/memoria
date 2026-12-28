import { useState } from 'react';
import { uploadAgain } from '../../services/api';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import Notice from '../ui/Notice';
import UploadTarget from './UploadTarget';
import styles from '../../styles/Runs.module.css';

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
      <p className={styles.intro}>
        Sends the output of this run to Immich. Nothing is processed again or copied.
      </p>
      <UploadTarget albums={run.upload_again.albums} />
      {!canUpload && (
        <Notice tone="error">
          Immich isn&apos;t configured. Set IMMICH_INSTANCE_URL and IMMICH_API_KEY where the
          site runs.
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default UploadAgainDialog;
