import { useCallback, useEffect, useRef, useState } from 'react';
import { cancelRun, getRunProblems } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { useRun } from '../../hooks/useRuns';
import { formatDateShort, formatMessageTime } from '../../utils/dateFormat';
import { formatElapsed, plural } from '../../utils/format';
import {
  describeActivity, describeOutcome, describeStatus, explainOutcome, getRunName, groupProblems,
  isActive, isUploadProblem,
} from '../../utils/runs';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import { BackButton } from '../ui/ListDetail';
import Notice from '../ui/Notice';
import ProgressCard from '../ui/ProgressCard';
import { ErrorState, ListSkeleton } from '../ui/StateView';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

const formatTime = (date) => `${formatDateShort(date)}, ${formatMessageTime(date)}`;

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
      detail={isWaiting && (run.runs_ahead
        ? `Starts after ${plural(run.runs_ahead, 'other run')}`
        : 'Starts in a moment')}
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
  return (
    <Group title="Uploads" footer="The counts include files that Immich already had.">
      {uploads.map((item, i) => (
        <Row
          key={i}
          label={<span dir="auto">{item.album}</span>}
          detail={item.files !== null && plural(item.files, 'file')}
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
  if (!data.total && !warnings.length) {
    return run.state === 'succeeded' && (
      <Group title="Problems"><Row label="No problems with any file" /></Group>
    );
  }
  return (
    <Group
      title="Problems"
      footer={data.total > 0 && 'The "issues" folders in the output say which files these are.'}
    >
      {warnings.map((warning, i) => (
        <Row
          key={i}
          label={warning.message}
          detail={warning.album || warning.processor || warning.export}
        />
      ))}
      {groupProblems(data.problems).map(({ reason, count, processors }) => (
        <Row
          key={reason}
          label={reason}
          detail={processors.join(', ')}
          value={count.toLocaleString()}
        />
      ))}
    </Group>
  );
}

function FactsGroup({ run }) {
  const { files } = run.progress;
  return (
    <Group title="Details">
      {run.exports.length > 1 && <Row label="Exports" detail={run.exports.join(', ')} />}
      <Row label="Task" value={run.upload ? 'Process and upload' : 'Process only'} />
      {run.started_at && <Row label="Started" value={formatTime(run.started_at)} />}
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
      {files.failed > 0 && <Row label="Files failed" value={files.failed.toLocaleString()} />}
      {run.output && (
        <Row label={run.output_is_partial ? 'Partial output' : 'Output'} value={run.output} />
      )}
    </Group>
  );
}

/**
 * A run: what it is doing, or how it went.
 *
 * @param {string} runId
 * @param {boolean} watching - Whether the user can see it
 * @param {Function} onRunAgain - Called with the run. Missing if its export is gone.
 * @param {function} onChange - Called when the run changed its state
 */
function RunDetail({ runId, watching, canRunAgain, onRunAgain, onChange, onBack }) {
  const { run, error, connectionLost, refresh } = useRun(runId, watching);
  const [cancelling, setCancelling] = useState(false);
  const headingRef = useRef(null);

  const isLoaded = Boolean(run);
  useEffect(() => {
    // The button that opened this page can be gone
    if (isLoaded && document.activeElement === document.body) headingRef.current.focus();
  }, [isLoaded]);

  const state = run && `${run.state} ${run.cancelling}`;
  const stateRef = useRef(null);
  useEffect(() => {
    if (stateRef.current && stateRef.current !== state) onChange();
    stateRef.current = state;
  }, [state, onChange]);

  const handleCancel = async () => {
    await cancelRun(runId);
    await refresh();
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
    const isDone = run.state === 'succeeded' && !isUploadProblem(run);
    let headline = describeActivity(run).title === 'Waiting' ? 'Waiting to start' : 'Processing';
    if (run.cancelling) headline = 'Stopping';
    else if (run.state === 'running' && run.upload) headline = 'Processing and uploading';
    if (!active) headline = describeOutcome(run);

    content = (
      <>
        <div className={styles.header}>
          {!active && <StatusIcon status={status} size={26} />}
          <div className={styles.heading}>
            <h2 ref={headingRef} tabIndex={-1} className={styles.headline}>{headline}</h2>
            <p className={styles.secondary}>
              <span dir="auto">{getRunName(run)}</span>, {formatTime(run.created_at)}
            </p>
            {explanations.map((text) => <p key={text} className={styles.explanation}>{text}</p>)}
            {!active && !isDone && canRunAgain(run) && (
              <Button className={styles.again} onClick={() => onRunAgain(run)}>Run again</Button>
            )}
          </div>
        </div>
        {active && <RunProgress run={run} onCancel={() => setCancelling(true)} />}
        {connectionLost && (
          <Notice tone="error">The server isn&apos;t responding. Trying again.</Notice>
        )}
        {!active && <ProblemGroup run={run} />}
        <UploadGroup uploads={run.progress.uploads} />
        <ProcessorGroup run={run} />
        <FactsGroup run={run} />
        {cancelling && active && !run.cancelling && (
          <ConfirmDialog
            title="Cancel this run?"
            confirmLabel="Cancel run"
            cancelLabel="Keep it"
            danger
            onConfirm={handleCancel}
            onClose={() => setCancelling(false)}
          >
            {run.state === 'queued'
              ? "It hasn't started yet, so there is no output."
              : `The files made so far stay in the output folder, but they are only a part.${run.upload ? ' Files that are already in Immich stay there.' : ''}`}
          </ConfirmDialog>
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
    </div>
  );
}

export default RunDetail;
