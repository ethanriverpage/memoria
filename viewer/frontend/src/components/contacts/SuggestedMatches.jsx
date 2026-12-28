import { useId, useState } from 'react';
import { acceptSuggestedMatch, rejectSuggestedMatch } from '../../services/api';
import { getContactName } from '../../utils/contacts';
import { plural } from '../../utils/format';
import { PlatformBadge } from '../common/PlatformIcon';
import { Button } from '../ui/Button';
import { Group } from '../ui/Group';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import styles from '../../styles/Contacts.module.css';

const SKIPPED_KEY = 'skippedSuggestions';

function loadSkipped() {
  try {
    return JSON.parse(sessionStorage.getItem(SKIPPED_KEY)) || [];
  } catch {
    return [];
  }
}

function saveSkipped(ids) {
  try {
    sessionStorage.setItem(SKIPPED_KEY, JSON.stringify(ids));
  } catch {
    // They come back sooner
  }
}

/** Why two contacts may be the same, in plain words. */
function describeMatch({ confidence, reason }) {
  const reasons = (reason || '')
    .replace(/shared token/g, 'shared word')
    .split(';')
    .map((part) => part.trim())
    .filter(Boolean);
  return [`${Math.round(confidence * 100)}% match`, ...reasons].join(', ');
}

function Suggestion({ suggestion, contacts, onMerged, onRejected, onSkip }) {
  // 'merge' or 'reject' while that runs
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  const run = async (action, request, onDone) => {
    setBusy(action);
    setError(null);
    try {
      onDone(await request(suggestion.id));
    } catch (err) {
      setError(err.message);
      setBusy(null);
    }
  };

  return (
    <li className={styles.suggestion}>
      {contacts.map((contact) => (
        <div key={contact?.id} className={styles.pair}>
          <span className={styles.pairName} dir="auto">{getContactName(contact)}</span>
          <PlatformBadge platforms={contact?.platforms} />
        </div>
      ))}
      <p className={styles.secondary}>{describeMatch(suggestion)}</p>
      <div className={styles.suggestionActions}>
        <Button
          variant="primary"
          busy={busy === 'merge'}
          disabled={Boolean(busy)}
          onClick={() => run('merge', acceptSuggestedMatch, (merged) => onMerged(suggestion, merged))}
        >
          Merge
        </Button>
        <Button
          busy={busy === 'reject'}
          disabled={Boolean(busy)}
          onClick={() => run('reject', rejectSuggestedMatch, () => onRejected(suggestion))}
        >
          Not the same
        </Button>
        {onSkip && (
          <Button variant="plain" disabled={Boolean(busy)} onClick={() => onSkip(suggestion)}>
            Later
          </Button>
        )}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
    </li>
  );
}

/**
 * Contacts that may be the same person, folded away above the list of contacts.
 *
 * @param {Array} suggestions
 * @param {function} onMerged - Called with the suggestion and the merged contact
 * @param {function} onRejected - Called with the suggestion
 */
export function SuggestedMatches({ suggestions, onMerged, onRejected }) {
  const [open, setOpen] = useState(false);
  const [skipped, setSkipped] = useState(loadSkipped);
  const listId = useId();

  const visible = suggestions.filter(({ id }) => !skipped.includes(id));
  const changeSkipped = (ids) => {
    setSkipped(ids);
    saveSkipped(ids);
  };

  if (suggestions.length === 0) return null;
  return (
    <div className={styles.suggestions}>
      <button
        type="button"
        className={styles.suggestionsToggle}
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
      >
        <Icon name="people" />
        <span>{plural(visible.length, 'possible duplicate')}</span>
        <Icon name="chevronRight" size={14} />
      </button>
      {open && (
        <div id={listId}>
          <ul>
            {visible.map((suggestion) => (
              <Suggestion
                key={suggestion.id}
                suggestion={suggestion}
                contacts={[suggestion.contact_a, suggestion.contact_b]}
                onMerged={onMerged}
                onRejected={onRejected}
                onSkip={() => changeSkipped([...skipped, suggestion.id])}
              />
            ))}
          </ul>
          {visible.length < suggestions.length && (
            <div className={styles.suggestionNote}>
              <Button variant="plain" onClick={() => changeSkipped([])}>
                Show {suggestions.length - visible.length} set aside
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Contacts that may be the same person as the one that is open. */
export function ContactMatches({ suggestions, contactId, onMerged, onRejected }) {
  const matches = suggestions.filter(
    ({ contact_a: a, contact_b: b }) => a?.id === contactId || b?.id === contactId
  );
  if (matches.length === 0) return null;
  return (
    <Group title={matches.length === 1 ? 'Possible duplicate' : 'Possible duplicates'}>
      <ul className={styles.matches}>
        {matches.map((suggestion) => (
          <Suggestion
            key={suggestion.id}
            suggestion={suggestion}
            contacts={[suggestion.contact_a, suggestion.contact_b]}
            onMerged={onMerged}
            onRejected={onRejected}
          />
        ))}
      </ul>
    </Group>
  );
}
