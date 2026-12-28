"""Contact endpoints using the ContactService."""

from io import BytesIO
from typing import Iterable, Optional, List
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query, Depends, UploadFile, File
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel

from viewer.db import get_connection
from viewer.db.enums import Platform
from viewer.contacts.service import get_contact_service, ContactService
from viewer.api.utils.http import content_disposition, like_contains, split_list
from viewer.contacts.vcard_exporter import VCardExporter

router = APIRouter()

# Stands for Weaver among the platforms of a contact. It has no messages.
WEAVER = "weaver"

MAX_PHOTO_BYTES = 10 * 1024 * 1024


# =============================================================================
# RESPONSE MODELS
# =============================================================================

class IdentityInfo(BaseModel):
    """Identity information."""
    id: str
    platform: str
    identity_type: str
    value: str
    display_name: Optional[str] = None
    in_weaver: bool = False


class ContactListItem(BaseModel):
    """Contact item for list view."""
    id: str
    display_name: Optional[str] = None
    photo_url: Optional[str] = None
    is_me: bool = False
    message_count: int = 0
    dm_message_count: int = 0
    group_message_count: int = 0
    last_message_at: Optional[datetime] = None
    first_message_at: Optional[datetime] = None
    platforms: List[str] = []
    identities: List[IdentityInfo] = []


class ConversationSummary(BaseModel):
    """Conversation summary for contact detail."""
    id: str
    platform: str
    message_count: int
    participant_count: int = 1
    is_group: bool = False


class ContactDetail(ContactListItem):
    """Full contact details with conversations."""
    conversations: List[ConversationSummary] = []
    messages_sent: int = 0      # Messages sent BY this contact
    messages_received: int = 0  # Messages sent TO this contact (from me)
    media_count: int = 0        # Total media attachments in conversations with this contact


class ContactListResponse(BaseModel):
    """Response for contact list."""
    items: List[ContactListItem]
    total: int
    offset: int


class MergeRequest(BaseModel):
    """Request to merge contacts."""
    source_id: str
    target_id: str


class UnmergeRequest(BaseModel):
    """Request to unmerge identity."""
    identity_id: str


class UpdateContactRequest(BaseModel):
    """Request to update contact."""
    display_name: Optional[str] = None


class UpdateIdentityRequest(BaseModel):
    """Request to update identity."""
    display_name: str


class SuggestedMatchItem(BaseModel):
    """Suggested contact match."""
    id: str
    contact_a: ContactListItem
    contact_b: ContactListItem
    confidence: float
    reason: Optional[str] = None


class SuggestedMatchListResponse(BaseModel):
    """Response for suggested matches."""
    items: List[SuggestedMatchItem]


class ContactSuggestedMatchItem(BaseModel):
    """Suggested match for a specific contact."""
    id: str
    other_contact: ContactListItem
    confidence: float
    reason: Optional[str] = None


class ContactSuggestedMatchListResponse(BaseModel):
    """Response for contact-specific suggested matches."""
    items: List[ContactSuggestedMatchItem]


class MergeHistoryItem(BaseModel):
    """Merge history entry."""
    id: str
    source_contact_name: Optional[str] = None
    target_contact_name: Optional[str] = None
    target_contact_id: str
    merged_at: datetime
    merge_type: str
    reason: Optional[str] = None
    triggered_by: str
    source_snapshot: Optional[dict] = None


class MergeHistoryListResponse(BaseModel):
    """Response for merge history."""
    items: List[MergeHistoryItem]
    total: int
    offset: int


# =============================================================================
# DEPENDENCY
# =============================================================================

def get_service() -> ContactService:
    """Get contact service dependency."""
    return get_contact_service()


# =============================================================================
# ENDPOINTS
# =============================================================================

@router.post("/api/contacts/recalculate-stats")
def recalculate_all_stats():
    """
    Recalculate message stats for all contacts.
    
    This will update message_count, first_message_at, and last_message_at
    for all contacts based on their conversation participation.
    """
    from viewer.contacts.stats import ContactStats
    
    stats = ContactStats()
    count = stats.recalculate_all()
    
    return {
        "status": "completed",
        "contacts_updated": count,
    }


