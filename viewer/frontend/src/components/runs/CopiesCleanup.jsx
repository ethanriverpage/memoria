import { useState } from 'react';
import { cancelCopies, findCopies, moveCopies } from '../../services/api';
import { useCheckActions } from '../../hooks/useCheckActions';
import { formatDateAndTime } from '../../utils/dateFormat';
import { plural } from '../../utils/format';
import {
  describeCopies, describeCopiesActivity, isActive, listCopiesLeft,
} from '../../utils/runs';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import CheckProgress from './CheckProgress';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

/**
 * Extra copies of the output of a finished run in Immich, and a way to move them to its trash.
 *
 * @param {function} refresh - Loads the run again. Returns a promise.
 */
function CopiesCleanup({ run, refresh }) {
  const { copies } = run;
  const active = Boolean(copies && isActive(copies));
  const { act, busy, error, sectionRef } = useCheckActions(active, refresh);
  const [confirming, setConfirming] = useState(null); // The number that is shown

  if (!run.can_check || (run.can_check !== 'available' && !copies)) return null;

  const isUploading = Boolean(run.later_upload && isActive(run.later_upload));
  const canStart = run.can_check === 'available' && !isUploading && !run.is_checking;
  const { title, detail, ...status } = copies && !active ? describeCopies(copies) : {};
  const left = active ? [] : listCopiesLeft(copies?.counts);

  const handleMove = async () => {
    try {
      await moveCopies(run.id, confirming);
    } finally {
      await refresh();
    }
  };
  return (
    <div
      ref={sectionRef}
      tabIndex={-1}
      className={styles.check}
      role="group"
      aria-label="Copies in Immich"
    >
      {active ? (
        <CheckProgress
          check={copies}
          title={describeCopiesActivity(copies)}
          busy={busy}
          onCancel={() => act(() => cancelCopies(run.id))}
        />
      ) : (
        <Group
          title="Copies in Immich"
          accessory={canStart && (
            <Button onClick={() => act(() => findCopies(run.id))} busy={busy}>
              Look for copies
            </Button>
          )}
        >
          {!copies && <Row label="Not looked for yet" />}
          {copies && (
            <Row
              leading={<StatusIcon status={status} />}
              label={title}
              detail={
                <>
                  {copies.message && <p>{copies.message}</p>}
                  {detail && <p>{detail}</p>}
                  {formatDateAndTime(copies.finished_at)}
                </>
              }
              value={canStart && copies.movable > 0 ? (
                <Button
                  variant="dangerPlain"
                  disabled={busy}
                  onClick={() => setConfirming(copies.movable)}
                >
                  Move to trash
                </Button>
              ) : null}
            />
          )}
        </Group>
      )}
      {left.length > 0 && (
        <Group title="Copies that stay">
          {left.map(({ label, count }) => (
            <Row key={label} label={label} value={count.toLocaleString()} />
          ))}
        </Group>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {confirming && (
        <ConfirmDialog
          title={`Move ${plural(confirming, 'copy', 'copies')} to the trash of Immich?`}
          confirmLabel={`Move ${plural(confirming, 'copy', 'copies')}`}
          danger
          onConfirm={handleMove}
          onClose={() => setConfirming(null)}
        >
          One of each photo and video stays, with the albums, tags and captions of its copies.
        </ConfirmDialog>
      )}
    </div>
  );
}

export default CopiesCleanup;
