-- Messages Archive Database Schema
-- Multi-platform message storage with unified contacts

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- CONTACTS

CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,                          -- UUID
    display_name TEXT,                            -- Contact name (nullable)
    display_name_source TEXT,                     -- 'user', 'vcard', 'import' - tracks authority
    collapsed_name TEXT,                          -- Lowercase alphanumeric only, for fuzzy matching
    is_me BOOLEAN NOT NULL DEFAULT FALSE,         -- True for owner contact
    photo_data BLOB,                              -- Contact photo binary data (JPEG)
    photo_source TEXT,                            -- 'user', 'vcard', NULL (import-derived)
    
    -- Denormalized stats (updated during import)
    message_count INTEGER NOT NULL DEFAULT 0,
    first_message_at TEXT,                        -- ISO 8601 timestamp
    last_message_at TEXT,                         -- ISO 8601 timestamp
    
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_contacts_is_me ON contacts(is_me);
CREATE INDEX IF NOT EXISTS idx_contacts_display_name ON contacts(display_name);
CREATE INDEX IF NOT EXISTS idx_contacts_last_message_at ON contacts(last_message_at);
CREATE INDEX IF NOT EXISTS idx_contacts_collapsed_name ON contacts(collapsed_name);


-- CONTACT IDENTITIES

CREATE TABLE IF NOT EXISTS contact_identities (
    id TEXT PRIMARY KEY,                          -- UUID
    contact_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    
    platform TEXT NOT NULL,                       -- Platform enum value
    identity_type TEXT NOT NULL,                  -- IdentityType enum value
    identity_value TEXT NOT NULL,                 -- Normalized: E.164 phone, lowercase email
    display_name TEXT,                            -- Platform-provided display name
    
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,    -- Primary identity for this contact
    in_weaver BOOLEAN NOT NULL DEFAULT FALSE,     -- Whether Weaver had it at the last update
    
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    
    UNIQUE(platform, identity_type, identity_value)
);

CREATE INDEX IF NOT EXISTS idx_identities_contact_id ON contact_identities(contact_id);
CREATE INDEX IF NOT EXISTS idx_identities_platform ON contact_identities(platform);
CREATE INDEX IF NOT EXISTS idx_identities_lookup ON contact_identities(platform, identity_type, identity_value);


-- EXPORTS (tracks individual export folders that have been imported)

CREATE TABLE IF NOT EXISTS exports (
    id TEXT PRIMARY KEY,                          -- UUID
    path TEXT NOT NULL UNIQUE,                    -- Export folder name (e.g., "instagram-alexrivera-20251007")
    full_path TEXT NOT NULL,                      -- Full filesystem path to export
    platform TEXT NOT NULL,                       -- Platform enum value
    imported_at TEXT NOT NULL DEFAULT (datetime('now')),
    message_count INTEGER NOT NULL DEFAULT 0,     -- Messages imported from this export
    exported_at TEXT                              -- When it was made (Instagram only)
);

CREATE INDEX IF NOT EXISTS idx_exports_platform ON exports(platform);
CREATE INDEX IF NOT EXISTS idx_exports_imported_at ON exports(imported_at DESC);


-- CONVERSATIONS

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,                          -- UUID
    platform TEXT NOT NULL,                       -- Platform enum value
    platform_id TEXT,                             -- Native platform conversation ID
    
    name TEXT,                                    -- Group chat name (nullable for DMs)
    is_group BOOLEAN NOT NULL DEFAULT FALSE,
    photo_data BLOB,                              -- Group chat photo binary data (JPEG)
    
    -- For 1:1 conversations, link to the other party
    contact_id TEXT REFERENCES contacts(id),      -- NULL for group chats
    
    -- Source tracking
    export_id TEXT REFERENCES exports(id),        -- Which export this conversation came from
    
    -- Denormalized stats
    message_count INTEGER NOT NULL DEFAULT 0,
    first_message_at TEXT,
    last_message_at TEXT,
    last_message_preview TEXT,                    -- Truncated last message for sidebar
    last_message_is_from_me BOOLEAN,              -- Whether last message was sent by me
    
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    
    UNIQUE(platform, platform_id)
);

CREATE INDEX IF NOT EXISTS idx_conversations_platform ON conversations(platform);
CREATE INDEX IF NOT EXISTS idx_conversations_contact_id ON conversations(contact_id);
CREATE INDEX IF NOT EXISTS idx_conversations_last_message_at ON conversations(last_message_at);
CREATE INDEX IF NOT EXISTS idx_conversations_is_group ON conversations(is_group);
CREATE INDEX IF NOT EXISTS idx_conversations_export ON conversations(export_id);


-- CONVERSATION PARTICIPANTS (for group chats)

