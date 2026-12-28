"""Debug endpoints for data validation and quality checks."""

from typing import List, Dict, Any
from datetime import datetime, timezone
from fastapi import APIRouter
from pydantic import BaseModel

from viewer.db import get_connection

router = APIRouter()


# =============================================================================
# RESPONSE MODELS
# =============================================================================


class ValidationSample(BaseModel):
    """Sample of a problematic record."""

    id: str
    details: Dict[str, Any] = {}


class ValidationIssue(BaseModel):
    """A single validation check result."""

    check_id: str
    name: str
    description: str
    count: int
    samples: List[ValidationSample] = []


class ValidationSummary(BaseModel):
    """Summary counts by severity."""

    critical_count: int
    high_count: int
    medium_count: int
    total_issues: int


class ImportedExport(BaseModel):
    """Information about an imported export."""

    id: str
    path: str
    platform: str
    imported_at: datetime
    message_count: int


class ValidationResponse(BaseModel):
    """Full validation report response."""

    summary: ValidationSummary
    imported_exports: List[ImportedExport]
    critical: List[ValidationIssue]
    high: List[ValidationIssue]
    medium: List[ValidationIssue]
    ran_at: datetime


# =============================================================================
# PLATFORM DATE CONSTRAINTS
# =============================================================================

# Earliest valid dates for each platform
PLATFORM_LAUNCH_DATES = {
    "imessage": "2011-10-12",  # iOS 5 launch
    "instagram": "2012-04-01",  # Instagram DMs launched ~2012
    "snapchat": "2011-07-08",  # Snapchat launch
    "google_chat": "2013-05-15",  # Google Hangouts launch (later renamed to Chat)
}


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================


def _get_imported_exports(conn) -> List[ImportedExport]:
    """Get all imported exports from the exports table."""
    rows = conn.execute(
        """
        SELECT id, path, platform, imported_at, message_count
        FROM exports
        ORDER BY imported_at DESC
        """
    ).fetchall()

    exports = []
    for row in rows:
        imported_at = row["imported_at"]
        if isinstance(imported_at, str):
            imported_at = datetime.fromisoformat(imported_at.replace("Z", "+00:00"))

        exports.append(
            ImportedExport(
                id=row["id"],
                path=row["path"],
                platform=row["platform"],
                imported_at=imported_at,
                message_count=row["message_count"] or 0,
            )
        )

    return exports


# =============================================================================
# VALIDATION CHECKS
# =============================================================================


