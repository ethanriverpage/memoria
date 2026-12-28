import Icon from './Icon';

const ICONS = { image: 'image', video: 'video', audio: 'audio' };

/** The icon for a type of attachment. */
function FileIcon({ type, size = 22 }) {
  return <Icon name={ICONS[type] || 'file'} size={size} />;
}

export default FileIcon;
