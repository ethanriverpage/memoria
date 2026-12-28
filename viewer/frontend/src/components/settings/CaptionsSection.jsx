import { Fragment, useEffect, useRef, useState } from 'react';
import { getCaptionNames } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import {
  canApplyPreview, describeCaptionResult, describeCaptionWork,
} from '../../utils/captions';
import { formatRelativeTime } from '../../utils/dateFormat';
import { formatElapsed, plural } from '../../utils/format';
import { Button, IconButton } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Checkbox } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import ProgressCard from '../ui/ProgressCard';
import { EmptyState, ErrorState, ListSkeleton } from '../ui/StateView';
import styles from '../../styles/Captions.module.css';

function Progress({ job, connectionLost, onCancel }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState(null);
  const handleCancel = async () => {
    setStopping(true);
    setError(null);
    try {
      await onCancel();
    } catch (err) {
      setError(err.message);
      setStopping(false);
    }
  };
  return (
    <ProgressCard
      title={describeCaptionWork(job)}
      announce
      waiting={job.state === 'waiting'}
      done={job.done}
      total={job.total}
      elapsed={job.started_at && formatElapsed((now - new Date(job.started_at)) / 1000)}
      action={
        <Button onClick={handleCancel} busy={stopping} disabled={job.state === 'starting'}>
          Stop
        </Button>
      }
    >
      {connectionLost && (
        <Notice tone="error">The server isn&apos;t responding. Trying again.</Notice>
      )}
      {error && <Notice tone="error">Couldn&apos;t stop it. {error}</Notice>}
    </ProgressCard>
  );
}

/** A row that shows more below it. */
function ExpandingRow({ id, label, value, children }) {
  const [open, setOpen] = useState(false);
  return (
    <Fragment>
      <Row
        label={label}
        value={<>{value} <Icon name={open ? 'chevronUp' : 'chevronDown'} size={14} /></>}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
      />
      {open && <div id={id} className={styles.more}>{children}</div>}
    </Fragment>
  );
}

const renderPeople = (people) => (
  <ul className={styles.people}>{people.map((name) => <li key={name}>{name}</li>)}</ul>
);

/** Whose names go into captions, and what was left alone. */
function Names({ edited }) {
  const { data, error, reload } = useLoad(getCaptionNames);
  if (error) {
    return <ErrorState title="Couldn't load the names" error={error} onRetry={reload} />;
  }
  if (!data) return <ListSkeleton rows={3} />;
  const { renames, unclear, unknown } = data;
  return (
    <>
      {(unclear.length > 0 || unknown.length > 0 || edited > 0) && (
        <Group title="Left alone">
          {unknown.length > 0 && (
            <ExpandingRow id="unknown" label="No contact" value={unknown.length.toLocaleString()}>
              {renderPeople(unknown)}
            </ExpandingRow>
          )}
          {unclear.length > 0 && (
            <ExpandingRow
              id="unclear"
              label="Not sure who"
              value={unclear.length.toLocaleString()}
            >
              {renderPeople(unclear)}
            </ExpandingRow>
          )}
          {edited > 0 && <Row label="Edited in Immich" value={edited.toLocaleString()} />}
        </Group>
      )}
      {renames.length > 0 && (
        <Group title="Names">
          {renames.map(({ text, name, captions, after }, index) => (
            <ExpandingRow
              key={`${text} ${name}`}
              id={`rename-${index}`}
              label={<>{name} <span className={styles.old}>{text}</span></>}
              value={plural(captions, 'caption')}
            >
              <p className={styles.example}>{after}</p>
            </ExpandingRow>
          ))}
        </Group>
      )}
    </>
  );
}

/**
 * Write the names of contacts into the captions in Immich, and undo it.
 *
 * @param {Object} captions - From useCaptions
 */