# =============================================================================
# EXPORT ENDPOINTS
# =============================================================================

@router.get("/api/contacts/export")
def get_export_stats():
    """
    Get statistics about what would be exported.
    
    Returns counts of contacts, phone numbers, emails, usernames, and photos
    that would be included in an export.
    """
    exporter = VCardExporter()
    stats = exporter.get_export_stats()
    
    return {
        "total_contacts": stats["total_contacts"],
        "phones": stats["phones"],
        "emails": stats["emails"],
        "social_profiles": stats["usernames"],
        "photos": stats["photos"],
    }


@router.get("/api/contacts/export.vcf")
def export_contacts_vcf():
    """
    Export all contacts as a vCard (.vcf) file.
    
    Exports all contacts with their merged identities, including:
    - Display name (FN)
    - Phone numbers (TEL)
    - Email addresses (EMAIL)
    - Social media profiles (X-SOCIALPROFILE) - Instagram, Snapchat, etc.
    - Photos (PHOTO) - base64 encoded
    
    Social media usernames are stored using the X-SOCIALPROFILE property,
    which is compatible with Apple Contacts and other major contact apps.
    """
    exporter = VCardExporter()
    content = exporter.export_all()
    
    # Generate filename with timestamp
    timestamp = datetime.now().strftime("%Y%m%d")
    filename = f"contacts_export_{timestamp}.vcf"
    
    return Response(
        content=content,
        media_type="text/vcard",
        headers={
            "Content-Disposition": content_disposition(filename),
        }
    )


@router.get("/api/contacts/{contact_id}/export.vcf")
def export_single_contact_vcf(
    contact_id: str,
    service: ContactService = Depends(get_service),
):
    """
    Export a single contact as a vCard (.vcf) file.
    """
    # Verify contact exists
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    exporter = VCardExporter()
    content = exporter.export_contact(contact_id)
    
    if not content:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_EXPORTABLE",
                    "message": "Contact has no exportable identities",
                    "details": {}
                }
            }
        )
    
    # Generate filename from contact name
    safe_name = (contact.display_name or "").replace(" ", "_")
    safe_name = "".join(c for c in safe_name if c.isalnum() or c == "_")
    filename = f"{safe_name or 'contact'}.vcf"
    
    return Response(
        content=content,
        media_type="text/vcard",
        headers={
            "Content-Disposition": content_disposition(filename),
        }
    )


@router.get("/api/contacts", response_model=ContactListResponse)
def list_contacts(
    search: Optional[str] = Query(None, description="Search term for name/identity"),
    platform: Optional[str] = Query(None, description="Filter by platforms, or weaver (comma-separated)"),
    has_messages: bool = Query(False, description="Only contacts with messages"),
    unresolved: bool = Query(False, description="Only contacts without display name"),
    has_suggested_match: bool = Query(False, description="Only contacts with suggested matches"),
    sort: str = Query("alphabetical", description="Sort order: alphabetical, identity_count, message_count"),
    message_count_type: Optional[str] = Query(None, description="Message count type for sorting: dm, group (default: all)"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
    service: ContactService = Depends(get_service),
):
    """List contacts with filtering, sorting, and pagination."""
    
    # Validate sort parameter
    valid_sorts = ["alphabetical", "identity_count", "message_count"]
    if sort not in valid_sorts:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": f"Invalid sort: {sort}. Must be one of: {', '.join(valid_sorts)}",
                    "details": {}
                }
            }
        )
    
    # Validate message_count_type parameter
    valid_count_types = [None, "dm", "group"]
    if message_count_type not in valid_count_types:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": f"Invalid message_count_type: {message_count_type}. Must be one of: dm, group",
                    "details": {}
                }
            }
        )
    
    try:
        sources = split_list(platform)
        platforms = [Platform(value) for value in sources if value != WEAVER]
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_REQUEST",
                    "message": f"Invalid platform: {platform}",
                    "details": {}
                }
            }
        )
    
    contacts, total = service.list_contacts(
        search=search,
        platforms=platforms,
        in_weaver=WEAVER in sources,
        has_messages=has_messages,
        unresolved=unresolved,
        has_suggested_match=has_suggested_match,
        sort=sort,
        message_count_type=message_count_type,
        offset=offset,
        limit=limit,
    )
    
    # Calculate DM/group counts if filtering by message type
    dm_counts = {}
    group_counts = {}
    if message_count_type in ("dm", "group") and contacts:
        contact_ids = [c.id for c in contacts]
        dm_counts, group_counts = _batch_calculate_message_counts(contact_ids)
    
    items = [_contact_to_list_item(c, dm_counts.get(c.id, 0), group_counts.get(c.id, 0)) for c in contacts]
    
    return ContactListResponse(
        items=items,
        total=total,
        offset=offset,
    )


