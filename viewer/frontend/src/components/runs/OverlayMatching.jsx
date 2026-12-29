import { useCallback, useEffect, useRef, useState } from 'react';
import { getOverlayCases, matchOverlays } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { plural } from '../../utils/format';
import { Spinner } from '../ui/Button';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import MatchOverlaysDialog from './MatchOverlaysDialog';
import { StatusIcon } from './RunStatus';
import styles from '../../styles/Runs.module.css';

const DONE = { icon: 'check', tone: 'success' };

/**
 * The Snapchat videos of an output whose overlay the user has to choose.
 *
 * Saving goes on in the background, so that the next message can be looked at meanwhile.
 *
 * @param {string} id - The run, or OLDER_OUTPUT
 * @param {string} place - Added to the number of messages, such as " in older output"
 * @param {string} blocked - Why it isn't possible now
 * @param {string} doneDetail - What to do once new videos were made
 * @param {function} onAdded - Called when new videos were made and nothing is open
 */
function OverlayMatching({ id, place = '', blocked, doneDetail, onAdded }) {
  const load = useCallback(() => getOverlayCases(id), [id]);
  const { data, error: loadError, reload } = useLoad(load);
  // The cases that were there when the dialog was opened
  const [open, setOpen] = useState(null);
  const [sent, setSent] = useState([]);
  const [saving, setSaving] = useState(0);
  const [error, setError] = useState(null);
  const [hasNewFiles, setHasNewFiles] = useState(false);
  const isReportedRef = useRef(true);
  const sectionRef = useRef(null);

  useEffect(() => {
    if (saving || open || isReportedRef.current) return;
    isReportedRef.current = true;
    onAdded?.();
  }, [saving, open, onAdded]);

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
      if (overlays.some((overlay) => overlay !== null)) {
        isReportedRef.current = false;
        setHasNewFiles(true);
      }
    } catch (err) {
      setError(err.message);
      setSent((prev) => prev.filter((other) => other !== item.id));
    }
    setSaving((count) => count - 1);
  };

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
            detail={!saving && hasNewFiles && doneDetail}
            value={saving ? <Spinner /> : <StatusIcon status={DONE} size={16} />}
          />
        ) : (
          <Row
            label="Match Snapchat overlays"
            detail={blocked || `${plural(cases.length, 'message')}${place}`}
            value={saving > 0 ? <Spinner /> : undefined}
            onClick={() => setOpen(cases)}
            disabled={Boolean(blocked)}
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
