import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getRunExports, getRunsStatus } from '../services/api';
import { useLoad } from '../hooks/useLoad';
import { useRunHistory } from '../hooks/useRuns';
import { useWatching } from '../hooks/useWatching';
import { formatRelativeTime } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { canRun, describeStatus, getRunName } from '../utils/runs';
import ExportsPage from './runs/ExportsPage';
import RunDetail from './runs/RunDetail';
import { StatusIcon } from './runs/RunStatus';
import StartRunDialog from './runs/StartRunDialog';
import { Button } from './ui/Button';
import { BackButton, ListDetail, ListHeader, ListRow, PagedRows } from './ui/ListDetail';
import Notice from './ui/Notice';
import { EmptyState, ErrorState, ListSkeleton } from './ui/StateView';
import styles from '../styles/Runs.module.css';

// How long to wait before asking again for exports that are looked into
const CHECKING_INTERVAL = 1000;

/** The parts of a run to do again: those that didn't work, or else all of them. */
function getParts(run) {
  const parts = { messages: Boolean(run.messages), process: run.process, upload: run.upload };
  if (run.messages?.state === 'succeeded' && run.process && run.state !== 'succeeded') {
    parts.messages = false;
  } else if (run.messages && run.messages.state !== 'succeeded' && run.state === 'succeeded') {
    parts.process = false;
    parts.upload = false;
  }
  return parts;
}

/** Past runs next to one of them, or next to the exports. */
function Runs({
  status, watching, visits, runId, showRuns, onOpen, onRunsChange, dataVersion,
}) {
  const history = useRunHistory(watching);
  const { items, refresh } = history;
  // The exports have their last run, so they change with the runs
  const states = items.map(
    (run) => `${run.id} ${run.state} ${run.messages?.state} ${run.cancelling} ${run.files_missing}`
  ).join();
  const lookAgainRef = useRef(false);
  const loadExports = useCallback(() => {
    const again = lookAgainRef.current;
    lookAgainRef.current = false;
    return getRunExports(again);
  }, []);
  const exports = useLoad(loadExports, `${visits} ${dataVersion} ${states}`);
  const { reload } = exports;
  const lookAgain = useCallback(() => {
    lookAgainRef.current = true;
    reload();
  }, [reload]);
  // The server looks into new exports meanwhile
  useEffect(() => {
    if (!exports.data?.checking || !watching) return undefined;
    const timer = setTimeout(reload, CHECKING_INTERVAL);
    return () => clearTimeout(timer);
  }, [exports.data, watching, reload]);
  // Other tabs show the new messages
  useEffect(() => {
    onRunsChange();
  }, [states, onRunsChange]);
  const [selected, setSelected] = useState([]);
  // Props of the open StartRunDialog
  const [starting, setStarting] = useState(null);
  const [notice, setNotice] = useState(null);

  const exportsByName = useMemo(
    () => new Map((exports.data?.exports || []).map((item) => [item.name, item])),
    [exports.data]
  );
  const findExports = (run) => run.exports.map((name) => exportsByName.get(name));

  const open = (changes) => {
    setNotice(null);
    onOpen(changes);
  };

  const handleStarted = (runs) => {
    setStarting(null);
    if (runs.length === 1) {
      open({ run: runs[0].id });
    } else {
      setSelected([]);
      open({ view: 'runs' });
      setNotice(`Added ${plural(runs.length, 'run')}`);
    }
  };

  const sidebar = (
    <>
      <ListHeader
        title="Runs"
        back={<BackButton label="Back to exports" onClick={() => open({})} />}
        actions={<Button icon="play" onClick={() => open({})}>New run</Button>}
      >
        {notice && (
          <Notice action={{ label: 'Dismiss', onClick: () => setNotice(null) }}>{notice}</Notice>
        )}
      </ListHeader>
      <PagedRows
        list={history}
        noun="runs"
        empty={{
          icon: 'clock',
          title: 'No runs yet',
        }}
        renderRow={(run) => {
          const runStatus = describeStatus(run);
          return (
            <ListRow
              avatar={
                <span className={styles.avatar}><StatusIcon status={runStatus} size={20} /></span>
              }
              name={getRunName(run)}
              subtitle={`${runStatus.label} · ${formatRelativeTime(run.created_at)}`}
              selected={run.id === runId}
              onClick={() => open({ run: run.id })}
            />
          );
        }}
      />
    </>
  );

  return (
    <ListDetail sidebar={sidebar} showDetail={Boolean(runId || !showRuns)}>
      {runId ? (
        <RunDetail
          key={runId}
          runId={runId}
          watching={watching}
          canUpload={status.immich_configured}
          onUploading={(run) => {
            refresh();
            open({ run: run.id });
          }}
          canRunAgain={(run) => run.exports.length > 0
            && findExports(run).every((item) => item && canRun(item))}
          onRunAgain={(run) => setStarting({ exports: findExports(run), defaults: getParts(run) })}
          onChange={refresh}
          onBack={() => open({ view: 'runs' })}
        />
      ) : (
        <ExportsPage
          exports={{ ...exports, reload: lookAgain }}
          status={status}
          selected={selected}
          onSelect={setSelected}
          onRun={(chosen) => setStarting({ exports: chosen })}
          onChange={refresh}
          onShowRuns={() => open({ view: 'runs' })}
        />
      )}
      {starting && (
        <StartRunDialog
          {...starting}
          status={status}
          onStarted={handleStarted}
          onChange={refresh}
          onClose={() => setStarting(null)}
        />
      )}
    </ListDetail>
  );
}

/**
 * Add the messages of exports to the viewer, process their files, and see how that goes.
 *
 * @param {boolean} visible - Whether this tab is open. Nothing is loaded while it isn't.
 * @param {string} runId - Run to show, from the URL
 * @param {boolean} showRuns - Show the runs instead of the exports, on a phone
 * @param {function} onOpen - Called with {run} or {view}, or neither for the exports
 * @param {function} onRunsChange - Called when runs started, ended or went on
 * @param {number} dataVersion - Changes when messages or contacts did
 */
function RunsInterface({ visible, ...props }) {
  const { watching, visits } = useWatching(visible);
  if (!visits) return null;
  return <RunsWithStatus watching={watching} visits={visits} {...props} />;
}

function RunsWithStatus(props) {
  const [changes, setChanges] = useState(0);
  const status = useLoad(getRunsStatus, `${props.visits} ${changes}`);
  const lastRef = useRef(null);
  if (status.data) lastRef.current = status.data;
  const { onOpen } = props;
  const handleOpen = useCallback((target) => {
    // Runs use up space
    setChanges((count) => count + 1);
    onOpen({ run: null, view: null, ...target });
  }, [onOpen]);

  // A failed reload is no reason to close what is open
  const data = status.data || lastRef.current;
  if (data?.enabled || data?.messages.enabled) return <Runs {...props} status={data} onOpen={handleOpen} />;

  let content = <ListSkeleton rows={4} />;
  if (data) {
    content = <EmptyState icon="alert" title="Exports are off">{data.message}</EmptyState>;
  } else if (status.error) {
    content = (
      <ErrorState title="Couldn't load the exports" error={status.error} onRetry={status.reload} />
    );
  }
  return <div className={styles.whole}>{content}</div>;
}

export default RunsInterface;
