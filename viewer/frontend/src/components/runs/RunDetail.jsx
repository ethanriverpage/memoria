import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { getProblemFiles, getRunLogUrl, getRunProblems, startCheck } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { useRun } from '../../hooks/useRuns';
import { formatDateAndTime } from '../../utils/dateFormat';
import { formatElapsed, plural } from '../../utils/format';
import {
  announceCheck, announceCopies, canUploadAgain, countLost, describeActivity, describeCounts,
  describeMessages, describeOutcome,
  describeStatus, describeTask, explainOutcome, getRunName, groupProblems, isActive, isContactsRun,
  isUploadProblem,
} from '../../utils/runs';
import { describeLeftOut } from '../../utils/issues';
import { Button } from '../ui/Button';
import { Group, Row } from '../ui/Group';
import { BackButton } from '../ui/ListDetail';
import Notice from '../ui/Notice';
import ProgressCard from '../ui/ProgressCard';
import { ErrorState, ListSkeleton } from '../ui/StateView';
import ArchiveCheck from './ArchiveCheck';
import CancelRunDialog from './CancelRunDialog';
import CopiesCleanup from './CopiesCleanup';
import FilesDialog from './FilesDialog';
import OverlayMatching from './OverlayMatching';
import { StatusIcon } from './RunStatus';
import UploadAgainDialog from './UploadAgainDialog';
import styles from '../../styles/Runs.module.css';

function describeWait(run) {
  if (run.runs_ahead) return `Starts after ${plural(run.runs_ahead, 'other run')}`;
  return run.waits_for_check ? 'Starts after a check of Immich' : 'Starts in a moment';
}

/** The step a run is at, with a button to cancel it. */
function RunProgress({ run, onCancel }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const { title, done, total } = describeActivity(run);
  const isWaiting = run.state === 'queued';
  return (
    <ProgressCard
      title={title}
      waiting={isWaiting}
      done={done}
      total={total}
      detail={isWaiting && describeWait(run)}
      elapsed={run.started_at && formatElapsed((now - new Date(run.started_at)) / 1000)}
      action={<Button onClick={onCancel} disabled={run.cancelling}>Cancel</Button>}
    />
  );
}

const RESULTS = {
  running: { label: 'Running', busy: true },
  succeeded: { label: 'Done', icon: 'check', tone: 'success' },
  failed: { label: 'Failed', icon: 'alert', tone: 'danger' },
  interrupted: { label: 'Stopped', icon: 'close' },
  withProblems: { label: 'Done with problems', icon: 'alert' },
};

function Result({ status }) {
  const result = RESULTS[status];
  return <>{result.label}<StatusIcon status={result} size={16} /></>;
}

const WITHOUT_FILES = {
  running: 'Preparing',
  succeeded: 'No files',
  failed: 'Stopped before it processed any files',
  interrupted: 'Stopped before it was done',
};

function describeProcessor({ status, progress, files }) {
  if (progress) {
    const { action, done, total } = progress;
    return total ? `${action}: ${done.toLocaleString()} of ${total.toLocaleString()}` : action;
  }
  if (!files) return WITHOUT_FILES[status];
  return [
    `${plural(files.succeeded, 'file')} processed`,
    files.failed && `${files.failed.toLocaleString()} failed`,
    files.set_aside && `${files.set_aside.toLocaleString()} set aside`,
  ].filter(Boolean).join(', ');
}

