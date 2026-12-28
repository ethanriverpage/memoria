import { useEffect, useRef, useState } from 'react';
import { cancelRun } from '../../services/api';
import { describeOutcome, isActive } from '../../utils/runs';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import Notice from '../ui/Notice';
import styles from '../../styles/Runs.module.css';

function describeConsequence(run) {
  if (run.upload_of) {
    return run.state === 'queued'
      ? "It hasn't started yet, so nothing was uploaded by it."
      : 'Files that are already in Immich stay there. You can upload the rest later.';
  }
  if (run.state === 'queued') return "It hasn't started yet, so there is no output.";
  const kept = 'The files made so far stay in the output folder, but they are only a part.';
  return run.upload ? `${kept} Files that are already in Immich stay there.` : kept;
}

/**
 * Ask before cancelling a run. If the run ends meanwhile, say so instead.
 *
 * @param {function} refresh - Loads the run again. Returns a promise.
 * @param {function} onClose - Called with whether the run is over or stopping
 */
function CancelRunDialog({ run, refresh, onClose }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const closeRef = useRef(null);

  // While the request is under way, the changes are its own
  const isOver = !busy && !isActive(run);
  const isStopping = !busy && !isOver && run.cancelling;
  const isTooLate = isOver || isStopping;
  useEffect(() => {
    // The button that had the focus is gone
    if (isTooLate) closeRef.current.focus();
  }, [isTooLate]);

  const handleCancel = async () => {
    setBusy(true);
    setError(null);
    try {
      await cancelRun(run.id);
    } catch (err) {
      // It can have ended just now, which the new state then says
      await refresh();
      setError(err.message);
      setBusy(false);
      return;
    }
    await refresh();
    onClose(true);
  };
  const handleClose = () => {
    if (!busy) onClose(isTooLate);
  };

  if (isTooLate) {
    return (
      <Dialog
        title={isOver ? 'This run is already over' : 'This run is already stopping'}
        width={400}
        onClose={handleClose}
        footer={<Button ref={closeRef} onClick={handleClose}>Close</Button>}
      >
        <p className={styles.message} role="status">
          {isOver ? `There is nothing left to cancel. ${describeOutcome(run)}` : 'It was cancelled somewhere else.'}
        </p>
      </Dialog>
    );
  }
  return (
    <Dialog
      title="Cancel this run?"
      width={400}
      onClose={handleClose}
      footer={
        <>
          <Button onClick={handleClose} disabled={busy}>Keep it</Button>
          <Button variant="danger" onClick={handleCancel} busy={busy}>Cancel run</Button>
        </>
      }
    >
      <p className={styles.message}>{describeConsequence(run)}</p>
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default CancelRunDialog;
