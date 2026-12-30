import { useCallback, useEffect, useRef, useState } from 'react';
import {
  getIssueFiles, getIssues, getIssueUrl, getUnclearOverlays, reviewIssues,
} from '../services/api';
import { useLoad } from '../hooks/useLoad';
import { usePagedList } from '../hooks/usePagedList';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { useWatching } from '../hooks/useWatching';
import { formatDateShort } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { describeEmpty, getKindName, isVisual, listDetails } from '../utils/issues';
import MediaModal from './MediaModal';
import { MediaTile } from './MediaInterface';
import { Button } from './ui/Button';
import Dialog from './ui/Dialog';
import { Group, Row } from './ui/Group';
import { BackButton, ListDetail, ListHeader } from './ui/ListDetail';
import { FilterMenu } from './ui/Menu';
import Notice from './ui/Notice';
import { EmptyState, ErrorState, GridSkeleton, ListSkeleton, LoadMore } from './ui/StateView';
import grid from '../styles/MediaInterface.module.css';
import styles from '../styles/Issues.module.css';

const REVIEWED = [{ value: 'true', label: 'Reviewed' }];
// Load more once this close to the end when browsing one by one
const PRELOAD_ITEMS = 5;
const READING_SECONDS = 2;

/** A file for the media viewer and the grid. */
const toMedia = (file) => ({
  ...file,
  filename: file.name,
  is_video: file.media_type === 'video',
  media_url: getIssueUrl(file.id),
  thumbnail_url: `${getIssueUrl(file.id)}/thumbnail`,
});

function FileDetails({ file }) {
  return (
    <Group>
      {listDetails(file, formatDateShort).map(([label, value]) => (
        <Row key={label} label={label} value={<span dir="auto">{value}</span>} />
      ))}
    </Group>
  );
}

/** A file that isn't a picture, or that isn't there. */
function FileDialog({ file, reviewButton, onClose }) {
  const [canPlay, setCanPlay] = useState(true);
  return (
    <Dialog
      title={file.reason}
      onClose={onClose}
      keepOnNavigate
      footer={(
        <>
          {file.has_file && (
            <a className={styles.link} href={getIssueUrl(file.id, true)} download>Download</a>
          )}
          {reviewButton}
        </>
      )}
    >
      {file.has_file && file.media_type === 'audio' && canPlay && (
        <audio
          className={styles.audio}
          controls
          src={getIssueUrl(file.id)}
          onError={() => setCanPlay(false)}
        />
      )}
      <FileDetails file={file} />
    </Dialog>
  );
}

/** The files with one reason, as thumbnails if possible. */
function FileList({ list, onOpen }) {
  if (list.loading) return <GridSkeleton className={grid.grid} tiles={12} />;
  if (list.error) {
    return <ErrorState title="Couldn't load the files" error={list.error} onRetry={list.refresh} />;
  }
  if (!list.items.length) return <EmptyState icon="check" title="Nothing left here" />;
  const pictures = list.items.filter(isVisual);
  const others = list.items.filter((file) => !isVisual(file));
  return (
    <>
      {pictures.length > 0 && (
        <ul className={grid.grid} aria-label="Photos and videos">
          {pictures.map((file) => (
            <li key={file.id}>
              <MediaTile
                item={toMedia(file)}
                label={`${file.media_type === 'video' ? 'Video' : 'Photo'} ${file.name || ''}`}
                onOpen={() => onOpen(file.id)}
              />
            </li>
          ))}
        </ul>
      )}
      {others.length > 0 && (
        <div className={styles.column}>
          <Group>
            {others.map((file) => (
              <Row
                key={file.id}
                label={<span dir="auto">{file.name || 'Unknown name'}</span>}
                detail={[file.export, file.folder].filter(Boolean).join(' / ')}
                onClick={() => onOpen(file.id)}
              />
            ))}
          </Group>
        </div>
      )}
      <LoadMore list={list} />
    </>
  );
}

