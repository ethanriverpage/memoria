"""Contact unification package.

This package provides contact management functionality:
- Identity normalization (phone, email, username)
- Definitive match detection (auto-merge)
- Suggested match generation (fuzzy matching)
- Merge/unmerge operations
- Display name resolution
- Contact statistics
- vCard import
"""

from .normalizer import IdentityNormalizer, get_normalizer
from .matcher import ContactMatcher, MatchResult, SuggestedMatchCandidate
from .merger import ContactMerger
from .display_name import DisplayNameResolver
from .stats import ContactStats
from .vcard_importer import VCardImporter
from .service import ContactService, get_contact_service

__all__ = [
    # Normalizer
    "IdentityNormalizer",
    "get_normalizer",
    # Matcher
    "ContactMatcher",
    "MatchResult",
    "SuggestedMatchCandidate",
    # Merger
    "ContactMerger",
    # Display name
    "DisplayNameResolver",
    # Stats
    "ContactStats",
    # vCard
    "VCardImporter",
    # Service
    "ContactService",
    "get_contact_service",
]

