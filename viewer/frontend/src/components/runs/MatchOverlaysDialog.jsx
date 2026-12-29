import { useId, useState } from 'react';
import { getOverlayFileUrl } from '../../services/api';
import { formatDateAndTime } from '../../utils/dateFormat';
import { chooseOverlay, describeOrigin, getMatches } from '../../utils/overlays';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import FileIcon from '../ui/FileIcon';
import styles from '../../styles/Overlays.module.css';

const prefersStillness = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const range = (count) => Array.from({ length: count }, (_, i) => i);

/** A video with the chosen overlay on it, above the overlays to choose from. */
function VideoChoice({ label, videoUrl, overlayUrls, value, isUsed, onChange }) {
  const name = useId();
  // 'loading', 'ready' or 'failed'
  const [state, setState] = useState('loading');
  return (
    <fieldset className={styles.choice}>
      <legend className={styles.srOnly}>{label}</legend>
      <div className={styles.preview}>
        {state === 'failed' ? (
          <div className={styles.unavailable} role="alert">
            <FileIcon type="video" size={40} />
            <p>This video can&apos;t be shown.</p>
          </div>
        ) : (
          <video
            src={videoUrl}
            className={`${styles.video} ${state === 'loading' ? styles.loading : ''}`}
            aria-label={label}
            onLoadedMetadata={() => setState('ready')}
            onError={() => setState('failed')}
            controls
            autoPlay={!prefersStillness()}
            loop
            muted
            playsInline
          />
        )}
        {Number.isInteger(value) && (
          <img src={overlayUrls[value]} alt="" className={styles.overlay} />
        )}
      </div>
      <div className={styles.options}>
        {[...overlayUrls, null].map((url, i) => {
          const option = url === null ? null : i;
          return (
            <label
              key={i}
              className={`${styles.option} ${isUsed(option) ? styles.used : ''}`}
            >
              <input
                type="radio"
                name={name}
                checked={value === option}
                onChange={() => onChange(option)}
              />
              {url === null ? 'None' : <img src={url} alt={`Overlay ${i + 1}`} />}
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

function CaseMatcher({ runId, item, chosen, matches, onChoose }) {
  const texts = [...new Set(item.messages.map(({ content }) => content).filter(Boolean))];
  const overlayUrls = range(item.overlays).map(
    (i) => getOverlayFileUrl(runId, item.id, 'overlays', i)
  );
  return (
    <>
      <p className={styles.origin} dir="auto">{describeOrigin(item.messages)}</p>
      <p className={styles.secondary}>{formatDateAndTime(item.created)}</p>
      {texts.map((text) => <p key={text} className={styles.text} dir="auto">{text}</p>)}
      <div className={styles.choices}>
        {range(item.videos).map((video) => (
          <VideoChoice
            key={video}
            label={`Video ${video + 1}`}
            videoUrl={getOverlayFileUrl(runId, item.id, 'videos', video)}
            overlayUrls={overlayUrls}
            value={(matches || chosen)[video]}
            isUsed={(overlay) => overlay !== null && chosen[video] !== overlay
              && chosen.includes(overlay)}
            onChange={(overlay) => onChoose(chooseOverlay(chosen, video, overlay))}
          />
        ))}
      </div>
    </>
  );
}

const startChoice = (item) => Array(item.videos).fill(undefined);

/**
 * Choose the overlays of the videos, one message after the other.
 *
 * @param {Array} cases - From getOverlayCases(), at least one
 * @param {function} onSave - Called with a case and the number of the overlay for each video
 */
function MatchOverlaysDialog({ runId, cases, onSave, onClose }) {
  const [index, setIndex] = useState(0);
  const item = cases[index];
  const [chosen, setChosen] = useState(() => startChoice(item));
  const matches = getMatches(chosen, item.overlays);

  const goOn = () => {
    const next = cases[index + 1];
    if (!next) {
      onClose();
      return;
    }
    setIndex(index + 1);
    setChosen(startChoice(next));
  };
  const handleSave = () => {
    onSave(item, matches);
    goOn();
  };

  return (
    <Dialog
      title="Match overlays"
      width={Math.min(Math.max(item.videos, 2), 3) * 250 + 40}
      onClose={onClose}
      footer={
        <>
          <span className={styles.position} role="status">
            {cases.length > 1 && `${index + 1} of ${cases.length}`}
          </span>
          <Button onClick={goOn}>Skip</Button>
          <Button variant="primary" onClick={handleSave} disabled={!matches}>Save</Button>
        </>
      }
    >
      <CaseMatcher
        key={item.id}
        runId={runId}
        item={item}
        chosen={chosen}
        matches={matches}
        onChoose={setChosen}
      />
    </Dialog>
  );
}

export default MatchOverlaysDialog;
