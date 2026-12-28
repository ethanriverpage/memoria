/**
 * Platform icon components for displaying platform indicators.
 */

import { getPlatformConfig } from '../../utils/platformTheme';
import styles from '../../styles/PlatformIcon.module.css';

/**
 * Single platform icon with optional tooltip. Decorative if the name is next to it.
 */
export function PlatformIcon({ platform, size = 'md', showTooltip = false, decorative = false, className = '' }) {
  const config = getPlatformConfig(platform);

  const sizeClasses = {
    xs: styles.platformIconXs,
    sm: styles.platformIconSm,
    md: styles.platformIconMd,
    lg: styles.platformIconLg,
    xl: styles.platformIconXl,
  };

  return (
    <span
      className={`${styles.platformIcon} ${sizeClasses[size] || sizeClasses.md} ${className}`}
      title={showTooltip ? config.name : undefined}
      {...(decorative ? { 'aria-hidden': true } : { role: 'img', 'aria-label': config.name })}
    >
      {config.icon}
    </span>
  );
}

/**
 * Platform badge showing multiple platform icons (for sidebar).
 * Shows up to 3 platform icons.
 */
export function PlatformBadge({ platforms = [], className = '' }) {
  if (!platforms || platforms.length === 0) {
    return null;
  }

  // Show up to 3 platform icons
  const displayPlatforms = platforms.slice(0, 3);

  return (
    <span className={`${styles.platformBadge} ${className}`}>
      {displayPlatforms.map((platform, index) => (
        <PlatformIcon
          key={`${platform}-${index}`}
          platform={platform}
          size="sm"
          showTooltip
        />
      ))}
      {platforms.length > 3 && (
        <span className={styles.platformBadgeMore}>+{platforms.length - 3}</span>
      )}
    </span>
  );
}

/**
 * Platform tab for switching between platforms in conversation view.
 */
export function PlatformTab({
  platform,
  identityValue,
  messageCount,
  isSelected = false,
  onClick,
  className = '',
}) {
  const config = getPlatformConfig(platform);

  return (
    <button
      type="button"
      onClick={onClick}
      className={`${styles.platformTab} ${isSelected ? styles.platformTabSelected : ''} ${className}`}
      aria-pressed={isSelected}
    >
      <PlatformIcon platform={platform} size="sm" />
      <span className={styles.platformTabIdentity}>{identityValue || config.name}</span>
      {messageCount !== undefined && (
        <span className={styles.platformTabCount}>{messageCount.toLocaleString()}</span>
      )}
    </button>
  );
}

export default PlatformIcon;
