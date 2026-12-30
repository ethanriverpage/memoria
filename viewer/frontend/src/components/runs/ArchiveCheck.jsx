import { useCallback, useState } from 'react';
import { cancelCheck, getCheckFiles, startCheck } from '../../services/api';
import { useCheckActions } from '../../hooks/useCheckActions';
import { formatDateAndTime } from '../../utils/dateFormat';
import {
  describeCheck, describeCheckActivity, getCheckKind, isActive, listCheckDetails, OUTPUT_GONE,
} from '../../utils/runs';
import { Button } from '../ui/Button';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import CheckProgress from './CheckProgress';
import FilesDialog from './FilesDialog';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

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
  const [files, setFiles] = useState(null); // Those that are listed: {title, kind}
  const fetchFiles = useCallback(
    (page) => getCheckFiles(run.id, files?.kind, page), [run.id, files?.kind]
  );

  const { check, earlier_check: earlier } = run;
  const active = Boolean(check && isActive(check));
  const { act, busy, error, sectionRef } = useCheckActions(active, refresh);
  const isUploading = Boolean(run.later_upload && isActive(run.later_upload));
  const canStart = run.can_check === 'available' && !active && !isUploading
    && !run.is_cleaning_up;

  if (!run.can_check) return null;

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
        <CheckProgress
          check={check}
          title={describeCheckActivity(check)}
          busy={busy}
          onCancel={() => act(() => cancelCheck(run.id))}
        />
      )}
      {(!active || earlier) && (
        <Group
          title="Archive check"
          footer={footer}
          accessory={canStart && (
            <Button onClick={() => act(() => startCheck(run.id))} busy={busy}>Check archive</Button>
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
