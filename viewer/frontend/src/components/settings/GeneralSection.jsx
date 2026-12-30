import { useState } from 'react';
import { MESSAGE_COUNT_FILTERS, useSettings } from '../../contexts/SettingsContext';
import { useTheme } from '../../contexts/ThemeContext';
import { clearData } from '../../services/api';
import { useSession } from '../SignIn';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { SegmentedControl } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import ImmichGroup from './ImmichGroup';
import WeaverGroup from './WeaverGroup';

const THEME_OPTIONS = [
  { value: 'system', label: 'System' },
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
];

const COUNT_OPTIONS = [
  { value: MESSAGE_COUNT_FILTERS.BOTH, label: 'All' },
  { value: MESSAGE_COUNT_FILTERS.DM, label: 'Direct' },
  { value: MESSAGE_COUNT_FILTERS.GROUP, label: 'Group' },
];

/**
 * How the app looks and counts, where contacts come from, where photos go, and a way to
 * start over.
 *
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Called when contacts were changed or everything was deleted here
 */
function GeneralSection({ dataVersion, onDataChange }) {
  const { theme, setTheme } = useTheme();
  const { messageCountFilter, setMessageCountFilter } = useSettings();
  const { loginRequired, signOut } = useSession();
  const [error, setError] = useState(null);
  const [deleting, setDeleting] = useState(false);

  // The change applies at once, but is lost later if it could not be saved
  const save = (setValue) => async (value) => {
    setError(null);
    try {
      await setValue(value);
    } catch (err) {
      setError(err.message);
    }
  };

  return (
    <>
      <Group>
        <Row
          label="Appearance"
          value={
            <SegmentedControl
              label="Appearance"
              options={THEME_OPTIONS}
              value={theme}
              onChange={save(setTheme)}
            />
          }
        />
      </Group>
      <Group>
        <Row
          label="Count messages"
          detail="In contacts"
          value={
            <SegmentedControl
              label="Count messages"
              options={COUNT_OPTIONS}
              value={messageCountFilter}
              onChange={save(setMessageCountFilter)}
            />
          }
        />
      </Group>
      {error && <Notice tone="error">That didn&apos;t work. {error}</Notice>}
      <WeaverGroup dataVersion={dataVersion} onDataChange={onDataChange} />
      <ImmichGroup dataVersion={dataVersion} />
      {loginRequired && (
        <Group>
          <Row
            label="This browser is signed in"
            value={(
              <Button onClick={() => signOut().catch((err) => setError(err.message))}>
                Sign out
              </Button>
            )}
          />
        </Group>
      )}
      <Group>
        <Row
          label="Delete all data"
          detail="Messages, media, contacts, merges and settings"
          value={(
            <Button variant="dangerPlain" onClick={() => setDeleting(true)}>Delete</Button>
          )}
        />
      </Group>
      {deleting && (
        <ConfirmDialog
          title="Delete all data?"
          confirmLabel="Delete everything"
          danger
          onConfirm={async () => {
            await clearData();
            onDataChange();
          }}
          onClose={() => setDeleting(false)}
        >
          Messages, attachments, contacts, merges and settings are deleted. You can&apos;t undo
          this. Your exports, processed files and the list of runs are kept.
        </ConfirmDialog>
      )}
    </>
  );
}

export default GeneralSection;
