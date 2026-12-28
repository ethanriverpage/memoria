import { formatIdentityType } from '../../utils/format';
import { groupIdentities } from '../../utils/contacts';
import { getPlatformName } from '../../utils/platformTheme';
import { PlatformIcon } from '../common/PlatformIcon';
import { Group, Row } from '../ui/Group';

/** Where an identity is from, such as "iMessage and Weaver". */
function describeSource(platform, identity) {
  const name = getPlatformName(platform);
  return identity.in_weaver && platform !== 'weaver' ? `${name} and ${getPlatformName('weaver')}` : name;
}

/** The type of an identity, and the name it uses if that is another one. */
function describeIdentity(identity, contactName, value) {
  const name = identity.display_name;
  const type = formatIdentityType(identity.identity_type);
  return name && name !== contactName && name !== value ? `${type}, as ${name}` : type;
}

/**
 * The phone numbers, email addresses and usernames of a contact.
 *
 * @param {function} renderActions - Optional controls for an identity
 */
function IdentityGroups({ contact, renderActions }) {
  const rows = groupIdentities(contact.identities).flatMap(
    ([platform, identities]) => identities.map((identity) => ({ platform, identity }))
  );
  return (
    <Group title="Identities">
      {rows.length === 0 && <Row label="None" />}
      {rows.map(({ platform, identity }, index) => {
        const value = identity.value || identity.identity_value;
        return (
          <Row
            key={identity.id || index}
            leading={<PlatformIcon platform={platform} showTooltip />}
            label={value}
            detail={`${describeSource(platform, identity)}, ${
              describeIdentity(identity, contact.display_name, value).replace(/^\w/, (c) => c.toLowerCase())
            }`}
            value={renderActions?.(identity)}
          />
        );
      })}
    </Group>
  );
}

export default IdentityGroups;