@router.get("/api/contacts/search")
def search_contacts(
    q: str = Query(..., min_length=1, description="Search query"),
    limit: int = Query(10, ge=1, le=50, description="Maximum results"),
    has_media: bool = Query(False, description="Only contacts with media attachments"),
    service: ContactService = Depends(get_service),
):
    """
    Search contacts by name (for autocomplete).
    
    Returns contacts whose names contain the search query (case-insensitive).
    Includes contact ID and photo URL for selection and display.
    """
    if has_media:
        # Special query to find contacts that have media in their conversations
        with get_connection() as conn:
            rows = conn.execute(
                """SELECT DISTINCT 
                       ct.id,
                       ct.display_name,
                       ct.photo_data IS NOT NULL as has_photo,
                       ct.message_count
                   FROM contacts ct
                   JOIN conversations c ON c.contact_id = ct.id
                   JOIN messages m ON m.conversation_id = c.id
                   JOIN attachments a ON a.message_id = m.id
                   WHERE a.is_missing = FALSE
                     AND (a.mime_type LIKE 'image/%' OR a.mime_type LIKE 'video/%')
                     AND ct.display_name LIKE ? ESCAPE '\\'
                   ORDER BY ct.display_name COLLATE NOCASE
                   LIMIT ?""",
                (like_contains(q), limit)
            ).fetchall()
            
            return {
                "contacts": [
                    {
                        "id": row["id"],
                        "name": row["display_name"],
                        "message_count": row["message_count"] or 0,
                        "photo_url": f"/api/media/contacts/{row['id']}/photo" if row["has_photo"] else None,
                    }
                    for row in rows if row["display_name"]
                ],
                "total": len(rows)
            }
    
    # Default: search all contacts with messages
    contacts, _ = service.list_contacts(
        search=q,
        has_messages=True,
        offset=0,
        limit=limit,
    )
    
    return {
        "contacts": [
            {
                "id": c.id,
                "name": c.display_name,
                "message_count": c.message_count,
                "photo_url": f"/api/media/contacts/{c.id}/photo" if c.has_photo else None,
            }
            for c in contacts if c.display_name
        ],
        "total": len(contacts)
    }


# =============================================================================
# SUGGESTED MATCHES ENDPOINTS
# Note: These must be defined BEFORE /api/contacts/{contact_id} routes
# to avoid FastAPI matching "suggested-matches" as a contact_id
# =============================================================================

@router.get("/api/contacts/suggested-matches", response_model=SuggestedMatchListResponse)
def list_suggested_matches(
    service: ContactService = Depends(get_service),
):
    """Get pending suggested contact matches."""
    
    suggestions = service.get_suggested_matches(limit=50)
    
    items = []
    for s in suggestions:
        items.append(SuggestedMatchItem(
            id=s['id'],
            contact_a=_dict_to_list_item(s['contact_a']),
            contact_b=_dict_to_list_item(s['contact_b']),
            confidence=s['confidence'],
            reason=s.get('reason'),
        ))
    
    return SuggestedMatchListResponse(items=items)


@router.post("/api/contacts/suggested-matches/regenerate")
def regenerate_suggested_matches(
    service: ContactService = Depends(get_service),
):
    """
    Regenerate suggested contact matches.
    
    Clears all pending suggestions and generates new ones based on:
    - Same username across platforms
    - Similar display names
    - Mutual group chat participation
    """
    result = service.generate_suggested_matches()
    return {
        "status": "completed",
        "suggestions_cleared": result["cleared"],
        "suggestions_created": result["created"],
    }


