import { useState } from 'react';
import {
  connectWeaver, disconnectWeaver, getWeaverStatus, syncFromWeaver,
} from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { formatRelativeTime } from '../../utils/dateFormat';
import { describeWeaverUpdate } from '../../utils/weaver';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { TextField } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import styles from '../../styles/Settings.module.css';

/** Ask for the address and token of Weaver. */
function ConnectForm({ onConnected }) {
  const [url, setUrl] = useState('');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await connectWeaver(url, token);
      onConnected();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form className={styles.connectForm} onSubmit={handleSubmit}>
      <Group
        title="Weaver"
        footer="Names, numbers, emails and photos are read from Weaver. Nothing is written to it, so a token with only the read scope is enough. You can create one in Weaver under Access."
      >
        <Row
          as="label"
          label="Address"
          value={
            <TextField
              className={styles.input}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://weaver.example.com"
              inputMode="url"
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
            />
          }
        />
        <Row
          as="label"
          label="Token"
          value={
            <TextField
              type="password"
              className={styles.input}
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="wvr_pat_…"
              autoComplete="new-password"
            />
          }
        />
      </Group>
      <div className={styles.actions}>
        <Button
          type="submit"
          variant="primary"
          busy={busy}
          disabled={!url.trim() || !token.trim()}
        >
          Connect
        </Button>
      </div>
      {error && <Notice tone="error">Couldn&apos;t connect. {error}</Notice>}
    </form>
  );
}

/**
 * The connection to Weaver, where contacts can be read from.
 *
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Called when contacts or the connection changed
 */
function WeaverGroup({ dataVersion, onDataChange }) {
  const status = useLoad(getWeaverStatus, dataVersion);
  const [updating, setUpdating] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  // The result of the last update: {tone, text}
  const [notice, setNotice] = useState(null);

  const handleUpdate = async () => {
    setUpdating(true);
    setNotice(null);
    try {
      setNotice(describeWeaverUpdate(await syncFromWeaver()));
      onDataChange();
    } catch (err) {
      setNotice({ tone: 'error', text: `Couldn't update from Weaver. ${err.message}` });
    } finally {
      setUpdating(false);
    }
  };

  const handleDisconnect = async () => {
    await disconnectWeaver();
    setNotice(null);
    onDataChange();
  };

  if (status.error) {
    return (
      <Notice tone="error" action={{ label: 'Try again', onClick: status.reload }}>
        Couldn&apos;t load the Weaver connection. {status.error}
      </Notice>
    );
  }
  if (!status.data) return null;
  if (!status.data.connected) return <ConnectForm onConnected={onDataChange} />;

  const { url, last_synced_at: lastSyncedAt } = status.data;
  return (
    <>
      <Group title="Weaver" footer="Names and photos that you set here are kept.">
        <Row
          label={url}
          detail={lastSyncedAt ? `Updated ${formatRelativeTime(lastSyncedAt)}` : 'Not updated yet'}
          value={<Button onClick={handleUpdate} busy={updating}>Update now</Button>}
        />
        <Row
          label="Disconnect"
          detail="Your contacts stay"
          value={
            <Button
              variant="dangerPlain"
              onClick={() => setDisconnecting(true)}
              disabled={updating}
            >
              Disconnect
            </Button>
          }
        />
      </Group>
      {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}
      {disconnecting && (
        <ConfirmDialog
          title="Disconnect Weaver?"
          confirmLabel="Disconnect"
          danger
          onConfirm={handleDisconnect}
          onClose={() => setDisconnecting(false)}
        >
          Memoria forgets the address and token. To connect again, you need the token or a new one.
        </ConfirmDialog>
      )}
    </>
  );
}

export default WeaverGroup;
