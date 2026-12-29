import { getStats } from '../../services/api';
import { useLoad } from '../../hooks/useLoad';
import { formatDateShort } from '../../utils/dateFormat';
import { plural } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import { PlatformIcon } from '../common/PlatformIcon';
import { Group, Row } from '../ui/Group';
import { ErrorState, ListSkeleton } from '../ui/StateView';

/** What the archive has. */
function StatisticsSection({ dataVersion }) {
  const { data: stats, error, reload } = useLoad(getStats, dataVersion);
  if (error) return <ErrorState title="Couldn't load statistics" error={error} onRetry={reload} />;
  if (!stats) return <ListSkeleton rows={4} />;

  const { first_message: first, last_message: last } = stats.timeline || {};
  const platforms = Object.entries(stats.by_platform || {})
    .sort(([, a], [, b]) => b.messages - a.messages);
  const media = Object.entries(stats.media_by_platform || {}).sort(([, a], [, b]) => b - a);
  return (
    <>
      <Group title="Archive">
        <Row label="Messages" value={(stats.total_messages || 0).toLocaleString()} />
        <Row label="Conversations" value={(stats.total_conversations || 0).toLocaleString()} />
        <Row label="Contacts" value={(stats.total_contacts || 0).toLocaleString()} />
        <Row label="Attachments" value={(stats.total_attachments || 0).toLocaleString()} />
        {first && last && (
          <Row label="Dates" value={`${formatDateShort(first)} to ${formatDateShort(last)}`} />
        )}
      </Group>
      {platforms.length + media.length > 0 && (
        <Group title="Platforms">
          {platforms.map(([platform, counts]) => (
            <Row
              key={platform}
              leading={<PlatformIcon platform={platform} decorative />}
              label={getPlatformName(platform)}
              detail={plural(counts.conversations, 'conversation')}
              value={plural(counts.messages, 'message')}
            />
          ))}
          {media.map(([platform, count]) => (
            <Row
              key={platform}
              leading={<PlatformIcon platform={platform} decorative />}
              label={getPlatformName(platform)}
              value={plural(count, 'item')}
            />
          ))}
        </Group>
      )}
    </>
  );
}

export default StatisticsSection;