@router.post("/api/contacts/consolidate")
def consolidate_contacts():
    """
    Merge all contacts with exact same names.
    
    This is a cleanup operation that finds contacts with identical display names
    and automatically merges them. Useful for data imported before auto-merge
    was implemented.
    """
    from viewer.contacts.merger import ContactMerger
    
    merger = ContactMerger()
    stats = merger.consolidate_by_name()
    
    return {
        "status": "completed",
        **stats,
    }


# =============================================================================
# MERGE HISTORY ENDPOINTS
# =============================================================================

@router.get("/api/merge-history", response_model=MergeHistoryListResponse)
def list_merge_history(
    offset: int = Query(0, ge=0, description="Pagination offset"),
    limit: int = Query(50, ge=1, le=100, description="Results per page"),
    triggered_by: Optional[str] = Query(None, description="Filter by 'import' or 'user'"),
    merge_type: Optional[str] = Query(None, description="Filter by merge type"),
):
    """
    List merge history entries.
    
    Shows all contact merge operations with audit information including
    who triggered the merge and a snapshot of the source contact.
    """
    import json
    
    with get_connection() as conn:
        # Build query with optional filters
        where_clauses = ["1=1"]
        params: list = []
        
        if triggered_by:
            where_clauses.append("mh.triggered_by = ?")
            params.append(triggered_by)
        
        if merge_type:
            where_clauses.append("mh.merge_type = ?")
            params.append(merge_type)
        
        where_sql = " AND ".join(where_clauses)
        
        # Get total count
        count_row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM merge_history mh WHERE {where_sql}",
            params
        ).fetchone()
        total = count_row["cnt"] if count_row else 0
        
        # Get merge history entries with target contact name
        rows = conn.execute(
            f"""SELECT mh.*, c.display_name as target_display_name
                FROM merge_history mh
                LEFT JOIN contacts c ON c.id = mh.target_contact_id
                WHERE {where_sql}
                ORDER BY mh.merged_at DESC
                LIMIT ? OFFSET ?""",
            params + [limit, offset]
        ).fetchall()
        
        items = []
        for row in rows:
            # Parse source snapshot for source name
            source_name = None
            source_snapshot = None
            if row['source_snapshot']:
                try:
                    source_snapshot = json.loads(row['source_snapshot'])
                    source_name = source_snapshot.get('display_name')
                except (json.JSONDecodeError, TypeError):
                    pass
            
            items.append(MergeHistoryItem(
                id=row['id'],
                source_contact_name=source_name,
                target_contact_name=row['target_display_name'],
                target_contact_id=row['target_contact_id'],
                # SQLite's datetime('now') is UTC, but does not say so
                merged_at=datetime.fromisoformat(row['merged_at']).replace(tzinfo=timezone.utc),
                merge_type=row['merge_type'],
                reason=row['reason'],
                triggered_by=row['triggered_by'],
                source_snapshot=source_snapshot,
            ))
        
        return MergeHistoryListResponse(
            items=items,
            total=total,
            offset=offset,
        )


@router.post("/api/contacts/suggested-matches/{suggestion_id}/accept", response_model=ContactDetail)
def accept_suggested_match(
    suggestion_id: str,
    service: ContactService = Depends(get_service),
):
    """Accept a suggested match (merge contacts)."""
    
    try:
        merged_id = service.accept_suggested_match(suggestion_id)
        return get_contact(merged_id, service)
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "SUGGESTION_NOT_FOUND",
                    "message": str(e),
                    "details": {}
                }
            }
        )


@router.post("/api/contacts/suggested-matches/{suggestion_id}/reject")
def reject_suggested_match(
    suggestion_id: str,
    service: ContactService = Depends(get_service),
):
    """Reject a suggested match."""
    
    try:
        service.reject_suggested_match(suggestion_id)
        return {"status": "rejected"}
    except ValueError as e:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "SUGGESTION_NOT_FOUND",
                    "message": str(e),
                    "details": {}
                }
            }
        )


