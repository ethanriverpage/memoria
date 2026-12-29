import { useCallback, useEffect, useRef, useState } from 'react';
import { getOverlayCases, matchOverlays, startCheck } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { plural } from '../../utils/format';
import { isActive } from '../../utils/runs';
import { Spinner } from '../ui/Button';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import MatchOverlaysDialog from './MatchOverlaysDialog';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

const DONE = { icon: 'check', tone: 'success' };

/**
 * The Snapchat videos of a finished run whose overlay the user has to choose.
 *
 * Saving goes on in the background, so that the next message can be looked at meanwhile.
 *
 * @param {function} refresh - Loads the run again
 */
function OverlayMatching({ run, refresh }) {
  const load = useCallback(() => getOverlayCases(run.id), [run.id]);
  const { data, error: loadError, reload } = useLoad(load);
  // The cases that were there when the dialog was opened
  const [open, setOpen] = useState(null);
  const [sent, setSent] = useState([]);
  const [saving, setSaving] = useState(0);
  const [error, setError] = useState(null);
  const hasNewFilesRef = useRef(false);
  const sectionRef = useRef(null);

  const { id, can_check: canCheck } = run;
  useEffect(() => {
    if (saving || open || !hasNewFilesRef.current) return;
    hasNewFilesRef.current = false;
    if (canCheck !== 'available') return;
    // Finds out that the new files aren't in Immich yet, so that they can be uploaded
    startCheck(id).catch(() => {}).then(refresh);
  }, [saving, open, id, canCheck, refresh]);

  const cases = (data?.cases || []).filter((item) => !sent.includes(item.id));
  const isDone = !cases.length && sent.length > 0;
  useEffect(() => {
    // The button that opened the dialog is gone
    if (isDone && !open && document.activeElement === document.body) {
      sectionRef.current?.focus({ preventScroll: true });
    }
  }, [isDone, open]);

  if (loadError) {
    return (
      <Notice tone="error" action={{ label: 'Try again', onClick: reload }}>
        Couldn&apos;t load the overlays to match. {loadError}
      </Notice>
    );
  }
  if (!data) return null;
  if (!cases.length && !isDone) return null;

  const handleSave = async (item, overlays) => {
    setError(null);
    setSent((prev) => [...prev, item.id]);
    setSaving((count) => count + 1);
    try {
      await matchOverlays(id, item.id, overlays);
      if (overlays.some((overlay) => overlay !== null)) hasNewFilesRef.current = true;
    } catch (err) {
      setError(err.message);
      setSent((prev) => prev.filter((other) => other !== item.id));
    }
    setSaving((count) => count - 1);
  };

  let detail = plural(cases.length, 'message');
  const isUploading = Boolean(run.later_upload && isActive(run.later_upload));
  if (isUploading) detail = 'Available after the upload';
  else if (run.is_checking) detail = 'Available after the archive check';
  return (
    <div
      ref={sectionRef}
      tabIndex={-1}
      className={styles.check}
      role="group"
      aria-label="Snapchat overlays"
    >
      <Group>
        {isDone ? (
          <Row
            label={saving ? 'Adding overlays' : 'Snapchat overlays matched'}
            value={saving ? <Spinner /> : <StatusIcon status={DONE} size={16} />}
          />
        ) : (
          <Row
            label="Match Snapchat overlays"
            detail={detail}
            value={saving > 0 ? <Spinner /> : undefined}
            onClick={() => setOpen(cases)}
            disabled={isUploading || run.is_checking}
          />
        )}
      </Group>
      {error && <Notice tone="error">{error}</Notice>}
      {open && (
        <MatchOverlaysDialog
          runId={id}
          cases={open}
          onSave={handleSave}
          onClose={() => setOpen(null)}
        />
      )}
    </div>
  );
}

export default OverlayMatching;
