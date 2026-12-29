import { useCallback, useEffect, useRef, useState } from 'react';
import { cancelCheck, getCheckFiles, startCheck } from '../../services/api';
import { formatDateAndTime } from '../../utils/dateFormat';
import { formatElapsed } from '../../utils/format';
import {
  describeCheck, getCheckKind, isActive, listCheckDetails, OUTPUT_GONE,
} from '../../utils/runs';
import { Button } from '../ui/Button';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import ProgressCard from '../ui/ProgressCard';
import FilesDialog from './FilesDialog';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

/** A check that is waiting or under way. */
function CheckProgress({ check, onCancel, busy }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const isWaiting = check.state === 'queued';
  let title = isWaiting ? 'Waiting to check the archive' : 'Checking the archive';
  if (check.cancelling) title = 'Stopping the check';
  let detail = check.current?.action || 'Preparing';
  if (isWaiting) detail = check.waits_for_run ? 'Starts after the current run' : 'Starts in a moment';
  return (
    <ProgressCard
      title={title}
      waiting={isWaiting}
      done={check.current?.done}
      total={check.current?.total}
      detail={!check.cancelling && detail}
      elapsed={check.started_at && formatElapsed((now - new Date(check.started_at)) / 1000)}
      action={<Button onClick={onCancel} disabled={check.cancelling || busy}>Cancel</Button>}
    />
  );
}

function describeEnd({ state, counts }) {
  if (counts) return 'Checked';
  return state === 'cancelled' || state === 'interrupted' ? 'Stopped' : 'Tried';
}

/** A result with its time, such as "All 1,200 files are in Immich". */
function CheckRow({ check, earlier = false, onClick }) {
  const { title, ...status } = describeCheck(check);
  return (
    <Row
      onClick={onClick}
      leading={<StatusIcon status={status} />}
      label={earlier ? `Before that: ${title}` : title}
      detail={
        <>
          {!earlier && check.message && <p>{check.message}</p>}
          {describeEnd(check)} {formatDateAndTime(check.finished_at)}
        </>
      }
    />
  );
}

/**
 * Whether everything in the output of a finished run is in Immich.
 *
 * @param {function} refresh - Loads the run again. Returns a promise.
 */
function ArchiveCheck({ run, refresh }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [files, setFiles] = useState(null); // Those that are listed: {title, kind}
  const fetchFiles = useCallback(
    (page) => getCheckFiles(run.id, files?.kind, page), [run.id, files?.kind]
  );
  const sectionRef = useRef(null);
  const actedRef = useRef(false);

  const { check, earlier_check: earlier } = run;
  const active = Boolean(check && isActive(check));
  const isUploading = Boolean(run.later_upload && isActive(run.later_upload));
  const canStart = run.can_check === 'available' && !active && !isUploading;
  useEffect(() => {
    // The button that was just used is gone
    if (actedRef.current && document.activeElement === document.body) {
      sectionRef.current.focus({ preventScroll: true });
    }
  }, [active]);

  if (!run.can_check) return null;

  const act = async (request) => {
    actedRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await request(run.id);
    } catch (err) {
      setError(err.message);
    }
    // It can have started or ended somewhere else, which the new state then says
    await refresh();
    setBusy(false);
  };

  const shown = active ? earlier : check;
  const details = shown?.counts ? listCheckDetails(shown.counts) : [];
  const list = (item, title, kind) => (
    item.has_files && kind ? () => setFiles({ title, kind }) : undefined
  );
  const listMain = (item) => list(item, describeCheck(item).title, getCheckKind(item));
  let footer = null;
  if (isUploading) footer = 'Checked again after the upload';
  // Otherwise the header already says so
  else if (run.can_check === 'output_missing' && !run.upload_again) footer = OUTPUT_GONE;
  return (
    <div
      ref={sectionRef}
      tabIndex={-1}
      className={styles.check}
      role="group"
      aria-label="Archive check"
    >
      {active && (
        <CheckProgress check={check} busy={busy} onCancel={() => act(cancelCheck)} />
      )}
      {(!active || earlier) && (
        <Group
          title="Archive check"
          footer={footer}
          accessory={canStart && (
            <Button onClick={() => act(startCheck)} busy={busy}>Check archive</Button>
          )}
        >
          {!shown && (
            <Row label="Not checked yet" />
          )}
          {shown && <CheckRow check={shown} onClick={listMain(shown)} />}
          {details.map(({ label, kind, count }) => (
            <Row
              key={label}
              label={label}
              value={count.toLocaleString()}
              onClick={list(shown, label, kind)}
            />
          ))}
          {!active && earlier && !check.counts && (
            <CheckRow check={earlier} earlier onClick={listMain(earlier)} />
          )}
        </Group>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {files && (
        <FilesDialog title={files.title} fetchFiles={fetchFiles} onClose={() => setFiles(null)} />
      )}
    </div>
  );
}

export default ArchiveCheck;
