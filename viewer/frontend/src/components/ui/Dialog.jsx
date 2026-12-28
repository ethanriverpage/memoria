import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Button, IconButton } from './Button';
import Notice from './Notice';
import styles from '../../styles/Dialog.module.css';

/**
 * A modal window. Render it only while it is open.
 *
 * The browser's own dialog keeps the focus inside, returns it afterwards, and
 * handles Escape for the topmost dialog.
 *
 * @param {string} title - Shown at the top, or only read out if `full`
 * @param {function} onClose - Called on Escape, Close, a click outside, or Back
 * @param {React.ReactNode} footer - Buttons at the bottom
 * @param {boolean} full - Fill the window, for media. It has no title or Close button.
 * @param {boolean} keepOnNavigate - For dialogs that are part of the URL themselves
 */
function Dialog({
  title, onClose, footer, width, full = false, keepOnNavigate = false, onKeyDown, children,
}) {
  const ref = useRef(null);
  const pressedOutsideRef = useRef(false);
  const titleId = useId();

  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // The tab behind can change on Back, which would hide the dialog but leave it open
  useEffect(() => {
    if (keepOnNavigate) return;
    const handleNavigate = () => onCloseRef.current();
    window.addEventListener('popstate', handleNavigate);
    return () => window.removeEventListener('popstate', handleNavigate);
  }, [keepOnNavigate]);

  return (
    <dialog
      ref={ref}
      className={`${styles.dialog} ${full ? styles.full : ''}`}
      style={width && { '--dialog-width': `${width}px` }}
      aria-label={full ? title : undefined}
      aria-labelledby={full ? undefined : titleId}
      onCancel={(e) => {
        if (e.target !== ref.current) return;
        e.preventDefault();
        onClose();
      }}
      onClose={(e) => {
        // The browser can close it without asking, on a second Escape
        if (e.target === ref.current && !ref.current.open) onClose();
      }}
      onPointerDown={(e) => {
        pressedOutsideRef.current = e.target === ref.current;
      }}
      onClick={(e) => {
        if (e.target === ref.current && pressedOutsideRef.current) onClose();
      }}
      onKeyDown={onKeyDown}
    >
      <div className={styles.panel}>
        {!full && (
          <div className={styles.header}>
            <h2 id={titleId} className={styles.title}>{title}</h2>
            <IconButton icon="close" label="Close" onClick={onClose} />
          </div>
        )}
        {full ? children : <div className={styles.body}>{children}</div>}
        {footer && <div className={styles.footer}>{footer}</div>}
      </div>
    </dialog>
  );
}

/**
 * Ask before doing something. Stays open and shows the error if it fails.
 *
 * @param {string} confirmLabel - What the button does, such as "Delete everything"
 * @param {string} cancelLabel - What the other button does, if "Cancel" could be misread
 * @param {function} onConfirm - Can return a promise
 */
export function ConfirmDialog({
  title, confirmLabel, cancelLabel = 'Cancel', danger = false, onConfirm, onClose, children,
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const handleConfirm = async () => {
    setBusy(true);
    setError(null);
    try {
      await onConfirm();
      onClose();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  const handleClose = () => {
    if (!busy) onClose();
  };

  return (
    <Dialog
      title={title}
      onClose={handleClose}
      width={400}
      footer={
        <>
          <Button onClick={handleClose} disabled={busy}>{cancelLabel}</Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={handleConfirm} busy={busy}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className={styles.message}>{children}</div>
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}

export default Dialog;