/** One reason: its files, and the one that is open. */
function Reason({
  wanted, itemId, isReviewed, version, notice, onOpen, onReview, onBack,
}) {
  const fetchPage = useCallback(async (page) => {
    const data = await getIssueFiles({ ...wanted, ...page });
    return { total: data.total, items: data.files };
  }, [wanted]);
  const list = usePagedList(fetchPage, version);
  const { items, loadMore } = list;
  const headingRef = useRef(null);
  const index = itemId ? items.findIndex((file) => file.id === itemId) : -1;
  const file = items[index];

  useEffect(() => {
    if (index >= 0 && index >= items.length - PRELOAD_ITEMS) loadMore();
  }, [index, items.length, loadMore]);

  const isOnPicture = file && isVisual(file);
  const isNear = (step) => items[index + step] && isVisual(items[index + step]);
  const browse = (step) => onOpen(items[index + step].id, { replace: true });
  const review = async (ids) => {
    // The open file leaves the list, so go on with the one next to it
    const next = ids && isOnPicture && (items[index + 1] || items[index - 1]);
    if (await onReview(ids) && ids) {
      onOpen(next && isVisual(next) ? next.id : null, { replace: true });
    } else {
      headingRef.current?.focus({ preventScroll: true });
    }
  };
  const label = isReviewed ? 'Mark as not reviewed' : 'Mark as reviewed';
  const reviewButton = file && (
    <Button icon={isReviewed ? undefined : 'check'} onClick={() => review([file.id])}>{label}</Button>
  );

  return (
    <div className={styles.detail}>
      <header className={styles.header}>
        <BackButton label="Back to issues" onClick={onBack} />
        <div className={styles.heading}>
          <h2 ref={headingRef} tabIndex={-1} className={styles.title}>{wanted.reason}</h2>
          <p className={styles.secondary}>
            {getKindName(wanted.kind)}
            {list.total > 0 && `, ${plural(list.total, 'file')}`}
          </p>
        </div>
        {list.total > 0 && (
          <Button onClick={() => review(null)}>
            {isReviewed ? 'Mark all as not reviewed' : 'Mark all as reviewed'}
          </Button>
        )}
      </header>
      <div className={styles.scroller} data-scroller>
        {notice}
        <FileList list={list} onOpen={onOpen} />
      </div>
      {file && (isOnPicture ? (
        <MediaModal
          item={toMedia(file)}
          info={(
            <>
              <h2 className={styles.reason}>{file.reason}</h2>
              <FileDetails file={file} />
              {reviewButton}
            </>
          )}
          onClose={() => onOpen(null)}
          onPrevious={isNear(-1) ? () => browse(-1) : null}
          onNext={isNear(1) ? () => browse(1) : null}
        />
      ) : (
        <FileDialog file={file} reviewButton={reviewButton} onClose={() => onOpen(null)} />
      ))}
    </div>
  );
}

/** Kinds of issues, each with its reasons. */
function Kinds({ data, overlays, selected, onSelect }) {
  return (
    <>
      {data.kinds.map(({ kind, total, reasons }) => (
        <Group
          key={kind}
          title={getKindName(kind)}
          accessory={reasons.length > 1
            && <span className={styles.count}>{total.toLocaleString()}</span>}
        >
          {reasons.map(({ reason, count }) => (
            <Row
              key={reason}
              label={reason}
              value={count.toLocaleString()}
              aria-current={selected.kind === kind && selected.reason === reason ? 'true' : undefined}
              onClick={data.shows_files ? () => onSelect({ kind, reason }) : undefined}
            />
          ))}
        </Group>
      ))}
      {overlays.length > 0 && (
        <Group title="Unclear Snapchat overlays">
          {overlays.map(({ run, exports: names, count }) => (
            <Row
              key={run}
              label={names.join(', ') || 'Older output'}
              value={count.toLocaleString()}
              onClick={() => {
                window.location.hash = run === 'older' ? 'exports' : `exports?run=${run}`;
              }}
            />
          ))}
        </Group>
      )}
      {data.unchecked.length > 0 && (
        <Group title="Not checked for lost files" footer="Process them again to check them">
          {data.unchecked.map((name) => <Row key={name} label={<span dir="auto">{name}</span>} />)}
        </Group>
      )}
    </>
  );
}

const loadNoOverlays = async () => ({ runs: [] });

