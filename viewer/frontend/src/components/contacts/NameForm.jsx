import { useState } from 'react';
import { updateContact } from '../../services/api';
import { Button } from '../ui/Button';
import { TextField } from '../ui/Field';
import Notice from '../ui/Notice';
import styles from '../../styles/Contacts.module.css';

/**
 * Edit the name of a contact in place.
 *
 * @param {function} onSaved - Called with the new name
 */
function NameForm({ contact, onSaved, onCancel }) {
  const [name, setName] = useState(contact.display_name || '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const trimmed = name.trim();

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (trimmed === contact.display_name) {
      onCancel();
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await updateContact(contact.id, { display_name: trimmed });
      onSaved(trimmed);
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  };

  return (
    <form
      className={styles.nameForm}
      onSubmit={handleSubmit}
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return;
        // Don't also close a dialog around it
        e.preventDefault();
        onCancel();
      }}
    >
      <TextField
        autoFocus
        aria-label="Name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        onFocus={(e) => e.target.select()}
        autoComplete="off"
      />
      <Button type="submit" variant="primary" busy={saving} disabled={!trimmed}>Save</Button>
      <Button onClick={onCancel} disabled={saving}>Cancel</Button>
      {error && <Notice tone="error">Couldn&apos;t save the name. {error}</Notice>}
    </form>
  );
}

export default NameForm;
