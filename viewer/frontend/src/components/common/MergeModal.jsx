import { useEffect, useState } from 'react';
import { listContacts, mergeContacts, setContactAsMe } from '../../services/api';
import { getContactName } from '../../utils/contacts';
import { plural } from '../../utils/format';
import Avatar from '../ui/Avatar';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import { SearchField } from '../ui/Field';
import Notice from '../ui/Notice';
import { PlatformBadge } from './PlatformIcon';
import styles from '../../styles/Contacts.module.css';

const SEARCH_DELAY = 250;

/**
 * Merge a contact into another one.
 *
 * For the user's own contact, the other one becomes the user. This way it can have the
 * name and photo from Weaver.
 *
 * @param {Object} sourceContact - The contact that is removed
 * @param {function} onMerged - Called with the ID of the contact that is kept
 */
function MergeModal({ sourceContact, onMerged, onClose }) {
  const [query, setQuery] = useState('');
  // Null until the first search is done
  const [results, setResults] = useState(null);
  const [target, setTarget] = useState(null);
  const [merging, setMerging] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!query.trim()) {
      setResults(null);
      return;
    }
    let current = true;
    const timer = setTimeout(async () => {
      try {
        const { items } = await listContacts({ search: query.trim(), limit: 10 });
        if (!current) return;
        setResults(items.filter((contact) => contact.id !== sourceContact.id));
        setError(null);
      } catch (err) {
        if (current) setError(`Couldn't search. ${err.message}`);
      }
    }, SEARCH_DELAY);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [query, sourceContact.id]);

  const handleMerge = async () => {
    setMerging(true);
    setError(null);
    try {
      if (sourceContact.is_me) await setContactAsMe(target.id);
      else await mergeContacts(sourceContact.id, target.id);
    } catch (err) {
      setError(`Couldn't merge. ${err.message}`);
      setMerging(false);
      return;
    }
    onClose();
    onMerged(target.id);
  };

  const handleClose = () => {
    if (!merging) onClose();
  };

  const sourceName = getContactName(sourceContact);
  const texts = sourceContact.is_me ? {
    title: 'Choose my contact',
    action: 'This is me',
    intro: 'Which contact is you?',
    result: `${getContactName(target)} becomes your contact.`,
  } : {
    title: `Merge ${sourceName}`,
    action: 'Merge',
    intro: 'Choose the contact to keep.',
    result: `${sourceName} becomes part of ${getContactName(target)}.`,
  };
  return (
    <Dialog
      title={texts.title}
      onClose={handleClose}
      footer={
        <>
          <Button onClick={handleClose} disabled={merging}>Cancel</Button>
          <Button variant="primary" onClick={handleMerge} busy={merging} disabled={!target}>
            {texts.action}
          </Button>
        </>
      }
    >
      <p className={styles.explanation}>
        {target ? texts.result : texts.intro}
      </p>
      <SearchField
        autoFocus
        label="Search contacts"
        value={query}
        onChange={(text) => {
          setQuery(text);
          setTarget(null);
        }}
      />
      <div className={styles.results} role="radiogroup" aria-label="Contacts">
        {results?.map((contact) => (
          <label key={contact.id} className={styles.result}>
            <input
              type="radio"
              name="merge-target"
              checked={target?.id === contact.id}
              onChange={() => setTarget(contact)}
            />
            <Avatar
              name={contact.display_name}
              photoUrl={contact.photo_url}
              isMe={contact.is_me}
              size={34}
            />
            <span className={styles.resultText}>
              <span className={styles.resultName}>{getContactName(contact)}</span>
              <span className={styles.secondary}>{plural(contact.message_count, 'message')}</span>
            </span>
            <PlatformBadge platforms={contact.platforms} />
          </label>
        ))}
        {results?.length === 0 && <p className={styles.secondary} role="status">No other contacts match.</p>}
      </div>
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default MergeModal;