/** What was added to the viewer. */
function MessagesGroup({ run }) {
  const { messages } = run;
  // While they are being added, the progress says so
  if (!messages || isActive(messages) || !messages.started_at) return null;
  const isContacts = isContactsRun(run);
  const status = describeMessages(messages, isContacts);
  const isAdded = messages.added > 0 || messages.state === 'succeeded';
  const rows = [
    { label: 'Already in the viewer', count: messages.skipped },
    { label: "Couldn't be added", count: messages.failed },
    { label: 'New contacts', count: messages.contacts_added },
    { label: 'Updated contacts', count: messages.contacts_updated },
  ].filter(({ count }) => count > 0);
  // At the top already if there is nothing else that could have failed
  const explanations = [run.process && messages.message, messages.error].filter(Boolean);
  return (
    <Group title={isContacts ? 'Contacts' : 'Viewer'}>
      <Row
        label={isAdded && !isContacts ? 'Added to the viewer' : 'Add to the viewer'}
        detail={explanations.map((text) => <p key={text}>{text}</p>)}
        value={(
          <>
            {isAdded && !isContacts ? messages.added.toLocaleString() : status.label}
            <StatusIcon status={status} size={16} />
          </>
        )}
      />
      {rows.map(({ label, count }) => (
        <Row key={label} label={label} value={count.toLocaleString()} />
      ))}
    </Group>
  );
}

/** What each processor did. */
function ProcessorGroup({ run }) {
  const { processors } = run.progress;
  if (!processors.length) return null;
  const isSingle = run.exports.length === 1;
  return (
    <Group title="Processors">
      {processors.map((item, i) => (
        <Row
          key={i}
          label={item.processor}
          detail={
            <>
              {!isSingle && <p>{item.export || item.exports?.join(', ')}</p>}
              {describeProcessor(item)}
            </>
          }
          value={
            <Result
              status={item.status === 'succeeded' && item.files?.set_aside
                ? 'withProblems' : item.status}
            />
          }
        />
      ))}
    </Group>
  );
}

/** What went to Immich. */
function UploadGroup({ uploads }) {
  if (!uploads.length) return null;
  // Older runs didn't compare their files with Immich
  const isUnclear = uploads.some((item) => item.status === 'succeeded' && !describeCounts([item]));
  return (
    <Group
      title="Uploads"
      footer={isUnclear && 'Includes files that Immich already had'}
    >
      {uploads.map((item, i) => (
        <Row
          key={i}
          label={<span dir="auto">{item.album}</span>}
          detail={describeCounts([item]) || (item.files !== null && plural(item.files, 'file'))}
          value={<Result status={item.status} />}
        />
      ))}
    </Group>
  );
}

/** What a finished run could not do, by reason. */
function ProblemGroup({ run }) {
  const load = useCallback(() => getRunProblems(run.id), [run.id]);
  const { data, error, reload } = useLoad(load);
  const [shown, setShown] = useState(null);
  const fetchFiles = useCallback((page) => getProblemFiles(run.id, shown, page), [run.id, shown]);
  // The reason why nothing was uploaded is already at the top
  const warnings = run.progress.warnings.filter(({ code }) => code !== run.upload_reason);

  if (error) {
    return (
      <Notice tone="error" action={{ label: 'Try again', onClick: reload }}>
        Couldn&apos;t load the problems of this run. {error}
      </Notice>
    );
  }
  if (!data) return null;
  if (!data.total && !warnings.length) return null;
  const isMixed = new Set(data.problems.flatMap((item) => item.processors)).size > 1;
  return (
    <>
      <Group
        title="Problems"
        footer={data.total > 0 && !run.shows_files && 'Listed in the "issues" folders of the output'}
      >
        {warnings.map((warning, i) => (
          <Row
            key={i}
            label={warning.message}
            detail={warning.album || warning.processor || warning.export}
          />
        ))}
        {groupProblems(data.problems).map(({ reason, count, processors, hasFiles }) => (
          <Row
            key={reason}
            label={reason}
            detail={isMixed && processors.join(', ')}
            value={count.toLocaleString()}
            onClick={run.shows_files && hasFiles ? () => setShown(reason) : undefined}
          />
        ))}
        {data.total > 0 && run.shows_files && !run.upload_of && (
          <Row
            label="Show in Issues"
            onClick={() => {
              window.location.hash = `issues?run=${run.id}`;
            }}
          />
        )}
      </Group>
      {shown && (
        <FilesDialog title={shown} fetchFiles={fetchFiles} onClose={() => setShown(null)} />
      )}
    </>
  );
}

