import Icon from './Icon';
import styles from '../../styles/Group.module.css';

/** Related rows with an optional title above and explanation below. */
export function Group({ title, accessory, footer, children }) {
  return (
    <section className={styles.group}>
      {(title || accessory) && (
        <div className={styles.header}>
          <h3 className={styles.title}>{title}</h3>
          {accessory}
        </div>
      )}
      <div className={styles.rows}>{children}</div>
      {footer && <p className={styles.footer}>{footer}</p>}
    </section>
  );
}

/**
 * A row of a group. It is a button if it has onClick.
 *
 * @param {React.ReactNode} leading - Such as an icon or a checkbox
 * @param {React.ReactNode} label
 * @param {React.ReactNode} detail - A second line
 * @param {React.ReactNode} value - On the right
 * @param {'div'|'label'} as - A label makes the whole row toggle its checkbox
 */
export function Row({ leading, label, detail, value, as = 'div', onClick, ...props }) {
  const Element = onClick ? 'button' : as;
  return (
    <Element
      className={styles.row}
      {...(onClick && { type: 'button', onClick })}
      {...props}
    >
      {leading}
      <span className={styles.main}>
        <span className={styles.label}>{label}</span>
        {detail && <div className={styles.detail}>{detail}</div>}
      </span>
      {value !== undefined && value !== null && <span className={styles.value}>{value}</span>}
      {onClick && !props.disabled && props['aria-expanded'] === undefined && (
        <Icon name="chevronRight" size={14} className={styles.chevron} />
      )}
    </Element>
  );
}