CREATE TABLE IF NOT EXISTS conversation_participants (
    id TEXT PRIMARY KEY,                          -- UUID
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    identity_id TEXT NOT NULL REFERENCES contact_identities(id),
    
    joined_at TEXT,                               -- When they joined (if known)
    left_at TEXT,                                 -- When they left (if known)
    
    UNIQUE(conversation_id, identity_id)
);

CREATE INDEX IF NOT EXISTS idx_participants_conversation ON conversation_participants(conversation_id);
CREATE INDEX IF NOT EXISTS idx_participants_identity ON conversation_participants(identity_id);
-- Covering index for common participant lookups
CREATE INDEX IF NOT EXISTS idx_conv_participants_lookup ON conversation_participants(conversation_id, identity_id);


-- CONVERSATION NAMES (Instagram only)
-- Its exports only have the current names of people. Which names an export used
-- in a conversation tells whether two names can be the same person: not if one
-- export has both.

CREATE TABLE IF NOT EXISTS conversation_names (
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    export_id TEXT NOT NULL REFERENCES exports(id) ON DELETE CASCADE,
    identity_id TEXT NOT NULL REFERENCES contact_identities(id) ON DELETE CASCADE,
    role TEXT,                                    -- 'me', 'other' (in 1:1 chats) or NULL
    
    PRIMARY KEY (conversation_id, export_id, identity_id)
);

CREATE INDEX IF NOT EXISTS idx_conversation_names_export ON conversation_names(export_id);
CREATE INDEX IF NOT EXISTS idx_conversation_names_identity ON conversation_names(identity_id);


-- MESSAGES

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,                          -- Canonical ID (platform-prefixed)
    platform TEXT NOT NULL,
    platform_id TEXT,                             -- Native platform message ID (nullable)
    
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    sender_identity_id TEXT REFERENCES contact_identities(id),
    
    -- For sent messages, which of my identities sent it
    source_identity_id TEXT REFERENCES contact_identities(id),
    
    -- Source tracking
    export_id TEXT REFERENCES exports(id),        -- Which export this message came from
    
    timestamp TEXT NOT NULL,                      -- ISO 8601 UTC
    
    message_type TEXT NOT NULL,                   -- MessageType enum
    text TEXT,                                    -- Message content (nullable for media-only)
    
    is_from_me BOOLEAN NOT NULL DEFAULT FALSE,
    
    -- Reaction-specific fields
    reaction_type TEXT,                           -- e.g., 'heart', 'laugh', 'emoji:thumbsup'
    reaction_target_id TEXT REFERENCES messages(id),
    
    -- System message fields
    system_action TEXT,                           -- SystemAction enum
    
    -- For group chat cross-account deduplication
    dedup_key TEXT,                               -- Hash for received group messages
    
    -- Metadata
    raw_metadata TEXT,                            -- JSON blob for platform-specific data
    
    deleted_at TEXT,                              -- Soft delete timestamp
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_identity_id);
CREATE INDEX IF NOT EXISTS idx_messages_platform ON messages(platform);
CREATE INDEX IF NOT EXISTS idx_messages_type ON messages(message_type);
CREATE INDEX IF NOT EXISTS idx_messages_dedup ON messages(dedup_key) WHERE dedup_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_messages_export ON messages(export_id);

-- Composite index for conversation message loading
CREATE INDEX IF NOT EXISTS idx_messages_conv_time ON messages(conversation_id, timestamp DESC);

-- Partial index for reaction lookups
CREATE INDEX IF NOT EXISTS idx_messages_reaction_target 
ON messages(reaction_target_id, message_type) 
WHERE message_type = 'reaction';


-- FULL-TEXT SEARCH (FTS5) for message text search

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text,
    content='messages',
    content_rowid='rowid'
);

-- Triggers to keep FTS index in sync with messages table
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES('delete', old.rowid, old.text);
END;

CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text) VALUES('delete', old.rowid, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.rowid, new.text);
END;


-- ATTACHMENTS

CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,                          -- UUID
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    
    source_path TEXT,                             -- Absolute path to file in export directory
    original_filename TEXT,
    mime_type TEXT,
    size_bytes INTEGER,
    
    -- Dimensions (for images/video)
    width INTEGER,
    height INTEGER,
    duration_ms INTEGER,                          -- For audio/video
    
    thumbnail_data BLOB,                          -- Generated thumbnail (JPEG)
    
    is_missing BOOLEAN NOT NULL DEFAULT FALSE,    -- True if file not found in export
    checksum TEXT,                                -- SHA256 hash
    
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_attachments_message ON attachments(message_id);
CREATE INDEX IF NOT EXISTS idx_attachments_mime ON attachments(mime_type);