/** Why overlays can't be matched now, if so. */
function getMatchingBlock(run) {
  if (run.later_upload && isActive(run.later_upload)) return 'Available after the upload';
  if (run.is_cleaning_up) return 'Available after the copies in Immich';
  return run.is_checking ? 'Available after the archive check' : undefined;
}

/** Leads to another run of the same output. */
function RunLink({ id, children }) {
  return <a className={styles.link} href={`#exports?run=${id}`}>{children}</a>;
}

function FactsGroup({ run }) {
  const { files, accounts } = run.progress;
  const leftOut = describeLeftOut(accounts);
  return (
    <Group title="Details">
      {run.exports.length > 1 && <Row label="Exports" detail={run.exports.join(', ')} />}
      <Row label="Task" value={describeTask(run)} />
      {run.from_command_line && <Row label="Started from" value="Command line" />}
      {run.upload_of && run.upload_of !== run.id && (
        <Row label="Uploads the output of" value={<RunLink id={run.upload_of}>The original run</RunLink>} />
      )}
      {run.started_at && <Row label="Started" value={formatDateAndTime(run.started_at)} />}
      {run.started_at && run.finished_at && (
        <Row
          label="Duration"
          value={formatElapsed((new Date(run.finished_at) - new Date(run.started_at)) / 1000)}
        />
      )}
      {files.total > 0 && <Row label="Files processed" value={files.succeeded.toLocaleString()} />}
      {run.files_set_aside > 0 && (
        <Row label="Files set aside" value={run.files_set_aside.toLocaleString()} />
      )}
      {run.files_unaccounted > 0 && (
        <Row label="Files not accounted for" value={run.files_unaccounted.toLocaleString()} />
      )}
      {run.folders_unreadable > 0 && (
        <Row label="Folders that can't be read" value={run.folders_unreadable.toLocaleString()} />
      )}
      {leftOut.total > 0 && (
        <Row
          label="Left out on purpose"
          detail={leftOut.detail}
          value={leftOut.total.toLocaleString()}
        />
      )}
      {files.failed > 0 && <Row label="Files failed" value={files.failed.toLocaleString()} />}
      {run.output && (
        <Row label={run.output_is_partial ? 'Partial output' : 'Output'} value={run.output} />
      )}
      {run.has_log && (
        <Row
          label="Log"
          value={(
            <a className={styles.link} href={getRunLogUrl(run.id)} download aria-label="Download log">
              Download
            </a>
          )}
        />
      )}
    </Group>
  );
}

/**
 * A run: what it is doing, or how it went.
 *
 * @param {string} runId
 * @param {boolean} watching - Whether the user can see it
 * @param {boolean} canUpload - Whether Immich is configured
 * @param {function} onUploading - Called with the new run that uploads this one again
 * @param {Function} onRunAgain - Called with the run
 * @param {function} onChange - Called when the run changed its state
 */
