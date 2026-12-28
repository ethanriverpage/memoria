import { Fragment, useCallback, useState } from 'react';
import { getMergeHistory } from '../../services/api';
import { usePagedList } from '../../hooks/usePagedList';
import { formatFullTimestamp, formatRelativeTime } from '../../utils/dateFormat';
import { getPlatformName } from '../../utils/platformTheme';
import { Select } from '../ui/Field';
import { Group, Row } from '../ui/Group';
import Icon from '../ui/Icon';
import { EmptyState, ErrorState, ListSkeleton, LoadMore } from '../ui/StateView';
import styles from '../../styles/Settings.module.css';

const FILTER_OPTIONS = [
  { value: '', label: 'All merges' },
  { value: 'import', label: 'During import' },
  { value: 'user', label: 'By you' },
];

const MERGE_TYPES = {
  'auto:phone': 'Same phone number',
  'auto:email': 'Same email address',
  'auto:name': 'Same name',
  'auto:weaver': 'Same person in Weaver',
  manual: 'Merged by hand',
  suggestion: 'Accepted suggestion',
};

/** What the contact that is gone was like. */
function MergeDetails({ id, merge }) {
  const snapshot = merge.source_snapshot;
  return (
    <dl id={id} className={styles.snapshot}>
      <dt>Merged</dt>
      <dd>{formatFullTimestamp(merge.merged_at)}</dd>
      {merge.reason && <><dt>Reason</dt><dd>{merge.reason}</dd></>}
      {snapshot && (
        <>
          <dt>Messages before</dt>
          <dd>{(snapshot.message_count || 0).toLocaleString()}</dd>
          {snapshot.identities?.map((identity, index) => (
            <Fragment key={index}>
              <dt>{getPlatformName(identity.platform)}</dt>
              <dd>{identity.identity_value}</dd>
            </Fragment>
          ))}
        </>
      )}
    </dl>
  );
}

/** Contacts that were merged, by an import or by hand. */
function MergesSection({ dataVersion }) {
  const [filter, setFilter] = useState('');
  const [expanded, setExpanded] = useState(null);
  const fetchPage = useCallback(
    ({ limit, offset }) => getMergeHistory({ limit, offset, triggeredBy: filter }), [filter]);
  const list = usePagedList(fetchPage, dataVersion);

  const renderList = () => {
    if (list.loading) return <ListSkeleton rows={4} />;
    if (list.error) {
      return <ErrorState title="Couldn't load merges" error={list.error} onRetry={list.refresh} />;
    }
    if (list.items.length === 0) {
      return (
        <EmptyState icon="merge" title={filter ? 'No merges of this kind' : 'No merges yet'}>
          When contacts are merged, you can see here what they were before.
        </EmptyState>
      );
    }
    return (
      <Group>
        {list.items.map((merge) => {
          const open = expanded === merge.id;
          const detailsId = `merge-${merge.id}`;
          return (
            <Fragment key={merge.id}>
              <Row
                leading={<Icon name="merge" />}
                label={`${merge.source_contact_name || 'Unknown'} into ${merge.target_contact_name || 'Unknown'}`}
                detail={`${MERGE_TYPES[merge.merge_type] || merge.merge_type}, ${formatRelativeTime(merge.merged_at)}`}
                value={<Icon name={open ? 'chevronUp' : 'chevronDown'} size={14} />}
                aria-expanded={open}
                aria-controls={detailsId}
                onClick={() => setExpanded(open ? null : merge.id)}
              />
              {open && <MergeDetails id={detailsId} merge={merge} />}
            </Fragment>
          );
        })}
      </Group>
    );
  };

  return (
    <>
      <div className={styles.actions} style={{ margin: '0 0 16px' }}>
        <Select
          aria-label="Show"
          options={FILTER_OPTIONS}
          value={filter}
          onChange={setFilter}
        />
        <span className={styles.secondary}>{list.total > 0 && list.total.toLocaleString()}</span>
      </div>
      {renderList()}
      <LoadMore list={list} />
    </>
  );
}

export default MergesSection;