@router.get("/api/contacts/{contact_id}/suggested-matches", response_model=ContactSuggestedMatchListResponse)
def get_contact_suggested_matches(
    contact_id: str,
    service: ContactService = Depends(get_service),
):
    """
    Get suggested matches for a specific contact.
    
    Returns pending suggestions where this contact is either contact_a or contact_b.
    The response includes only the "other" contact in each match.
    """
    # Verify contact exists
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    # Get all suggestions involving this contact
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT sm.id, sm.contact_a_id, sm.contact_b_id, sm.confidence, sm.reason
               FROM suggested_matches sm
               JOIN contacts a ON a.id = sm.contact_a_id
               JOIN contacts b ON b.id = sm.contact_b_id
               WHERE sm.status = 'pending'
               AND (sm.contact_a_id = ? OR sm.contact_b_id = ?)
               ORDER BY (a.message_count > 0) + (b.message_count > 0) DESC,
                        sm.confidence DESC""",
            (contact_id, contact_id)
        ).fetchall()
    
    items = []
    for row in rows:
        # Determine which is the "other" contact
        other_id = row['contact_b_id'] if row['contact_a_id'] == contact_id else row['contact_a_id']
        
        # Get the other contact's details
        other_contact = service.get_contact(other_id)
        if not other_contact:
            continue  # Skip if other contact no longer exists
        
        items.append(ContactSuggestedMatchItem(
            id=row['id'],
            other_contact=_contact_to_list_item(other_contact),
            confidence=row['confidence'],
            reason=row['reason'],
        ))
    
    return ContactSuggestedMatchListResponse(items=items)


# =============================================================================
# CONTACT DETAIL ENDPOINTS (parameterized routes)
# =============================================================================

@router.get("/api/contacts/{contact_id}", response_model=ContactDetail)
def get_contact(
    contact_id: str,
    service: ContactService = Depends(get_service),
):
    """Get contact details with conversations."""
    
    contact = service.get_contact(contact_id)
    
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    # Get conversations for this contact
    conversations = _get_contact_conversations(contact_id)
    
    # Get detailed stats
    detail_stats = _get_contact_detail_stats(contact_id)
    
    item = _contact_to_list_item(contact)
    
    return ContactDetail(
        id=item.id,
        display_name=item.display_name,
        photo_url=item.photo_url,
        is_me=item.is_me,
        message_count=item.message_count,
        last_message_at=item.last_message_at,
        first_message_at=item.first_message_at,
        platforms=item.platforms,
        identities=item.identities,
        conversations=conversations,
        messages_sent=detail_stats['messages_sent'],
        messages_received=detail_stats['messages_received'],
        media_count=detail_stats['media_count'],
    )


@router.patch("/api/contacts/{contact_id}", response_model=ContactDetail)
def update_contact(
    contact_id: str,
    request: UpdateContactRequest,
    service: ContactService = Depends(get_service),
):
    """Update contact display name."""
    
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    if request.display_name is not None:
        service.update_display_name(contact_id, request.display_name)
    
    # Return updated contact
    return get_contact(contact_id, service)


@router.post("/api/contacts/merge", response_model=ContactDetail)
def merge_contacts(
    request: MergeRequest,
    service: ContactService = Depends(get_service),
):
    """Merge two contacts."""
    
    # Validate contacts exist
    source = service.get_contact(request.source_id)
    target = service.get_contact(request.target_id)
    
    if not source:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Source contact {request.source_id} not found",
                    "details": {}
                }
            }
        )
    
    if not target:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Target contact {request.target_id} not found",
                    "details": {}
                }
            }
        )
    
    if request.source_id == request.target_id:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_MERGE",
                    "message": "Cannot merge a contact with itself",
                    "details": {}
                }
            }
        )
    
    try:
        merged_id = service.merge_contacts(request.source_id, request.target_id)
        return get_contact(merged_id, service)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_MERGE",
                    "message": str(e),
                    "details": {}
                }
            }
        )


class ClaimAsMeRequest(BaseModel):
    """Request to claim an identity as Me."""
    identity_id: str


@router.post("/api/contacts/claim-as-me", response_model=ContactDetail)
def claim_identity_as_me(
    request: ClaimAsMeRequest,
    service: ContactService = Depends(get_service),
):
    """
    Claim an identity as belonging to "Me".
    
    Moves the specified identity from its current contact to the "Me" contact.
    If the source contact has only this identity, the source contact is deleted.
    """
    try:
        me_id = service.claim_identity_as_me(request.identity_id)
    except LookupError as e:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "IDENTITY_NOT_FOUND", "message": str(e), "details": {}}}
        )
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "ALREADY_ME", "message": str(e), "details": {}}}
        )
    
    return get_contact(me_id, service)


@router.post("/api/contacts/{contact_id}/set-as-me", response_model=ContactDetail)
def set_contact_as_me(
    contact_id: str,
    service: ContactService = Depends(get_service),
):
    """
    Designate a contact as "Me".
    
    - Sets is_me=TRUE on the target contact
    - Merges any existing "Me" contact into this one
    - All "me" identities will now belong to this contact
    """
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    if contact.is_me:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "ALREADY_ME",
                    "message": "This contact is already designated as Me",
                    "details": {}
                }
            }
        )
    
    try:
        service.set_as_me(contact_id)
        return get_contact(contact_id, service)
    except ValueError as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "SET_AS_ME_FAILED",
                    "message": str(e),
                    "details": {}
                }
            }
        )


@router.post("/api/contacts/{contact_id}/unmerge", response_model=ContactDetail)
def unmerge_identity(
    contact_id: str,
    request: UnmergeRequest,
    service: ContactService = Depends(get_service),
):
    """Split an identity into a new contact."""
    
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    # Verify identity belongs to contact
    identity_ids = [i.id for i in contact.identities]
    if request.identity_id not in identity_ids:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "IDENTITY_NOT_FOUND",
                    "message": f"Identity {request.identity_id} not found on contact {contact_id}",
                    "details": {}
                }
            }
        )
    
    if len(contact.identities) <= 1:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_MERGE",
                    "message": "Cannot unmerge the only identity from a contact",
                    "details": {}
                }
            }
        )
    
    try:
        new_contact_id = service.unmerge_identity(contact_id, request.identity_id)
        return get_contact(new_contact_id, service)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_MERGE",
                    "message": str(e),
                    "details": {}
                }
            }
        )


@router.post("/api/contacts/{contact_id}/photo")
def upload_contact_photo(
    contact_id: str,
    file: UploadFile = File(...),
    service: ContactService = Depends(get_service),
):
    """Upload a photo for a contact, stored directly in the database."""
    
    contact = service.get_contact(contact_id)
    if not contact:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CONTACT_NOT_FOUND",
                    "message": f"Contact {contact_id} not found",
                    "details": {}
                }
            }
        )
    
    # Validate file type
    allowed_types = ["image/jpeg", "image/png", "image/webp"]
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_FILE_TYPE",
                    "message": f"File type {file.content_type} not supported. Use JPEG, PNG, or WebP.",
                    "details": {}
                }
            }
        )
    
    content = file.file.read(MAX_PHOTO_BYTES + 1)
    if len(content) > MAX_PHOTO_BYTES or not _is_image(content):
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "INVALID_FILE",
                    "message": "The photo must be a valid image of at most 10 MB",
                    "details": {}
                }
            }
        )
    
    service.update_photo(contact_id, content)
    
    return get_contact(contact_id, service)


# =============================================================================
# IDENTITY ENDPOINTS
# =============================================================================

@router.patch("/api/identities/{identity_id}")
def update_identity(
    identity_id: str,
    request: UpdateIdentityRequest,
):
    """Update identity display name."""
    
    with get_connection() as conn:
        # Verify identity exists
        row = conn.execute(
            "SELECT id FROM contact_identities WHERE id = ?",
            (identity_id,)
        ).fetchone()
        
        if not row:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "IDENTITY_NOT_FOUND",
                        "message": f"Identity {identity_id} not found",
                        "details": {}
                    }
                }
            )
        
        conn.execute(
            "UPDATE contact_identities SET display_name = ? WHERE id = ?",
            (request.display_name, identity_id)
        )
        conn.commit()
        
        # Return updated identity
        updated = conn.execute(
            "SELECT * FROM contact_identities WHERE id = ?",
            (identity_id,)
        ).fetchone()
        
        return IdentityInfo(
            id=updated['id'],
            platform=updated['platform'],
            identity_type=updated['identity_type'],
            value=updated['identity_value'],
            display_name=updated['display_name'],
        )


# =============================================================================
# HELPERS
# =============================================================================

def _is_image(content: bytes) -> bool:
    """Check that the bytes are an image, whatever the upload says it is."""
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
        return True
    except Exception:
        return False


def _list_sources(identities: Iterable[tuple[str, bool]]) -> List[str]:
    """
    Where a contact is from, with Weaver last.

    Args:
        identities: The platform of each identity, and whether it is in Weaver
    """
    platforms = set()
    in_any_weaver = False
    for platform, in_weaver in identities:
        in_any_weaver |= in_weaver
        # Contacts from Weaver are read as vCards
        if not (in_weaver and platform == Platform.VCARD.value):
            platforms.add(platform)
    return sorted(platforms) + ([WEAVER] if in_any_weaver else [])


def _contact_to_list_item(contact, dm_count: int = 0, group_count: int = 0) -> ContactListItem:
    """Convert ContactWithIdentities to ContactListItem."""
    
    platforms = _list_sources((i.platform.value, i.in_weaver) for i in contact.identities)
    
    # Build identity info list
    identities = [
        IdentityInfo(
            id=i.id,
            platform=i.platform.value,
            identity_type=i.identity_type,
            value=i.identity_value,
            display_name=i.display_name,
            in_weaver=i.in_weaver,
        )
        for i in contact.identities
    ]
    
    photo_url = f"/api/media/contacts/{contact.id}/photo" if contact.has_photo else None
    
    return ContactListItem(
        id=contact.id,
        display_name=contact.display_name,
        photo_url=photo_url,
        is_me=contact.is_me,
        message_count=contact.message_count,
        dm_message_count=dm_count,
        group_message_count=group_count,
        last_message_at=contact.last_message_at,
        first_message_at=contact.first_message_at,
        platforms=platforms,
        identities=identities,
    )


def _dict_to_list_item(data: dict) -> ContactListItem:
    """Convert dict from get_suggested_matches to ContactListItem."""
    
    platforms = _list_sources(
        (i['platform'], i['in_weaver']) for i in data.get('identities', [])
    )
    
    identities = [
        IdentityInfo(
            id=i['id'],
            platform=i['platform'],
            identity_type=i['identity_type'],
            value=i['identity_value'],
            display_name=i.get('display_name'),
            in_weaver=i['in_weaver'],
        )
        for i in data.get('identities', [])
    ]
    
    photo_url = f"/api/media/contacts/{data['id']}/photo" if data.get('has_photo') else None
    
    # Note: DM/group counts not calculated for list view (too expensive per-contact)
    
    return ContactListItem(
        id=data['id'],
        display_name=data.get('display_name'),
        photo_url=photo_url,
        is_me=data.get('is_me', False),
        message_count=data.get('message_count', 0),
        dm_message_count=0,
        group_message_count=0,
        last_message_at=data.get('last_message_at'),
        first_message_at=data.get('first_message_at'),
        platforms=platforms,
        identities=identities,
    )


def _batch_calculate_message_counts(contact_ids: List[str]) -> tuple[dict, dict]:
    """
    Calculate DM and group message counts for a batch of contacts.
    
    Returns (dm_counts, group_counts) dicts mapping contact_id -> count.
    """
    if not contact_ids:
        return {}, {}
    
    dm_counts = {cid: 0 for cid in contact_ids}
    group_counts = {cid: 0 for cid in contact_ids}
    
    placeholders = ','.join(['?' for _ in contact_ids])
    
    with get_connection() as conn:
        # Query to get message counts per contact, split by DM vs group
        rows = conn.execute(
            f"""
            SELECT 
                ci.contact_id,
                CASE WHEN c.is_group THEN 'group' ELSE 'dm' END as conv_type,
                COUNT(*) as msg_count
            FROM messages m
            JOIN conversations c ON m.conversation_id = c.id
            JOIN contact_identities ci ON m.sender_identity_id = ci.id
            WHERE ci.contact_id IN ({placeholders})
            GROUP BY ci.contact_id, conv_type
            """,
            contact_ids
        ).fetchall()
        
        for row in rows:
            contact_id = row['contact_id']
            if row['conv_type'] == 'dm':
                dm_counts[contact_id] = row['msg_count']
            else:
                group_counts[contact_id] = row['msg_count']
    
    return dm_counts, group_counts


def _get_contact_conversations(contact_id: str) -> List[ConversationSummary]:
    """Get conversations for a contact with count of messages sent by the contact."""
    
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT 
                   c.id, 
                   c.platform, 
                   c.is_group,
                   (SELECT COUNT(*) 
                    FROM messages m 
                    WHERE m.conversation_id = c.id 
                    AND m.sender_identity_id IN (
                        SELECT ci2.id FROM contact_identities ci2 
                        WHERE ci2.contact_id = ?
                    )) as sent_message_count,
                   (SELECT COUNT(DISTINCT cp2.identity_id) 
                    FROM conversation_participants cp2 
                    WHERE cp2.conversation_id = c.id) as participant_count
               FROM conversations c
               JOIN conversation_participants cp ON c.id = cp.conversation_id
               JOIN contact_identities ci ON cp.identity_id = ci.id
               WHERE ci.contact_id = ?
               GROUP BY c.id, c.platform
               ORDER BY c.is_group ASC, participant_count ASC, sent_message_count DESC""",
            (contact_id, contact_id)
        ).fetchall()
        
        return [
            ConversationSummary(
                id=row['id'],
                platform=row['platform'],
                message_count=row['sent_message_count'] or 0,
                participant_count=row['participant_count'] or 1,
                is_group=bool(row['is_group']),
            )
            for row in rows
        ]