function RunDetail({
  runId, watching, canUpload, canRunAgain, onRunAgain, onUploading, onChange, onBack,
}) {
  const { run, error, connectionLost, refresh } = useRun(runId, watching);
  const [cancelling, setCancelling] = useState(false);
  const [uploading, setUploading] = useState(false);
  const headingRef = useRef(null);

  const phase = run && (isActive(run) ? 'active' : 'over');
  useEffect(() => {
    // The button that had the focus can be gone: the one that opened this page, or Cancel
    if (phase && document.activeElement === document.body) {
      headingRef.current.focus({ preventScroll: true });
    }
  }, [phase]);

  const state = run && `${run.state} ${run.messages?.state} ${run.cancelling} ${run.check?.id} ${run.is_checking} ${run.is_cleaning_up}`;
  const stateRef = useRef(null);
  useEffect(() => {
    if (stateRef.current && stateRef.current !== state) onChange();
    stateRef.current = state;
  }, [state, onChange]);

  const handleCancelClosed = (isEnding) => {
    // The dialog is still open, and would give the focus back to a button that goes away
    flushSync(() => setCancelling(false));
    if (isEnding) headingRef.current.focus();
  };

  let content;
  if (error) {
    content = <ErrorState title="Couldn't load this run" error={error} onRetry={refresh} />;
  } else if (!run) {
    content = <ListSkeleton rows={4} />;
  } else {
    const active = isActive(run);
    const status = describeStatus(run);
    const explanations = active ? [] : explainOutcome(run);
    const isDone = run.state === 'succeeded' && !isUploadProblem(run) && !run.files_missing
      && !countLost(run)
      && (!run.messages || run.messages.state === 'succeeded');
    let headline = describeActivity(run).title === 'Waiting' ? 'Waiting to start' : 'Processing';
    if (run.cancelling) headline = 'Stopping';
    else if (run.messages?.state === 'running') headline = isContactsRun(run) ? 'Adding contacts' : 'Adding to the viewer';
    else if (run.state === 'running' && run.upload_of) headline = 'Uploading';
    else if (run.state === 'running' && run.upload) headline = 'Processing and uploading';
    if (!active) headline = describeOutcome(run);

    content = (
      <>
        <div className={styles.header}>
          {!active && <StatusIcon status={status} size={26} />}
          <div className={styles.heading}>
            <h2 ref={headingRef} tabIndex={-1} className={styles.headline}>{headline}</h2>
            <p className={styles.secondary}>
              <span dir="auto">{getRunName(run)}</span>, {formatDateAndTime(run.created_at)}
            </p>
            {explanations.map((text) => <p key={text} className={styles.explanation}>{text}</p>)}
            {run.later_upload && (
              <p className={styles.explanation}>
                {'Later upload: '}
                <RunLink id={run.later_upload.id}>
                  {describeStatus(run.later_upload).label}
                </RunLink>
              </p>
            )}
            {!active && (!isDone || canUploadAgain(run)) && (
              <div className={styles.actions}>
                {canUploadAgain(run) && (
                  <Button variant="primary" onClick={() => setUploading(true)}>Upload again</Button>
                )}
                {canRunAgain(run) && <Button onClick={() => onRunAgain(run)}>Run again</Button>}
              </div>
            )}
          </div>
        </div>
        {active && <RunProgress run={run} onCancel={() => setCancelling(true)} />}
        {connectionLost && (
          <Notice tone="error">The server isn&apos;t responding. Trying again.</Notice>
        )}
        {!active && <ArchiveCheck run={run} refresh={refresh} />}
        {!active && <CopiesCleanup run={run} refresh={refresh} />}
        {!active && (
          <OverlayMatching
            id={run.id}
            blocked={getMatchingBlock(run)}
            uploads={canUpload && Boolean(run.can_check)}
            onAdded={(isUploaded) => {
              onChange();
              // Finds out that the new files aren't in Immich yet, so that they can be uploaded
              if (!isUploaded && run.can_check === 'available') {
                startCheck(run.id).catch(() => {}).then(refresh);
              }
            }}
          />
        )}
        <MessagesGroup run={run} />
        {!active && <ProblemGroup run={run} />}
        <UploadGroup uploads={run.progress.uploads} />
        <ProcessorGroup run={run} />
        <FactsGroup run={run} />
        {uploading && (
          <UploadAgainDialog
            run={run}
            canUpload={canUpload}
            onStarted={onUploading}
            onClose={() => setUploading(false)}
          />
        )}
        {cancelling && (
          <CancelRunDialog run={run} refresh={refresh} onClose={handleCancelClosed} />
        )}
      </>
    );
  }

  return (
    <div className={styles.page}>
      <div className={styles.backRow}>
        <BackButton label="Back to runs" onClick={onBack} />
      </div>
      <div className={styles.column}>{content}</div>
      {/* Says less than the progress, which changes all the time */}
      <p className={styles.srOnly} role="status">
        {run && (isActive(run) ? describeActivity(run).announcement : describeOutcome(run))}
      </p>
      <p className={styles.srOnly} role="status">
        {run && !isActive(run) && announceCheck(run.check)}
      </p>
      <p className={styles.srOnly} role="status">
        {run && !isActive(run) && announceCopies(run.copies)}
      </p>
    </div>
  );
}

export default RunDetail;