function Issues({
  visits, kind, reason, itemId, runId, urlFilters, onOpen, onFiltersChange, dataVersion, onChange,
}) {
  const { filters, setFilters } = useUrlFilters(urlFilters, onFiltersChange);
  const { platforms, exports: names, reviewed } = filters;
  const [changes, setChanges] = useState(0);
  const version = `${visits} ${dataVersion} ${changes}`;
  const load = useCallback(
    () => getIssues({ platforms, exports: names, reviewed, run: runId }),
    [platforms, names, reviewed, runId]
  );
  const { data: latest, error, reload } = useLoad(load, version);
  // A failed reload is no reason to close what is open
  const lastRef = useRef(null);
  if (latest) lastRef.current = latest;
  const data = latest || lastRef.current;
  const isPlain = !platforms.length && !names.length && !reviewed && !runId;
  const overlays = useLoad(isPlain ? getUnclearOverlays : loadNoOverlays, version);
  const [undo, setUndo] = useState(null);
  const [failure, setFailure] = useState(null);

  useEffect(() => {
    if (!data?.is_reading) return;
    const timer = setTimeout(reload, READING_SECONDS * 1000);
    return () => clearTimeout(timer);
  }, [data, reload]);

  const wantedKey = JSON.stringify({ kind, reason, platforms, exports: names, reviewed, run: runId });
  const wanted = useStable(wantedKey);

  const review = async (options, isReviewed) => {
    setFailure(null);
    try {
      const { ids } = await reviewIssues({ ...options, reviewed: isReviewed });
      setChanges((count) => count + 1);
      onChange();
      return ids;
    } catch (err) {
      setFailure(err.message);
      return null;
    }
  };
  const handleReview = async (ids) => {
    const done = await review(ids ? { ids } : wanted, !reviewed);
    if (done) setUndo({ ids: done, reviewed });
    return Boolean(done);
  };
  const handleUndo = async () => {
    if (await review({ ids: undo.ids }, undo.reviewed)) setUndo(null);
  };
  const open = (target) => {
    setUndo(null);
    setFailure(null);
    onOpen({ kind: null, reason: null, item: null, ...target });
  };

  const notice = (failure || undo) && (
    <div className={styles.notice}>
      {failure ? (
        <Notice tone="error">Couldn&apos;t save that. {failure}</Notice>
      ) : (
        <Notice action={{ label: 'Undo', onClick: handleUndo }}>
          {`Marked ${plural(undo.ids.length, 'file')} as ${undo.reviewed ? 'not reviewed' : 'reviewed'}`}
        </Notice>
      )}
    </div>
  );

  let content = <ListSkeleton rows={4} />;
  if (data) {
    const empty = describeEmpty(data, platforms.length > 0 || names.length > 0 || Boolean(runId), reviewed);
    content = (
      <>
        {empty && !overlays.data?.runs.length && <EmptyState {...empty} />}
        <Kinds
          data={{ ...data, unchecked: isPlain ? data.unchecked : [] }}
          overlays={overlays.data?.runs || []}
          selected={{ kind, reason }}
          onSelect={open}
        />
        {!data.shows_files && data.total > 0 && (
          <p className={styles.secondary}>Files are only shown if the site has a password.</p>
        )}
      </>
    );
  } else if (error) {
    content = <ErrorState title="Couldn't load the issues" error={error} onRetry={reload} />;
  }
  const toOptions = (choices, chosen) => [
    ...choices,
    ...chosen.filter((name) => !choices.some((choice) => choice.name === name)).map((name) => ({ name })),
  ].map(({ name, count }) => ({ value: name, label: name, count }));

  const sidebar = (
    <>
      <ListHeader
        title="Issues"
        count={data?.total}
        actions={(
          <FilterMenu
            sections={[
              {
                title: 'Platform',
                options: toOptions(data?.platforms || [], platforms),
                selected: platforms,
                onChange: (value) => setFilters({ platforms: value }),
              },
              {
                title: 'Export',
                options: toOptions(data?.exports || [], names),
                selected: names,
                onChange: (value) => setFilters({ exports: value }),
              },
              {
                title: 'Show',
                options: REVIEWED,
                selected: reviewed ? ['true'] : [],
                onChange: (value) => setFilters({ reviewed: value.length > 0 }),
              },
            ].filter(({ options }) => options.length > 0)}
          />
        )}
      >
        {runId && (
          <div className={styles.oneRun}>
            <span className={styles.secondary}>From one run</span>
            <Button variant="plain" onClick={() => open({ run: null })}>Show all</Button>
          </div>
        )}
      </ListHeader>
      <div className={styles.kinds} data-scroller>{content}</div>
    </>
  );
  const isOpen = Boolean(kind && reason);
  return (
    <ListDetail sidebar={sidebar} showDetail={isOpen}>
      {isOpen ? (
        <Reason
          key={`${kind} ${reason}`}
          wanted={wanted}
          itemId={itemId}
          isReviewed={reviewed}
          version={version}
          notice={notice}
          onOpen={(item, options) => onOpen({ item }, options)}
          onReview={handleReview}
          onBack={() => open({})}
        />
      ) : <EmptyState icon="alert" title="Select an issue" />}
    </ListDetail>
  );
}

/** An object that stays the same as long as its JSON does. */
function useStable(json) {
  const ref = useRef({});
  if (ref.current.json !== json) ref.current = { json, value: JSON.parse(json) };
  return ref.current.value;
}

/**
 * Everything that runs couldn't process, by kind and reason.
 *
 * @param {boolean} visible - Whether this tab is open. Nothing is loaded while it isn't.
 * @param {string} kind - The open group, from the URL, together with reason
 * @param {string} itemId - The open file
 * @param {string} runId - Only show issues of this run
 * @param {function} onOpen - Called with what changes in the URL
 * @param {function} onChange - Called when issues were marked
 */
function IssuesInterface({ visible, ...props }) {
  const { visits } = useWatching(visible);
  if (!visits) return null;
  return <Issues visits={visits} {...props} />;
}

export default IssuesInterface;