def _get_contact_detail_stats(contact_id: str) -> dict:
    """
    Get detailed statistics for a contact.
    
    Returns dict with:
    - messages_sent: Messages sent BY this contact
    - messages_received: Messages sent TO this contact (from me, in their conversations)
    - media_count: Total media attachments in conversations with this contact
    """
    with get_connection() as conn:
        # Get conversation IDs where this contact participates
        conv_ids_rows = conn.execute(
            """SELECT DISTINCT c.id
               FROM conversations c
               JOIN conversation_participants cp ON c.id = cp.conversation_id
               JOIN contact_identities ci ON cp.identity_id = ci.id
               WHERE ci.contact_id = ?""",
            (contact_id,)
        ).fetchall()
        
        if not conv_ids_rows:
            return {'messages_sent': 0, 'messages_received': 0, 'media_count': 0}
        
        conv_ids = [row['id'] for row in conv_ids_rows]
        placeholders = ','.join(['?' for _ in conv_ids])
        
        # Messages sent BY this contact (they are the sender)
        sent_row = conn.execute(
            f"""SELECT COUNT(*) as cnt
                FROM messages m
                WHERE m.conversation_id IN ({placeholders})
                AND m.sender_identity_id IN (
                    SELECT id FROM contact_identities WHERE contact_id = ?
                )""",
            conv_ids + [contact_id]
        ).fetchone()
        messages_sent = sent_row['cnt'] if sent_row else 0
        
        # Messages sent TO this contact (is_from_me=1 in their conversations)
        received_row = conn.execute(
            f"""SELECT COUNT(*) as cnt
                FROM messages m
                WHERE m.conversation_id IN ({placeholders})
                AND m.is_from_me = 1""",
            conv_ids
        ).fetchone()
        messages_received = received_row['cnt'] if received_row else 0
        
        # Media attachments in conversations with this contact
        media_row = conn.execute(
            f"""SELECT COUNT(*) as cnt
                FROM attachments a
                JOIN messages m ON a.message_id = m.id
                WHERE m.conversation_id IN ({placeholders})""",
            conv_ids
        ).fetchone()
        media_count = media_row['cnt'] if media_row else 0
        
        return {
            'messages_sent': messages_sent,
            'messages_received': messages_received,
            'media_count': media_count,
        }
