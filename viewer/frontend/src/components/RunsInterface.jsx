import { useCallback, useMemo, useRef, useState } from 'react';
import { getRunExports, getRunsStatus } from '../services/api';
import { useLoad } from '../hooks/useLoad';
import { useRunHistory } from '../hooks/useRuns';
import { useWatching } from '../hooks/useWatching';
import { formatRelativeTime } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { describeStatus, getRunName } from '../utils/runs';
import ExportsPage from './runs/ExportsPage';
import RunDetail from './runs/RunDetail';
import { StatusIcon } from './runs/RunStatus';
import StartRunDialog from './runs/StartRunDialog';
import { Button } from './ui/Button';
import { ListDetail, ListHeader, ListRow, PagedRows } from './ui/ListDetail';
import Notice from './ui/Notice';
import { EmptyState, ErrorState, ListSkeleton } from './ui/StateView';
import styles from '../styles/Runs.module.css';

/** Past runs next to one of them, or next to the exports. */
function Runs({ status, watching, visits, runId, showExports, onOpen }) {
  const history = useRunHistory(watching);
  const { items, refresh } = history;
  // The exports have their last run, so they change with the runs
  const states = items.map((run) => `${run.id} ${run.state} ${run.cancelling} ${run.files_missing}`).join();
  const exports = useLoad(getRunExports, `${visits} ${states}`);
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
      open({});
      setNotice(`Added ${plural(runs.length, 'run')}. They run one after another.`);
    }
  };

  const sidebar = (
    <>
      <ListHeader
        title="Runs"
        actions={<Button icon="play" onClick={() => open({ view: 'exports' })}>New run</Button>}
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
          children: 'Choose an export to process. Its run will show up here.',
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
    <ListDetail sidebar={sidebar} showDetail={Boolean(runId || showExports)}>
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
          canRunAgain={(run) => findExports(run).every((item) => item?.processors.length)}
          onRunAgain={(run) => setStarting({
            exports: findExports(run), defaultUpload: run.upload,
          })}
          onChange={refresh}
          onBack={() => open({})}
        />
      ) : (
        <ExportsPage
          exports={exports}
          selected={selected}
          onSelect={setSelected}
          onRun={(chosen) => setStarting({ exports: chosen })}
          onBack={() => open({})}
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
 * Process exports with memoria, and see how that goes.
 *
 * @param {boolean} visible - Whether this tab is open. Nothing is loaded while it isn't.
 * @param {string} runId - Run to show, from the URL
 * @param {boolean} showExports - Show the exports instead of the runs, on a phone
 * @param {function} onOpen - Called with {run} or {view}, or neither for the list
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
  if (data?.enabled) return <Runs {...props} status={data} onOpen={handleOpen} />;

  let content = <ListSkeleton rows={4} />;
  if (data) {
    content = <EmptyState icon="alert" title="Runs are off">{data.message}</EmptyState>;
  } else if (status.error) {
    content = (
      <ErrorState title="Couldn't load the runs" error={status.error} onRetry={status.reload} />
    );
  }
  return <div className={styles.whole}>{content}</div>;
}

export default RunsInterface;
