import { useEffect, useId, useState } from 'react';
import { searchContacts } from '../../services/api';
import { plural } from '../../utils/format';
import Avatar from '../ui/Avatar';
import { IconButton } from '../ui/Button';
import { SearchField } from '../ui/Field';
import styles from '../../styles/ContactAutocomplete.module.css';

const SEARCH_DELAY = 200;
const MIN_LENGTH = 2;

/**
 * A search field that suggests contacts while typing.
 *
 * @param {string} value - The text as typed
 * @param {function} onChange - Called with the new text
 * @param {Object} selectedContact - Chosen contact {id, name, photo_url}, shown in place
 *   of the field
 * @param {function} onSelectContact - Called with a contact, or null to clear it
 * @param {string} label
 * @param {boolean} hasMedia - Only suggest contacts with media
 */
function ContactAutocomplete({
  value, onChange, selectedContact, onSelectContact, label, className = '', hasMedia = false,
}) {
  const [suggestions, setSuggestions] = useState([]);
  const [open, setOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(-1);
  const listId = useId();

  // Suggest contacts once typing pauses, and ignore answers to earlier texts
  useEffect(() => {
    if (selectedContact || value.length < MIN_LENGTH) {
      setSuggestions([]);
      return;
    }
    let current = true;
    const timer = setTimeout(async () => {
      let contacts = [];
      try {
        contacts = (await searchContacts(value, 8, hasMedia)).contacts || [];
      } catch (err) {
        // The text itself is still searched for
        console.error('Failed to search contacts:', err);
      }
      if (!current) return;
      setSuggestions(contacts);
      setHighlighted(-1);
    }, SEARCH_DELAY);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [value, selectedContact, hasMedia]);

  const select = (contact) => {
    onSelectContact(contact);
    setOpen(false);
  };

  const showList = open && suggestions.length > 0;
  const handleKeyDown = (e) => {
    if (!showList) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setHighlighted((highlighted + 1) % suggestions.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setHighlighted(highlighted <= 0 ? suggestions.length - 1 : highlighted - 1);
    } else if (e.key === 'Enter' && highlighted >= 0) {
      e.preventDefault();
      select(suggestions[highlighted]);
    } else if (e.key === 'Escape') {
      // Keep the text, which Escape would clear
      e.preventDefault();
      setOpen(false);
    }
  };

  if (selectedContact) {
    return (
      <div className={`${styles.chip} ${className}`}>
        <Avatar name={selectedContact.name} photoUrl={selectedContact.photo_url} size={24} />
        <span className={styles.name}>{selectedContact.name}</span>
        <IconButton
          icon="close"
          size={14}
          label="Show all contacts"
          onClick={() => onSelectContact(null)}
        />
      </div>
    );
  }

  return (
    <div className={`${styles.autocomplete} ${className}`} onBlur={() => setOpen(false)}>
      <SearchField
        value={value}
        onChange={(text) => {
          onChange(text);
          setOpen(true);
        }}
        label={label}
        onFocus={() => setOpen(true)}
        onKeyDown={handleKeyDown}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={showList}
        aria-controls={listId}
        aria-activedescendant={showList && highlighted >= 0 ? `${listId}-${highlighted}` : undefined}
      />
      {showList && (
        <ul id={listId} className={styles.list} role="listbox" aria-label="Contacts">
          {suggestions.map((contact, index) => (
            <li
              key={contact.id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === highlighted}
              className={styles.option}
              // Keep the focus, as losing it closes the list before the click
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => select(contact)}
              onMouseEnter={() => setHighlighted(index)}
            >
              <Avatar name={contact.name} photoUrl={contact.photo_url} size={30} />
              <span className={styles.name}>{contact.name}</span>
              <span className={styles.count}>{plural(contact.message_count, 'message')}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default ContactAutocomplete;