-- MEDIA ITEMS (photos and videos that don't belong to a message)

CREATE TABLE IF NOT EXISTS media_items (
    id TEXT PRIMARY KEY,                          -- UUID, never the same as one in attachments
    platform TEXT NOT NULL,                       -- Platform enum value
    export_id TEXT REFERENCES exports(id),        -- Which export this came from
    
    timestamp TEXT NOT NULL,                      -- ISO 8601 UTC
    caption TEXT,
    albums TEXT NOT NULL DEFAULT '[]',            -- JSON array of names
    
    source_path TEXT NOT NULL,                    -- Absolute path to file in export directory
    original_filename TEXT,
    mime_type TEXT,
    size_bytes INTEGER,
    
    -- Dimensions (for images/video)
    width INTEGER,
    height INTEGER,
    duration_ms INTEGER,
    
    thumbnail_data BLOB,                          -- Generated thumbnail (JPEG)
    checksum TEXT NOT NULL,                       -- Hash of the content
    
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    
    -- The same file is often in several albums and exports
    UNIQUE(platform, checksum)
);

CREATE INDEX IF NOT EXISTS idx_media_items_timestamp ON media_items(timestamp);
CREATE INDEX IF NOT EXISTS idx_media_items_export ON media_items(export_id);
CREATE INDEX IF NOT EXISTS idx_media_items_path ON media_items(source_path);


-- PROCESSED FILES (what memoria made of the originals, by the hash of the original)

CREATE TABLE IF NOT EXISTS processed_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,         -- Higher for output that was linked later
    path TEXT NOT NULL UNIQUE,                    -- Absolute path to the processed file
    output TEXT NOT NULL,                         -- Output folder that it is in
    platform TEXT,                                -- Platform enum value, if it is known
    checksum TEXT NOT NULL,                       -- Hash of the original, as in attachments
    overlay TEXT                                  -- Hash of the overlay that was added
);

CREATE INDEX IF NOT EXISTS idx_processed_files_checksum ON processed_files(checksum);
CREATE INDEX IF NOT EXISTS idx_processed_files_output ON processed_files(output);


-- IMPORT LOG

CREATE TABLE IF NOT EXISTS import_log (
    id TEXT PRIMARY KEY,                          -- UUID
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT,
    
    status TEXT NOT NULL DEFAULT 'pending',       -- ImportStatus enum
    
    -- What was imported
    export_paths TEXT,                            -- JSON array of paths processed
    
    -- Statistics
    messages_added INTEGER NOT NULL DEFAULT 0,
    messages_skipped INTEGER NOT NULL DEFAULT 0,
    messages_failed INTEGER NOT NULL DEFAULT 0,
    contacts_created INTEGER NOT NULL DEFAULT 0,
    contacts_merged INTEGER NOT NULL DEFAULT 0,
    
    -- Error tracking
    error_message TEXT,
    error_details TEXT                            -- JSON blob
);

CREATE INDEX IF NOT EXISTS idx_import_log_status ON import_log(status);
CREATE INDEX IF NOT EXISTS idx_import_log_started ON import_log(started_at DESC);


-- SUGGESTED MATCHES

CREATE TABLE IF NOT EXISTS suggested_matches (
    id TEXT PRIMARY KEY,                          -- UUID
    contact_a_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    contact_b_id TEXT NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    
    confidence REAL NOT NULL,                     -- 0.0 to 1.0
    reason TEXT,                                  -- Human-readable explanation
    
    status TEXT NOT NULL DEFAULT 'pending',       -- 'pending', 'accepted', 'rejected'
    
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at TEXT,
    
    UNIQUE(contact_a_id, contact_b_id)
);

CREATE INDEX IF NOT EXISTS idx_suggested_matches_status ON suggested_matches(status);


-- MERGE HISTORY (Audit trail for contact merges)

CREATE TABLE IF NOT EXISTS merge_history (
    id TEXT PRIMARY KEY,                          -- UUID
    source_contact_id TEXT NOT NULL,              -- Contact that was merged (deleted)
    target_contact_id TEXT NOT NULL,              -- Contact that was merged into (kept)
    merged_at TEXT NOT NULL DEFAULT (datetime('now')),
    
    merge_type TEXT NOT NULL,                     -- 'auto:phone', 'auto:email', 'auto:name', 'manual', 'suggestion'
    reason TEXT,                                  -- Human-readable explanation
    
    source_snapshot TEXT,                         -- JSON blob of source contact before merge
    triggered_by TEXT NOT NULL DEFAULT 'user'     -- 'import' or 'user'
);

CREATE INDEX IF NOT EXISTS idx_merge_history_merged_at ON merge_history(merged_at DESC);
CREATE INDEX IF NOT EXISTS idx_merge_history_triggered_by ON merge_history(triggered_by);
CREATE INDEX IF NOT EXISTS idx_merge_history_target ON merge_history(target_contact_id);


-- SETTINGS

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