def _run_critical_checks(conn) -> List[ValidationIssue]:
    """Run critical validation checks - definitely broken data."""
    issues = []

    # 1. Empty text messages (TEXT type with no text AND no attachments)
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.timestamp, m.platform, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.message_type = 'text'
          AND (m.text IS NULL OR m.text = '')
          AND m.id NOT IN (SELECT message_id FROM attachments)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages m
        WHERE m.message_type = 'text'
          AND (m.text IS NULL OR m.text = '')
          AND m.id NOT IN (SELECT message_id FROM attachments)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="empty_text_messages",
                name="Empty text messages",
                description="TEXT-type messages with no text and no attachments",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "timestamp": r["timestamp"],
                            "platform": r["platform"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 2. Messages without timestamp
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, m.message_type, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.timestamp IS NULL OR m.timestamp = ''
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE timestamp IS NULL OR timestamp = ''
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="missing_timestamp",
                name="Messages without timestamp",
                description="Messages with NULL or empty timestamp",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "message_type": r["message_type"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 3. Orphaned messages (conversation_id not in conversations)
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.conversation_id NOT IN (SELECT id FROM conversations)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages m
        WHERE m.conversation_id NOT IN (SELECT id FROM conversations)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="orphaned_messages",
                name="Orphaned messages",
                description="Messages referencing non-existent conversations",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 4. Reactions without target (Instagram keeps them in the message itself)
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, m.reaction_type, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.message_type = 'reaction' AND m.reaction_target_id IS NULL
          AND m.platform != 'instagram'
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE message_type = 'reaction' AND reaction_target_id IS NULL
          AND platform != 'instagram'
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="reactions_without_target",
                name="Reactions without target",
                description="Reaction messages with no reaction_target_id",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "reaction_type": r["reaction_type"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 5. System messages without action
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, m.text, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.message_type = 'system' AND m.system_action IS NULL
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE message_type = 'system' AND system_action IS NULL
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="system_without_action",
                name="System messages without action",
                description="System messages with no system_action defined",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "text": r["text"][:100] if r["text"] else None,
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 6. Contacts without any identities
    rows = conn.execute(
        """
        SELECT c.id, c.display_name, c.is_me
        FROM contacts c
        WHERE c.id NOT IN (SELECT contact_id FROM contact_identities)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM contacts c
        WHERE c.id NOT IN (SELECT contact_id FROM contact_identities)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="contacts_without_identities",
                name="Contacts without identities",
                description="Contacts with no associated identity records",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "display_name": r["display_name"],
                            "is_me": bool(r["is_me"]),
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 7. Orphaned attachments
    rows = conn.execute(
        """
        SELECT a.id, a.message_id, a.original_filename
        FROM attachments a
        WHERE a.message_id NOT IN (SELECT id FROM messages)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM attachments a
        WHERE a.message_id NOT IN (SELECT id FROM messages)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="orphaned_attachments",
                name="Orphaned attachments",
                description="Attachments referencing non-existent messages",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "message_id": r["message_id"],
                            "filename": r["original_filename"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 8. Duplicate dedup_key values (with platform breakdown)
    rows = conn.execute(
        """
        SELECT dedup_key, COUNT(*) as cnt
        FROM messages
        WHERE dedup_key IS NOT NULL
        GROUP BY dedup_key
        HAVING COUNT(*) > 1
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT dedup_key
            FROM messages
            WHERE dedup_key IS NOT NULL
            GROUP BY dedup_key
            HAVING COUNT(*) > 1
        )
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown for duplicate dedup keys
        platform_breakdown = conn.execute(
            """
            SELECT platform, COUNT(DISTINCT dedup_key) as dup_keys
            FROM messages
            WHERE dedup_key IN (
                SELECT dedup_key FROM messages 
                WHERE dedup_key IS NOT NULL
                GROUP BY dedup_key HAVING COUNT(*) > 1
            )
            GROUP BY platform
            ORDER BY dup_keys DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['dup_keys']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="duplicate_dedup_keys",
                name="Duplicate dedup_key values",
                description=f"Multiple messages with the same dedup_key (deduplication failed). By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["dedup_key"], details={"duplicate_count": r["cnt"]}
                    )
                    for r in rows
                ],
            )
        )

    return issues


def _run_high_checks(conn) -> List[ValidationIssue]:
    """Run high-priority validation checks - likely broken data."""
    issues = []

    # 1. Future timestamps
    now_iso = datetime.now(timezone.utc).isoformat()
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, m.timestamp, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.timestamp > ?
        LIMIT 10
    """,
        (now_iso,),
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages WHERE timestamp > ?
    """,
        (now_iso,),
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="future_timestamps",
                name="Future timestamps",
                description="Messages with timestamps in the future",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "timestamp": r["timestamp"],
                            "platform": r["platform"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 2. Impossibly old timestamps (per platform)
    for platform, launch_date in PLATFORM_LAUNCH_DATES.items():
        rows = conn.execute(
            """
            SELECT m.id, m.conversation_id, m.timestamp, e.path as source_export
            FROM messages m
            LEFT JOIN exports e ON m.export_id = e.id
            WHERE m.platform = ? AND m.timestamp < ?
            LIMIT 10
        """,
            (platform, launch_date),
        ).fetchall()
        count = conn.execute(
            """
            SELECT COUNT(*) FROM messages
            WHERE platform = ? AND timestamp < ?
        """,
            (platform, launch_date),
        ).fetchone()[0]
        if count > 0:
            issues.append(
                ValidationIssue(
                    check_id=f"old_timestamps_{platform}",
                    name=f"Impossibly old {platform} timestamps",
                    description=f"Messages dated before {platform} existed ({launch_date})",
                    count=count,
                    samples=[
                        ValidationSample(
                            id=r["id"],
                            details={
                                "timestamp": r["timestamp"],
                                "conversation_id": r["conversation_id"],
                                "source_export": r["source_export"],
                            },
                        )
                        for r in rows
                    ],
                )
            )

    # 3. 1:1 conversations with no contact_id (with platform breakdown)
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, c.platform_id, e.path as source_export
        FROM conversations c
        LEFT JOIN exports e ON c.export_id = e.id
        WHERE c.is_group = 0 AND c.contact_id IS NULL
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations
        WHERE is_group = 0 AND contact_id IS NULL
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown
        platform_breakdown = conn.execute(
            """
            SELECT platform, COUNT(*) as cnt
            FROM conversations
            WHERE is_group = 0 AND contact_id IS NULL
            GROUP BY platform
            ORDER BY cnt DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['cnt']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="dm_without_contact",
                name="1:1 conversations without contact",
                description=f"Direct message conversations with no linked contact_id. By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "platform_id": r["platform_id"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 4. Group chats with fewer than 2 participants
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, e.path as source_export,
               (SELECT COUNT(*) FROM conversation_participants cp WHERE cp.conversation_id = c.id) as participant_count
        FROM conversations c
        LEFT JOIN exports e ON c.export_id = e.id
        WHERE c.is_group = 1
          AND (SELECT COUNT(*) FROM conversation_participants cp WHERE cp.conversation_id = c.id) < 2
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c
        WHERE c.is_group = 1
          AND (SELECT COUNT(*) FROM conversation_participants cp WHERE cp.conversation_id = c.id) < 2
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="group_few_participants",
                name="Group chats with fewer than 2 participants",
                description="Group conversations with insufficient participant records",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "participant_count": r["participant_count"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 5. Empty conversations (message_count = 0 or no actual messages) with platform breakdown
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, c.message_count, e.path as source_export,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) as actual_count
        FROM conversations c
        LEFT JOIN exports e ON c.export_id = e.id
        WHERE c.message_count = 0 
           OR (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) = 0
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c
        WHERE c.message_count = 0 
           OR (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) = 0
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown
        platform_breakdown = conn.execute(
            """
            SELECT platform, COUNT(*) as cnt
            FROM conversations c
            WHERE c.message_count = 0 
               OR (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) = 0
            GROUP BY platform
            ORDER BY cnt DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['cnt']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="empty_conversations",
                name="Empty conversations",
                description=f"Conversations with no messages. By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "message_count": r["message_count"],
                            "actual_count": r["actual_count"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 6. is_me contacts with no identities
    rows = conn.execute(
        """
        SELECT c.id, c.display_name
        FROM contacts c
        WHERE c.is_me = 1
          AND c.id NOT IN (SELECT contact_id FROM contact_identities)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM contacts c
        WHERE c.is_me = 1
          AND c.id NOT IN (SELECT contact_id FROM contact_identities)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="me_without_identities",
                name="Me contacts without identities",
                description="Contacts marked as 'me' with no identity records",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"], details={"display_name": r["display_name"]}
                    )
                    for r in rows
                ],
            )
        )

    # 7. Multiple is_me contacts (should typically be just one)
    me_count = conn.execute("SELECT COUNT(*) FROM contacts WHERE is_me = 1").fetchone()[
        0
    ]
    if me_count > 1:
        rows = conn.execute(
            """
            SELECT c.id, c.display_name, 
                   GROUP_CONCAT(ci.platform || ':' || ci.identity_value) as identities
            FROM contacts c
            LEFT JOIN contact_identities ci ON c.id = ci.contact_id
            WHERE c.is_me = 1
            GROUP BY c.id
            LIMIT 10
        """
        ).fetchall()
        issues.append(
            ValidationIssue(
                check_id="multiple_me_contacts",
                name="Multiple 'me' contacts",
                description="More than one contact marked as is_me=True",
                count=me_count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "display_name": r["display_name"],
                            "identities": r["identities"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 8. Messages from participants not in group info
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, c.name as conv_name, m.sender_identity_id, e.path as source_export
        FROM messages m
        JOIN conversations c ON m.conversation_id = c.id
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE c.is_group = 1
          AND m.sender_identity_id IS NOT NULL
          AND m.sender_identity_id NOT IN (
              SELECT identity_id FROM conversation_participants cp 
              WHERE cp.conversation_id = m.conversation_id
          )
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages m
        JOIN conversations c ON m.conversation_id = c.id
        WHERE c.is_group = 1
          AND m.sender_identity_id IS NOT NULL
          AND m.sender_identity_id NOT IN (
              SELECT identity_id FROM conversation_participants cp 
              WHERE cp.conversation_id = m.conversation_id
          )
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="group_message_unknown_participant",
                name="Group messages from unknown participants",
                description="Messages in group chats from senders not listed as participants",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "conv_name": r["conv_name"],
                            "sender_identity_id": r["sender_identity_id"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 9. Group participants without any messages (with platform breakdown)
    rows = conn.execute(
        """
        SELECT cp.id, cp.conversation_id, c.name as conv_name, cp.identity_id,
               ci.identity_value, ci.display_name, c.platform
        FROM conversation_participants cp
        JOIN conversations c ON cp.conversation_id = c.id
        JOIN contact_identities ci ON cp.identity_id = ci.id
        WHERE c.is_group = 1
          AND cp.identity_id NOT IN (
              SELECT sender_identity_id FROM messages m 
              WHERE m.conversation_id = cp.conversation_id
                AND m.sender_identity_id IS NOT NULL
          )
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversation_participants cp
        JOIN conversations c ON cp.conversation_id = c.id
        WHERE c.is_group = 1
          AND cp.identity_id NOT IN (
              SELECT sender_identity_id FROM messages m 
              WHERE m.conversation_id = cp.conversation_id
                AND m.sender_identity_id IS NOT NULL
          )
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown
        platform_breakdown = conn.execute(
            """
            SELECT c.platform, COUNT(*) as cnt
            FROM conversation_participants cp
            JOIN conversations c ON cp.conversation_id = c.id
            WHERE c.is_group = 1
              AND cp.identity_id NOT IN (
                  SELECT sender_identity_id FROM messages m 
                  WHERE m.conversation_id = cp.conversation_id
                    AND m.sender_identity_id IS NOT NULL
              )
            GROUP BY c.platform
            ORDER BY cnt DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['cnt']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="group_participant_no_messages",
                name="Group participants without messages",
                description=f"Participants listed in group chats who have sent no messages. By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "conv_name": r["conv_name"],
                            "platform": r["platform"],
                            "identity_value": r["identity_value"],
                            "display_name": r["display_name"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 10. 1:1 conversation sender not matching contact_id (with platform breakdown)
    rows = conn.execute(
        """
        SELECT DISTINCT m.id, m.conversation_id, c.contact_id, c.name as conv_name,
               m.sender_identity_id, ci.contact_id as sender_contact_id, c.platform, e.path as source_export
        FROM messages m
        JOIN conversations c ON m.conversation_id = c.id
        JOIN contact_identities ci ON m.sender_identity_id = ci.id
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE c.is_group = 0
          AND c.contact_id IS NOT NULL
          AND m.is_from_me = 0
          AND ci.contact_id != c.contact_id
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(DISTINCT m.id) FROM messages m
        JOIN conversations c ON m.conversation_id = c.id
        JOIN contact_identities ci ON m.sender_identity_id = ci.id
        WHERE c.is_group = 0
          AND c.contact_id IS NOT NULL
          AND m.is_from_me = 0
          AND ci.contact_id != c.contact_id
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown
        platform_breakdown = conn.execute(
            """
            SELECT c.platform, COUNT(DISTINCT m.id) as cnt
            FROM messages m
            JOIN conversations c ON m.conversation_id = c.id
            JOIN contact_identities ci ON m.sender_identity_id = ci.id
            WHERE c.is_group = 0
              AND c.contact_id IS NOT NULL
              AND m.is_from_me = 0
              AND ci.contact_id != c.contact_id
            GROUP BY c.platform
            ORDER BY cnt DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['cnt']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="dm_sender_mismatch",
                name="1:1 conversation sender mismatch",
                description=f"Messages in DMs where sender does not match the conversation contact. By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "conv_name": r["conv_name"],
                            "platform": r["platform"],
                            "expected_contact": r["contact_id"],
                            "actual_sender_contact": r["sender_contact_id"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 11. High UNKNOWN message type ratio (>20%)
    total_messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    unknown_count = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE message_type = 'unknown'"
    ).fetchone()[0]

    if total_messages > 0:
        unknown_ratio = unknown_count / total_messages
        if unknown_ratio > 0.20:
            rows = conn.execute(
                """
                SELECT m.id, m.conversation_id, m.platform, m.text, e.path as source_export
                FROM messages m
                LEFT JOIN exports e ON m.export_id = e.id
                WHERE m.message_type = 'unknown'
                LIMIT 10
            """
            ).fetchall()
            issues.append(
                ValidationIssue(
                    check_id="high_unknown_ratio",
                    name="High UNKNOWN message type ratio",
                    description=f"More than 20% of messages are UNKNOWN type ({unknown_ratio:.1%})",
                    count=unknown_count,
                    samples=[
                        ValidationSample(
                            id=r["id"],
                            details={
                                "platform": r["platform"],
                                "text": r["text"][:100] if r["text"] else None,
                                "source_export": r["source_export"],
                            },
                        )
                        for r in rows
                    ],
                )
            )

    # 12. Messages without sender identity (identity resolution failed)
    rows = conn.execute(
        """
        SELECT m.id, m.conversation_id, m.platform, m.is_from_me, e.path as source_export
        FROM messages m
        LEFT JOIN exports e ON m.export_id = e.id
        WHERE m.sender_identity_id IS NULL
          AND m.message_type NOT IN ('system', 'reaction')
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages m
        WHERE m.sender_identity_id IS NULL
          AND m.message_type NOT IN ('system', 'reaction')
    """
    ).fetchone()[0]
    if count > 0:
        # Get platform breakdown
        platform_breakdown = conn.execute(
            """
            SELECT platform, COUNT(*) as cnt
            FROM messages
            WHERE sender_identity_id IS NULL
              AND message_type NOT IN ('system', 'reaction')
            GROUP BY platform
            ORDER BY cnt DESC
        """
        ).fetchall()
        breakdown_str = ", ".join(f"{r['platform']}: {r['cnt']}" for r in platform_breakdown)
        issues.append(
            ValidationIssue(
                check_id="messages_without_sender",
                name="Messages without sender identity",
                description=f"Messages where sender_identity_id is NULL (identity resolution failed). By platform: {breakdown_str}",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "is_from_me": bool(r["is_from_me"]),
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    return issues


def _run_medium_checks(conn) -> List[ValidationIssue]:
    """Run medium-priority validation checks - suspicious but possibly valid."""
    issues = []

    # 1. All messages from me in a conversation (100% sent)
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, c.message_count, e.path as source_export,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 1) as from_me
        FROM conversations c
        LEFT JOIN exports e ON c.export_id = e.id
        WHERE c.message_count > 3
          AND (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 1) = c.message_count
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c
        WHERE c.message_count > 3
          AND (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 1) = c.message_count
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="all_from_me",
                name="Conversations with 100% sent messages",
                description="Conversations where all messages are from me (suspicious for multi-message convos)",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "message_count": r["message_count"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 2. All messages NOT from me in a conversation (100% received)
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, c.message_count, e.path as source_export,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 0) as not_from_me
        FROM conversations c
        LEFT JOIN exports e ON c.export_id = e.id
        WHERE c.message_count > 3
          AND (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 0) = c.message_count
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c
        WHERE c.message_count > 3
          AND (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.is_from_me = 0) = c.message_count
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="all_not_from_me",
                name="Conversations with 100% received messages",
                description="Conversations where no messages are from me (suspicious for multi-message convos)",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "message_count": r["message_count"],
                            "source_export": r["source_export"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 3. Mismatched conversation stats
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name, c.message_count,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) as actual_count
        FROM conversations c
        WHERE c.message_count != (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c
        WHERE c.message_count != (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="conversation_count_mismatch",
                name="Mismatched conversation message counts",
                description="Conversations where message_count doesn't match actual message count",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "platform": r["platform"],
                            "name": r["name"],
                            "stored_count": r["message_count"],
                            "actual_count": r["actual_count"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 4. Mismatched contact stats
    rows = conn.execute(
        """
        SELECT c.id, c.display_name, c.message_count,
               (SELECT COUNT(*) FROM messages m 
                JOIN contact_identities ci ON m.sender_identity_id = ci.id 
                WHERE ci.contact_id = c.id) as actual_count
        FROM contacts c
        WHERE c.message_count != (
            SELECT COUNT(*) FROM messages m 
            JOIN contact_identities ci ON m.sender_identity_id = ci.id 
            WHERE ci.contact_id = c.id
        )
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM contacts c
        WHERE c.message_count != (
            SELECT COUNT(*) FROM messages m 
            JOIN contact_identities ci ON m.sender_identity_id = ci.id 
            WHERE ci.contact_id = c.id
        )
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="contact_count_mismatch",
                name="Mismatched contact message counts",
                description="Contacts where message_count doesn't match actual sent message count",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "display_name": r["display_name"],
                            "stored_count": r["message_count"],
                            "actual_count": r["actual_count"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 5. Conversations with only 1 message
    rows = conn.execute(
        """
        SELECT c.id, c.platform, c.name
        FROM conversations c
        WHERE c.message_count = 1
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM conversations c WHERE c.message_count = 1
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="single_message_conversations",
                name="Conversations with only 1 message",
                description="Conversations containing just a single message",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={"platform": r["platform"], "name": r["name"]},
                    )
                    for r in rows
                ],
            )
        )

    # 6. Zero-byte attachments
    rows = conn.execute(
        """
        SELECT a.id, a.message_id, a.original_filename, a.mime_type
        FROM attachments a
        WHERE a.size_bytes = 0
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM attachments WHERE size_bytes = 0
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="zero_byte_attachments",
                name="Zero-byte attachments",
                description="Attachments with size_bytes = 0",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "message_id": r["message_id"],
                            "filename": r["original_filename"],
                            "mime_type": r["mime_type"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 7. Very long text messages (>50KB)
    rows = conn.execute(
        """
        SELECT id, conversation_id, platform, LENGTH(text) as text_length
        FROM messages
        WHERE LENGTH(text) > 51200
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM messages WHERE LENGTH(text) > 51200
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="very_long_messages",
                name="Very long text messages",
                description="Messages with text longer than 50KB (possible parsing error)",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["id"],
                        details={
                            "conversation_id": r["conversation_id"],
                            "platform": r["platform"],
                            "text_length": r["text_length"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    # 8. Missing attachments per export (>10% missing is flagged)
    rows = conn.execute(
        """
        SELECT 
            e.id as export_id,
            e.path as export_path,
            e.platform,
            COUNT(a.id) as total_attachments,
            SUM(CASE WHEN a.is_missing = 1 THEN 1 ELSE 0 END) as missing_count,
            ROUND(100.0 * SUM(CASE WHEN a.is_missing = 1 THEN 1 ELSE 0 END) / COUNT(a.id), 1) as missing_pct
        FROM attachments a
        JOIN messages m ON a.message_id = m.id
        JOIN exports e ON m.export_id = e.id
        GROUP BY e.id
        HAVING missing_count > 0
        ORDER BY missing_pct DESC
        LIMIT 10
    """
    ).fetchall()
    # Count exports with >10% missing attachments
    count = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT 
                e.id,
                COUNT(a.id) as total,
                SUM(CASE WHEN a.is_missing = 1 THEN 1 ELSE 0 END) as missing
            FROM attachments a
            JOIN messages m ON a.message_id = m.id
            JOIN exports e ON m.export_id = e.id
            GROUP BY e.id
            HAVING missing > 0 AND (100.0 * missing / total) > 10
        )
    """
    ).fetchone()[0]
    if count > 0:
        issues.append(
            ValidationIssue(
                check_id="missing_attachments",
                name="Exports with missing attachments",
                description="Exports where >10% of attachments have is_missing=True (file not found in export)",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["export_id"],
                        details={
                            "export_path": r["export_path"],
                            "platform": r["platform"],
                            "total_attachments": r["total_attachments"],
                            "missing_count": r["missing_count"],
                            "missing_pct": f"{r['missing_pct']}%",
                        },
                    )
                    for r in rows
                    if r["missing_pct"] > 10
                ],
            )
        )

    # 9. Potential duplicate contacts (same collapsed_name)
    rows = conn.execute(
        """
        SELECT collapsed_name, COUNT(*) as contact_count,
               GROUP_CONCAT(id, ', ') as contact_ids
        FROM contacts
        WHERE collapsed_name IS NOT NULL AND collapsed_name != ''
          AND is_me = 0
        GROUP BY collapsed_name
        HAVING COUNT(*) > 1
        ORDER BY contact_count DESC
        LIMIT 10
    """
    ).fetchall()
    count = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT collapsed_name
            FROM contacts
            WHERE collapsed_name IS NOT NULL AND collapsed_name != ''
              AND is_me = 0
            GROUP BY collapsed_name
            HAVING COUNT(*) > 1
        )
    """
    ).fetchone()[0]
    if count > 0:
        # Get total contacts affected
        contacts_affected = conn.execute(
            """
            SELECT SUM(cnt) FROM (
                SELECT COUNT(*) as cnt
                FROM contacts
                WHERE collapsed_name IS NOT NULL AND collapsed_name != ''
                  AND is_me = 0
                GROUP BY collapsed_name
                HAVING COUNT(*) > 1
            )
        """
        ).fetchone()[0] or 0
        issues.append(
            ValidationIssue(
                check_id="potential_duplicate_contacts",
                name="Potential duplicate contacts",
                description=f"Contacts with the same collapsed name that may need merging ({contacts_affected} contacts in {count} groups)",
                count=count,
                samples=[
                    ValidationSample(
                        id=r["collapsed_name"] or "unknown",
                        details={
                            "collapsed_name": r["collapsed_name"],
                            "contact_count": r["contact_count"],
                            "contact_ids": r["contact_ids"],
                        },
                    )
                    for r in rows
                ],
            )
        )

    return issues


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.get("/api/debug/validate", response_model=ValidationResponse)
def validate_data():
    """
    Run comprehensive data validation checks on the imported data.

    Returns a report with issues categorized by severity:
    - Critical: Definitely broken data that should never exist
    - High: Likely broken data that indicates import issues
    - Medium: Suspicious data that may be valid but worth reviewing

    Also includes a list of all imported exports for reference.
    """
    with get_connection() as conn:
        # Get list of imported exports
        imported_exports = _get_imported_exports(conn)

        # Run validation checks
        critical = _run_critical_checks(conn)
        high = _run_high_checks(conn)
        medium = _run_medium_checks(conn)

        # Calculate summary
        critical_count = sum(issue.count for issue in critical)
        high_count = sum(issue.count for issue in high)
        medium_count = sum(issue.count for issue in medium)

        return ValidationResponse(
            summary=ValidationSummary(
                critical_count=critical_count,
                high_count=high_count,
                medium_count=medium_count,
                total_issues=critical_count + high_count + medium_count,
            ),
            imported_exports=imported_exports,
            critical=critical,
            high=high,
            medium=medium,
            ran_at=datetime.now(timezone.utc),
        )
