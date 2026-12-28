import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { getSignInStatus, signIn, signOut, SIGNED_OUT } from '../services/api';
import { Button } from './ui/Button';
import { TextField } from './ui/Field';
import Notice from './ui/Notice';
import styles from '../styles/SignIn.module.css';

const SessionContext = createContext({ loginRequired: false, signOut: () => {} });

/** Whether there is a login, and how to leave. */
export const useSession = () => useContext(SessionContext);

function SignInForm({ onSignedIn }) {
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(password);
      onSignedIn();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <main className={styles.page}>
      <form className={styles.form} onSubmit={handleSubmit}>
        <h1 className={styles.title}>Memoria</h1>
        <TextField
          type="password"
          aria-label="Password"
          placeholder="Password"
          autoComplete="current-password"
          autoFocus
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <Button type="submit" variant="primary" busy={busy}>Sign in</Button>
        {error && <Notice tone="error">{error}</Notice>}
      </form>
    </main>
  );
}

/**
 * Shows its children once signed in, and asks for the password before.
 */
function SignIn({ children }) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    setError(null);
    getSignInStatus().then(setStatus, (err) => setError(err.message));
  }, []);

  useEffect(load, [load]);

  useEffect(() => {
    const handleSignedOut = () => setStatus({ login_required: true, signed_in: false });
    window.addEventListener(SIGNED_OUT, handleSignedOut);
    return () => window.removeEventListener(SIGNED_OUT, handleSignedOut);
  }, []);

  const handleSignOut = useCallback(async () => {
    await signOut();
    setStatus({ login_required: true, signed_in: false });
  }, []);

  if (error) {
    return (
      <main className={styles.page}>
        <Notice tone="error" action={{ label: 'Try again', onClick: load }}>{error}</Notice>
      </main>
    );
  }
  if (!status) return null;
  if (!status.signed_in) return <SignInForm onSignedIn={load} />;
  return (
    <SessionContext.Provider value={{ loginRequired: status.login_required, signOut: handleSignOut }}>
      {children}
    </SessionContext.Provider>
  );
}

export default SignIn;