function CaptionsSection({ captions }) {
  const { status, error: loadError, running, refresh, start, cancel } = captions;
  const job = status?.job;
  // Null until the user chooses, so that a preview can still be applied after a reload
  const [chosen, setChosen] = useState(null);
  const matchNames = chosen ?? job?.match_names ?? false;
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState(null);
  // 'apply' or 'undo' while asking for confirmation
  const [confirming, setConfirming] = useState(null);
  const sectionRef = useRef(null);
  const wasRunningRef = useRef(running);
  useEffect(() => {
    // The button that was just used is gone
    if (wasRunningRef.current !== running && document.activeElement === document.body) {
      sectionRef.current?.focus({ preventScroll: true });
    }
    wasRunningRef.current = running;
  }, [running]);

  if (!status) {
    return loadError
      ? <ErrorState title="Couldn't load captions" error={loadError} onRetry={refresh} />
      : <ListSkeleton rows={3} />;
  }
  if (!status.enabled) {
    return <EmptyState icon="alert" title="Captions are off">{status.message}</EmptyState>;
  }
  if (!status.immich_configured) {
    return (
      <EmptyState icon="alert" title="Immich isn't set up">
        Set IMMICH_INSTANCE_URL and IMMICH_API_KEY, then restart the site.
      </EmptyState>
    );
  }

  const handlePreview = async () => {
    setStarting(true);
    setError(null);
    try {
      await start('preview', matchNames);
    } catch (err) {
      setError(err.message);
    } finally {
      setStarting(false);
    }
  };
  const result = describeCaptionResult(job);
  const canApply = canApplyPreview(job, matchNames);

  const renderIdle = () => (
    <>
      <Group>
        <Row
          leading={<Icon name={result?.icon || 'edit'} />}
          label={<span role="status">{result?.title || 'Use contact names in Immich captions'}</span>}
          detail={result && (
            <>
              {result.detail && <p>{result.detail}</p>}
              {job.finished_at && formatRelativeTime(job.finished_at)}
            </>
          )}
          value={canApply ? (
            <span className={styles.buttons}>
              <IconButton
                icon="refresh"
                label="Preview again"
                size={16}
                busy={starting}
                onClick={handlePreview}
              />
              <Button variant="primary" onClick={() => setConfirming('apply')}>Change</Button>
            </span>
          ) : (
            <Button
              variant={job?.state === 'finished' ? 'secondary' : 'primary'}
              onClick={handlePreview}
              busy={starting}
            >
              Preview
            </Button>
          )}
        />
        <Row
          as="label"
          leading={
            <Checkbox checked={matchNames} onChange={(e) => setChosen(e.target.checked)} />
          }
          label="Match people without a number by name"
        />
        {status.renamed > 0 && (
          <Row
            label="Original captions"
            value={
              <Button variant="dangerPlain" onClick={() => setConfirming('undo')}>Put back</Button>
            }
          />
        )}
      </Group>
      {error && (
        <div className={styles.error}>
          <Notice tone="error">Couldn&apos;t start the preview. {error}</Notice>
        </div>
      )}
      {job?.state === 'finished' && <Names key={job.id} edited={job.counts.edited} />}
    </>
  );

  return (
    <div ref={sectionRef} tabIndex={-1} className={styles.section} role="group" aria-label="Captions">
      {running
        ? <Progress job={job} connectionLost={Boolean(loadError)} onCancel={cancel} />
        : renderIdle()}
      {confirming === 'apply' && (
        <ConfirmDialog
          title={`Change ${plural(job.counts.changes, 'caption')} in Immich?`}
          confirmLabel="Change"
          onConfirm={() => start('apply', matchNames)}
          onClose={() => setConfirming(null)}
        >
          You can put the originals back later.
        </ConfirmDialog>
      )}
      {confirming === 'undo' && (
        <ConfirmDialog
          title={`Put back ${plural(status.renamed, 'original caption')}?`}
          confirmLabel="Put back"
          danger
          onConfirm={() => start('undo')}
          onClose={() => setConfirming(null)}
        >
          Names turn into numbers again. Captions you edited in Immich stay.
        </ConfirmDialog>
      )}
    </div>
  );
}

export default CaptionsSection;
