import { useEffect, useState } from 'react';
import { API_HOST } from '../../services/api';
import { getInitials } from '../../utils/format';
import Icon from './Icon';
import styles from '../../styles/Avatar.module.css';

/**
 * A photo, or else initials. Decorative: the name is always next to it.
 *
 * @param {number} size - In pixels
 */
function Avatar({ name, photoUrl, isGroup = false, isMe = false, size = 42 }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [photoUrl]);

  const initials = isMe ? 'Me' : !isGroup && getInitials(name);
  let content;
  if (photoUrl && !failed) {
    content = (
      <img src={`${API_HOST}${photoUrl}`} alt="" loading="lazy" onError={() => setFailed(true)} />
    );
  } else {
    content = initials || <Icon name={isGroup ? 'people' : 'person'} size={size * 0.52} />;
  }
  return (
    <span
      className={styles.avatar}
      style={{ width: size, height: size, fontSize: size * 0.36 }}
      aria-hidden="true"
    >
      {content}
    </span>
  );
}

export default Avatar;
