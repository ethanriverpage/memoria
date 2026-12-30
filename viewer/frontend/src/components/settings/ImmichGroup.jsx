import { useState } from 'react';
import {
  connectImmich, disconnectImmich, getImmichSettings, updateImmichSettings,
} from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { getConcurrencyOptions, getConnectionState } from '../../utils/immich';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Checkbox, Select, TextField } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import styles from '../../styles/Settings.module.css';

const FROM_ENVIRONMENT = 'Set in the environment';

/**
 * Ask for the address and key of Immich.
 *
 * @param {string|null} fixedUrl - The address, if the environment has it
 */
function ConnectForm({ fixedUrl, onConnected }) {
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await connectImmich(fixedUrl ? null : url, key);
      onConnected();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <form className={styles.connectForm} onSubmit={handleSubmit}>
      <Group title="Immich" footer="Create an API key in Immich under Account Settings">
        {fixedUrl ? (
          <Row label="Address" detail={FROM_ENVIRONMENT} value={fixedUrl} />
        ) : (
          <Row
            as="label"
            label="Address"
            value={
              <TextField
                className={styles.input}
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="https://immich.example.com"
                inputMode="url"
                autoCapitalize="none"
                autoComplete="off"
                spellCheck={false}
              />
            }
          />
        )}
        <Row
          as="label"
          label="API key"
          value={
            <TextField
              type="password"
              className={styles.input}
              value={key}
              onChange={(e) => setKey(e.target.value)}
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
          disabled={!(fixedUrl || url.trim()) || !key.trim()}
        >
          Connect
        </Button>
      </div>
      {error && <Notice tone="error">Couldn&apos;t connect. {error}</Notice>}
    </form>
  );
}

/** How to upload, once there is a connection. */
function UploadRows({ settings, onChanged }) {
  // What was just chosen, until it is saved
  const [pending, setPending] = useState(null);
  const [error, setError] = useState(null);
  const { concurrency, tag_platforms: tagPlatforms } = { ...settings, ...pending };
  const isFixed = (name) => settings.from_environment.includes(name);

  const save = async (changes) => {
    setPending(changes);
    setError(null);
    try {
      onChanged(await updateImmichSettings(changes));
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(null);
    }
  };

  return (
    <>
      <Group>
        <Row
          as={isFixed('concurrency') ? 'div' : 'label'}
          label="Uploads at once"
          detail={isFixed('concurrency') && FROM_ENVIRONMENT}
          value={isFixed('concurrency') ? concurrency : (
            <Select
              options={getConcurrencyOptions(concurrency)}
              value={String(concurrency)}
              onChange={(value) => save({ concurrency: Number(value) })}
              disabled={pending !== null}
            />
          )}
        />
        <Row
          as="label"
          label="Tag uploads with their platform"
          detail={isFixed('tag_platforms') && FROM_ENVIRONMENT}
          value={
            <Checkbox
              checked={tagPlatforms}
              onChange={(e) => save({ tag_platforms: e.target.checked })}
              disabled={isFixed('tag_platforms') || pending !== null}
            />
          }
        />
      </Group>
      {error && <Notice tone="error">Couldn&apos;t save that. {error}</Notice>}
    </>
  );
}

/**
 * The connection to Immich, and how to upload to it.
 *
 * @param {number} dataVersion - Changes when everything was deleted, also these settings
 */
function ImmichGroup({ dataVersion }) {
  const { data, error, reload } = useLoad(getImmichSettings, dataVersion);
  // Newer than what was loaded: {loaded, settings}
  const [changed, setChanged] = useState(null);
  const [disconnecting, setDisconnecting] = useState(false);

  if (error) {
    return (
      <Notice tone="error" action={{ label: 'Try again', onClick: reload }}>
        Couldn&apos;t load the Immich settings. {error}
      </Notice>
    );
  }
  if (!data) return null;
  if (!data.enabled) {
    return <Group title="Immich"><Row label="Off" detail={data.message} /></Group>;
  }

  const settings = changed?.loaded === data ? changed.settings : data;
  const { url, from_environment: fromEnvironment } = settings;
  const state = getConnectionState(settings);
  if (state === 'form') {
    const fixedUrl = fromEnvironment.includes('url') ? url : null;
    return <ConnectForm fixedUrl={fixedUrl} onConnected={reload} />;
  }
  if (state === 'incomplete') {
    return (
      <Group title="Immich">
        <Row
          label="The address is missing"
          detail="The key is set in the environment. Set IMMICH_INSTANCE_URL there too."
        />
      </Group>
    );
  }
  return (
    <>
      <Group title="Immich">
        <Row
          label={url}
          detail={state === 'environment' ? FROM_ENVIRONMENT : 'Connected'}
          value={state === 'connected' ? (
            <Button variant="dangerPlain" onClick={() => setDisconnecting(true)}>
              Disconnect
            </Button>
          ) : null}
        />
      </Group>
      <UploadRows
        settings={settings}
        onChanged={(result) => setChanged({ loaded: data, settings: result })}
      />
      {disconnecting && (
        <ConfirmDialog
          title="Disconnect Immich?"
          confirmLabel="Disconnect"
          danger
          onConfirm={async () => {
            await disconnectImmich();
            reload();
          }}
          onClose={() => setDisconnecting(false)}
        >
          What was uploaded stays in Immich. To connect again, you need an API key.
        </ConfirmDialog>
      )}
    </>
  );
}

export default ImmichGroup;
