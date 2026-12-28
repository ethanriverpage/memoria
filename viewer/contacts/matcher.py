"""Contact matching logic for auto-merge and suggestions."""

import logging
import re
from dataclasses import dataclass, replace
from typing import Iterator, Optional

from viewer.db import get_connection
from viewer.db.enums import IdentityType
from .normalizer import get_normalizer

logger = logging.getLogger(__name__)


# Words to ignore when doing token-based name matching
STOPWORDS = frozenset(
    {
        # Common words
        "the",
        "and",
        "user",
        "account",
        "contact",
        "unknown",
        "deleted",
        "person",
        "member",
        "guest",
        "admin",
        "test",
        "demo",
        "null",
        "none",
        # Short common words (also filtered by length, but explicit here)
        "mr",
        "ms",
        "mrs",
        "dr",
        "jr",
        "sr",
    }
)

# Patterns for placeholder contacts that should be excluded from matching
PLACEHOLDER_PATTERNS = [
    re.compile(r"^deleted\s*user", re.IGNORECASE),
    re.compile(r"^deleted\.", re.IGNORECASE),  # e.g., "deleted.user.20"
    re.compile(r"^unknown\s*user", re.IGNORECASE),
    re.compile(r"^user\s*\d+$", re.IGNORECASE),
    re.compile(r"^instagram\s*user", re.IGNORECASE),
    re.compile(r"^snapchat\s*user", re.IGNORECASE),
    re.compile(r"fan\s*page", re.IGNORECASE),  # Fan pages
    re.compile(r"&", re.IGNORECASE),  # Organizations like "Smith & Sons"
    re.compile(r"^Camp\s+\w", re.IGNORECASE),  # Camp names
    re.compile(r"\bby\s+the\b", re.IGNORECASE),  # "Fruit by the Foot" etc.
]

# How the reasons of matches on an identifier, not only on a name, begin
IDENTIFIER_MATCH_REASONS = (
    "Exact match: phone",
    "Exact match: email",
    "Exact match: username",
)

# Confidence of a match where all that is shared is a first name or nickname
NAME_ONLY_CONFIDENCE = 0.9

# Pattern to detect phone numbers (should not be matched by name similarity)
# Matches strings that are primarily digits with optional + prefix and formatting
PHONE_NUMBER_PATTERN = re.compile(r"^\+?[\d\s\-\(\)\.]{7,}$")

# Pattern to detect email addresses (should not be matched by name similarity)
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Patterns for stripping common username decorators
# These are applied in order to clean usernames for matching
USERNAME_DECORATOR_PATTERNS = [
    # Strip xx prefix/suffix (e.g., "xxharperxx" -> "harper")
    (re.compile(r"^x{2,}(.+?)x{2,}$", re.IGNORECASE), r"\1"),
    (re.compile(r"^x{2,}(.+)$", re.IGNORECASE), r"\1"),
    (re.compile(r"(.+?)x{2,}$", re.IGNORECASE), r"\1"),
    # Strip trailing numbers (e.g., "wyattb123" -> "wyattb", "sarah1" -> "sarah")
    (re.compile(r"^(.+?)\d+$"), r"\1"),
    # Strip doubled vowels at end (e.g., "mendozaa" -> "mendoza")
    (re.compile(r"^(.+?)([aeiou])\2+$", re.IGNORECASE), r"\1\2"),
    # Strip leading/trailing underscores (e.g., "_username_" -> "username")
    (re.compile(r"^_+(.+?)_+$"), r"\1"),
    (re.compile(r"^_+(.+)$"), r"\1"),
    (re.compile(r"(.+?)_+$"), r"\1"),
]

# Pattern to extract firstname + last initial from username
# Matches patterns like "wyattb", "jasminev", "sarahj" (4+ char name + single letter)
FIRSTNAME_INITIAL_PATTERN = re.compile(r"^([a-z]{4,})([a-z])$", re.IGNORECASE)


@dataclass
class MatchResult:
    """Result of a contact match operation."""

    contact_id: Optional[str]
    is_definitive: bool
    confidence: float
    reason: str


@dataclass
class SuggestedMatchCandidate:
    """A potential contact match for user review."""

    contact_a_id: str
    contact_b_id: str
    confidence: float
    reason: str


@dataclass
class PairSignals:
    """
    Collected signals for a contact pair used in composite scoring.

    All signals are gathered once per pair, then combined into a final
    confidence score using additive boosts and multiplicative penalties.
    """

    contact_a_id: str
    contact_b_id: str
    name_a: str
    name_b: str

    # Positive signals (additive boosts)
    username_decomposition_match: bool = False  # Username matches full name
    username_decomposition_length: int = 0  # Length of matching username (for scaling)
    lcs_length: int = 0  # Longest common substring length
    shared_token_count: int = 0  # Number of shared name tokens
    levenshtein_similarity: float = 0.0  # Name similarity (0-1)
    initial_lastname_match: bool = False  # e.g., "danah" matches "Dana Holt"
    cross_platform_username_match: bool = False  # Same username on different platforms
    nickname_match: bool = False  # First names are nickname pairs (Josh/Joshua)
    email_local_match: bool = False  # Same email local part, different domain
    cleaned_username_match: bool = False  # Cleaned username matches first name
    cleaned_username_length: int = 0  # Length of cleaned username (for scaling)
    firstname_initial_match: bool = False  # Username is firstname+initial pattern

    # Context for penalties
    platforms_a: set = None  # Platforms contact A is on
    platforms_b: set = None  # Platforms contact B is on
    name_a_word_count: int = 0  # Number of words in name A
    name_b_word_count: int = 0  # Number of words in name B
    lcs_string: str = ""  # The actual longest common substring
    username_lastname_a: str = ""  # Last name extracted from contact A's username
    username_lastname_b: str = ""  # Last name extracted from contact B's username

    def __post_init__(self):
        if self.platforms_a is None:
            self.platforms_a = set()
        if self.platforms_b is None:
            self.platforms_b = set()


@dataclass
class ContactData:
    """
    Pre-computed data for a contact used in candidate pair generation.

    This stores all the normalized/tokenized data needed for matching
    so we only compute it once per contact.
    """

    contact_id: str
    display_name: str
    normalized_name: str  # Lowercase alpha only for LCS matching
    tokens: set  # Name tokens for token matching
    word_count: int  # Number of words in name
    platforms: set  # Set of platforms (snapchat, instagram, etc.)
    usernames: list  # List of usernames for decomposition matching
    initial_patterns: set  # Generated initial+lastname patterns
    email_local_parts: set  # Email local parts (before @) for matching
    first_name: str = ""  # First word of display name
    cleaned_usernames: set = None  # Usernames with decorators stripped
    username_firstname_initials: set = None  # Parsed (firstname, initial) from usernames
    last_initial: str = ""  # Last name initial for matching
    collapsed_name: str = ""  # Lowercase alphanumeric only, for fuzzy matching

    def __post_init__(self):
        if self.tokens is None:
            self.tokens = set()
        if self.platforms is None:
            self.platforms = set()
        if self.usernames is None:
            self.usernames = []
        if self.initial_patterns is None:
            self.initial_patterns = set()
        if self.email_local_parts is None:
            self.email_local_parts = set()
        if self.cleaned_usernames is None:
            self.cleaned_usernames = set()
        if self.username_firstname_initials is None:
            self.username_firstname_initials = set()


class ContactMatcher:
    """
    Finds matching contacts based on identity information.

    Definitive matches (auto-merge):
    - Same phone number (normalized E.164)
    - Same email address (normalized)

    Suggested matches (user review):
    - Exact matches (phone, email, username, display name) = 100% confidence
    - Same username across different platforms
    - Similar display names (Levenshtein)
    - Shared name tokens (word-based fuzzy matching)
    """

    DEFINITIVE_THRESHOLD = 1.0
    SUGGESTION_THRESHOLD = 0.45
    MIN_TOKEN_LENGTH = 4  # Minimum word length for token matching
    MIN_LCS_LENGTH = 10  # Minimum consecutive character match

    # Composite scoring weights (additive)
    # Tuned so very strong matches (14+ char exact) hit 95%, with good spread below
    SCORE_BASE = 0.35  # Starting confidence for any candidate pair
    SCORE_USERNAME_DECOMPOSITION = 0.35  # Username matches full name
    SCORE_LCS_PER_CHAR = 0.03  # Per character over MIN_LCS_LENGTH-1
    SCORE_LCS_MAX = 0.25  # Maximum LCS bonus
    SCORE_SHARED_TOKENS_MULTI = 0.10  # 2+ shared tokens
    SCORE_SHARED_TOKENS_SINGLE = 0.05  # Single shared token
    SCORE_LEVENSHTEIN_HIGH = 0.12  # Levenshtein similarity > 0.85
    SCORE_LEVENSHTEIN_MED = 0.06  # Levenshtein similarity > 0.75
    SCORE_INITIAL_LASTNAME = 0.15  # Initial+lastname pattern match
    SCORE_CROSS_PLATFORM_USERNAME = 0.10  # Same username different platforms
    SCORE_NICKNAME_MATCH = 0.10  # First names are known nickname pairs (Josh/Joshua)
    SCORE_EMAIL_LOCAL_MATCH = 0.25  # Same email local part, different domain
    SCORE_CLEANED_USERNAME_MATCH = 0.15  # Cleaned username matches first name
    SCORE_FIRSTNAME_INITIAL_MATCH = 0.20  # Username is firstname+initial pattern

    # Username length scaling parameters
    # Short usernames (like "john") are less specific, so we scale down their match score
    # This gives sub-linear scaling from MIN_LENGTH to FULL_LENGTH
    USERNAME_LENGTH_MIN = 3  # Minimum username length to consider (below = 0%)
    USERNAME_LENGTH_FULL = 10  # Length at which username gets full score

    # Common nickname pairs (bidirectional)
    # Maps short names to their canonical full form
    NICKNAME_PAIRS = {
        # Short -> Full mappings
        "beth": "elizabeth",
        "liz": "elizabeth",
        "lizzy": "elizabeth",
        "mike": "michael",
        "mikey": "michael",
        "bill": "william",
        "will": "william",
        "billy": "william",
        "bob": "robert",
        "rob": "robert",
        "robbie": "robert",
        "bobby": "robert",
        "dick": "richard",
        "rick": "richard",
        "richie": "richard",
        "jim": "james",
        "jimmy": "james",
        "jamie": "james",
        "tom": "thomas",
        "tommy": "thomas",
        "johnny": "john",
        "jon": "jonathan",
        "kate": "katherine",
        "kathy": "katherine",
        "katie": "katherine",
        "dan": "daniel",
        "danny": "daniel",
        "joe": "joseph",
        "joey": "joseph",
        "nick": "nicholas",
        "nicky": "nicholas",
        "alex": "alexander",
        "xander": "alexander",
        "sam": "samuel",
        "sammy": "samuel",
        "chris": "christopher",
        "matt": "matthew",
        "matty": "matthew",
        "ben": "benjamin",
        "benji": "benjamin",
        "benny": "benjamin",
        "jake": "jacob",
        "nate": "nathan",
        "nat": "nathan",
        "zach": "zachary",
        "zack": "zachary",
        "jen": "jennifer",
        "jenny": "jennifer",
        "steph": "stephanie",
        "meghan": "megan",
        "becky": "rebecca",
        "becca": "rebecca",
        "vicky": "victoria",
        "tori": "victoria",
        "mandy": "amanda",
        "tony": "anthony",
        "ted": "edward",
        "ed": "edward",
        "eddie": "edward",
        "charlie": "charles",
        "chuck": "charles",
        "dave": "david",
        "steve": "steven",
        "stevie": "steven",
        "andy": "andrew",
        "drew": "andrew",
        "pat": "patrick",
        "patty": "patricia",
        "greg": "gregory",
        "jeff": "jeffrey",
        "max": "maximilian",
        "maxim": "maximilian",
        "josh": "joshua",
        "jack": "jackson",  # Jack is more commonly short for Jackson
        "abby": "abigail",
        "maddy": "madison",
        "maddie": "madison",
        "lex": "alexis",
        "ali": "alison",
        "cathy": "catherine",
        "sue": "susan",
        "susie": "susan",
        "debbie": "deborah",
        "deb": "deborah",
        "barb": "barbara",
        "pam": "pamela",
        "lori": "lorraine",
        "peggy": "margaret",
        "maggie": "margaret",
        "meg": "margaret",
    }

    # Composite scoring penalties (multiplicative)
    PENALTY_SAME_PLATFORM = 0.85  # Both contacts on same platform
    PENALTY_BOTH_SINGLE_PLATFORM = 0.60  # Both contacts only on one platform and it's the same
    PENALTY_SINGLE_TOKEN_ONLY = 0.75  # Only one token matches
    PENALTY_FIRST_NAME_ONLY = 0.70  # Only first name matches (multi-word names)
    PENALTY_LAST_NAME_ONLY = 0.65  # Only last name matches (multi-word names)
    PENALTY_INITIAL_MISMATCH = 0.60  # First name matches but last initial differs
    PENALTY_NAME_POSITION_MISMATCH = (
        0.50  # Token is first name in one, last name in other
    )
    PENALTY_USERNAME_LASTNAME_MISMATCH = (
        0.40  # Username has embedded last name that doesn't match
    )
    PENALTY_LCS_FIRST_NAME_ONLY = 0.0  # Remove LCS boost if it's just first name

    def __init__(self):
        self.normalizer = get_normalizer()

    def _username_length_scale(self, length: int) -> float:
        """
        Calculate scaling factor for username match based on length.

        Short usernames like "john" (4 chars) are common names that could match
        many people, while "emily.walker13" (12 chars cleaned) is very specific.

        Returns a value between 0 and 1:
        - 4 chars: ~14% (very low confidence for short common names)
        - 6 chars: ~43%
        - 8 chars: ~71%
        - 10+ chars: 100% (full confidence)

        Uses formula: ((length - MIN) / (FULL - MIN)) ^ 0.7
        The 0.7 exponent makes it slightly sub-linear (faster ramp-up)
        """
        if length < self.USERNAME_LENGTH_MIN:
            return 0.0

        if length >= self.USERNAME_LENGTH_FULL:
            return 1.0

        # Linear interpolation with slight curve
        ratio = (length - self.USERNAME_LENGTH_MIN) / (
            self.USERNAME_LENGTH_FULL - self.USERNAME_LENGTH_MIN
        )
        return ratio ** 0.7

    def _calculate_composite_confidence(
        self, signals: PairSignals
    ) -> tuple[float, list[str]]:
        """
        Calculate combined confidence score from all collected signals.

        Uses additive boosts for positive signals and multiplicative penalties
        for negative indicators. Multiple signals reinforce each other.

        Args:
            signals: PairSignals containing all collected match signals

        Returns:
            Tuple of (confidence_score, list_of_reason_strings)
        """
        confidence = self.SCORE_BASE
        reasons: list[str] = []

        # === ADDITIVE BOOSTS ===

        # Username decomposition match (e.g., "peterwalker33" -> "Peter Walker")
        # Scale by username length - short usernames like "john" are less specific
        if signals.username_decomposition_match:
            length_scale = self._username_length_scale(signals.username_decomposition_length)
            scaled_score = self.SCORE_USERNAME_DECOMPOSITION * length_scale
            confidence += scaled_score
            if length_scale < 1.0:
                reasons.append(f"username matches full name ({signals.username_decomposition_length} chars)")
            else:
                reasons.append("username matches full name")

        # Longest common substring (exponential value for longer matches)
        if signals.lcs_length >= self.MIN_LCS_LENGTH:
            lcs_bonus = min(
                (signals.lcs_length - self.MIN_LCS_LENGTH + 1)
                * self.SCORE_LCS_PER_CHAR,
                self.SCORE_LCS_MAX,
            )
            confidence += lcs_bonus
            reasons.append(f"{signals.lcs_length}-char match")

        # Shared name tokens
        if signals.shared_token_count >= 2:
            confidence += self.SCORE_SHARED_TOKENS_MULTI
            reasons.append(f"{signals.shared_token_count} shared tokens")
        elif signals.shared_token_count == 1:
            confidence += self.SCORE_SHARED_TOKENS_SINGLE
            reasons.append("1 shared token")

        # Levenshtein similarity
        if signals.levenshtein_similarity > 0.85:
            confidence += self.SCORE_LEVENSHTEIN_HIGH
            reasons.append(f"very similar names ({signals.levenshtein_similarity:.0%})")
        elif signals.levenshtein_similarity > 0.75:
            confidence += self.SCORE_LEVENSHTEIN_MED
            reasons.append(f"similar names ({signals.levenshtein_similarity:.0%})")

        # Initial + lastname pattern (e.g., "danah" -> "Dana Holt")
        if signals.initial_lastname_match:
            confidence += self.SCORE_INITIAL_LASTNAME
            reasons.append("initial+lastname pattern")

        # Cross-platform username match
        if signals.cross_platform_username_match:
            confidence += self.SCORE_CROSS_PLATFORM_USERNAME
            reasons.append("same username cross-platform")

        # Nickname match (Josh/Joshua, Mike/Michael, etc.)
        # Only apply full boost if last names also match or one name is single-word
        if signals.nickname_match:
            words_a = signals.name_a.split()
            words_b = signals.name_b.split()

            # Check if last names match (for multi-word names)
            if len(words_a) >= 2 and len(words_b) >= 2:
                last_a = words_a[-1].lower()
                last_b = words_b[-1].lower()
                if (
                    last_a == last_b
                    or last_a.startswith(last_b)
                    or last_b.startswith(last_a)
                ):
                    # Last names match - full boost
                    confidence += self.SCORE_NICKNAME_MATCH
                    reasons.append("nickname match (same last name)")
                else:
                    # Different last names - reduced boost (just base, no extra)
                    # This essentially just gets them into candidate pairs
                    reasons.append("nickname match (different last names)")
            else:
                # One is single-word name - apply boost
                confidence += self.SCORE_NICKNAME_MATCH
                reasons.append("nickname match")

        # Email local part match (same email prefix, different domain)
        if signals.email_local_match:
            confidence += self.SCORE_EMAIL_LOCAL_MATCH
            reasons.append("same email local part")

        # Cleaned username match (e.g., "xxharperxx" -> "harper" matches "Harper Brook")
        # Scale by username length - short usernames like "john" are less specific
        # NOTE: Skip if username_decomposition_match already fired to avoid double-counting
        # for single-word names where both would match the same thing
        if signals.cleaned_username_match and not signals.username_decomposition_match:
            length_scale = self._username_length_scale(signals.cleaned_username_length)
            scaled_score = self.SCORE_CLEANED_USERNAME_MATCH * length_scale
            confidence += scaled_score
            if length_scale < 1.0:
                reasons.append(f"cleaned username matches first name ({signals.cleaned_username_length} chars)")
            else:
                reasons.append("cleaned username matches first name")

        # Firstname+initial match (e.g., "wyattb123" -> "wyatt b" matches "Wyatt Brown")
        if signals.firstname_initial_match:
            confidence += self.SCORE_FIRSTNAME_INITIAL_MATCH
            reasons.append("username matches firstname+initial")

        # === MULTIPLICATIVE PENALTIES ===

        # Platform overlap penalty (both contacts on same platform)
        overlapping_platforms = signals.platforms_a & signals.platforms_b
        if overlapping_platforms:
            confidence *= self.PENALTY_SAME_PLATFORM
            reasons.append(f"same platform: {', '.join(sorted(overlapping_platforms))}")

            # Extra penalty if both contacts are single-platform and share that platform
            # This suggests they're likely different people (would have been merged otherwise)
            if len(signals.platforms_a) <= 1 and len(signals.platforms_b) <= 1:
                confidence *= self.PENALTY_BOTH_SINGLE_PLATFORM
                reasons.append("both single-platform contacts")

        # Single token penalty when both names are multi-word
        # Skip this penalty if nickname match covers the first name difference
        nickname_covers_first = signals.nickname_match and "same last name" in " ".join(
            reasons
        )

        if (
            signals.shared_token_count == 1
            and signals.name_a_word_count >= 2
            and signals.name_b_word_count >= 2
            and not nickname_covers_first
        ):
            # Check if only first or only last name matches
            words_a = [w.lower() for w in signals.name_a.split() if len(w) >= 2]
            words_b = [w.lower() for w in signals.name_b.split() if len(w) >= 2]

            if words_a and words_b:
                shared_words = set(words_a) & set(words_b)
                if len(shared_words) == 1:
                    shared_word = next(iter(shared_words))
                    # Check if it's only first name or only last name
                    if shared_word == words_a[0] and shared_word == words_b[0]:
                        confidence *= self.PENALTY_FIRST_NAME_ONLY
                        reasons.append("only first name matches")
                    elif shared_word == words_a[-1] and shared_word == words_b[-1]:
                        confidence *= self.PENALTY_LAST_NAME_ONLY
                        reasons.append("only last name matches")

        # Last initial mismatch penalty
        # e.g., "Owen O" vs "Owen Sutter" - first names match but "O" != "S"
        words_a = signals.name_a.split()
        words_b = signals.name_b.split()

        if len(words_a) == 2 and len(words_b) == 2:
            # Check if one has a single-letter last "name" (initial)
            last_a = words_a[-1].rstrip(".")
            last_b = words_b[-1].rstrip(".")
            first_a = words_a[0].lower()
            first_b = words_b[0].lower()

            # One is initial (1 char), other is full name (3+ chars)
            a_is_initial = len(last_a) == 1 and last_a.isalpha()
            b_is_initial = len(last_b) == 1 and last_b.isalpha()
            a_is_full = len(last_a) >= 3
            b_is_full = len(last_b) >= 3

            if a_is_initial and b_is_full and first_a == first_b:
                # "Owen O" vs "Owen Sutter" - check if initial matches
                if not last_b.lower().startswith(last_a.lower()):
                    confidence *= self.PENALTY_INITIAL_MISMATCH
                    reasons.append(f"initial '{last_a}' doesn't match '{last_b}'")
            elif b_is_initial and a_is_full and first_a == first_b:
                # "Owen Sutter" vs "Owen O" - check if initial matches
                if not last_a.lower().startswith(last_b.lower()):
                    confidence *= self.PENALTY_INITIAL_MISMATCH
                    reasons.append(f"initial '{last_b}' doesn't match '{last_a}'")

        # Name position mismatch penalty
        # e.g., "Oliver Bennett" vs "Lucas Oliver" - "Oliver" is first in one, last in other
        if signals.shared_token_count == 1:
            words_a = [w.lower() for w in signals.name_a.split() if len(w) >= 3]
            words_b = [w.lower() for w in signals.name_b.split() if len(w) >= 3]

            if len(words_a) >= 2 and len(words_b) >= 2:
                # Find the shared token
                shared = set(words_a) & set(words_b)
                if len(shared) == 1:
                    shared_token = next(iter(shared))
                    # Check positions
                    pos_a = (
                        words_a.index(shared_token) if shared_token in words_a else -1
                    )
                    pos_b = (
                        words_b.index(shared_token) if shared_token in words_b else -1
                    )

                    # First name in one (pos 0), last name in other (pos -1)
                    a_is_first = pos_a == 0
                    a_is_last = pos_a == len(words_a) - 1
                    b_is_first = pos_b == 0
                    b_is_last = pos_b == len(words_b) - 1

                    if (a_is_first and b_is_last) or (a_is_last and b_is_first):
                        confidence *= self.PENALTY_NAME_POSITION_MISMATCH
                        reasons.append(f"'{shared_token}' is first/last name mismatch")

        # Username last name mismatch penalty
        # e.g., "chris.vale91" (decomposes to "Chris Vale") vs "Chris Porter"
        # The username suggests a specific last name that doesn't match
        # NOTE: Skip this penalty if username_decomposition_match is True,
        # because we've already confirmed the username matches the full name
        words_a = signals.name_a.split()
        words_b = signals.name_b.split()
        last_a = words_a[-1].lower() if len(words_a) >= 2 else ""
        last_b = words_b[-1].lower() if len(words_b) >= 2 else ""

        if not signals.username_decomposition_match:
            # Check if username A has a last name that doesn't match contact B's last name
            if signals.username_lastname_a and last_b and len(last_b) >= 3:
                if (
                    signals.username_lastname_a != last_b
                    and not last_b.startswith(signals.username_lastname_a)
                    and not signals.username_lastname_a.startswith(last_b)
                ):
                    confidence *= self.PENALTY_USERNAME_LASTNAME_MISMATCH
                    reasons.append(
                        f"username implies '{signals.username_lastname_a}' not '{last_b}'"
                    )

            # Check if username B has a last name that doesn't match contact A's last name
            if signals.username_lastname_b and last_a and len(last_a) >= 3:
                if (
                    signals.username_lastname_b != last_a
                    and not last_a.startswith(signals.username_lastname_b)
                    and not signals.username_lastname_b.startswith(last_a)
                ):
                    confidence *= self.PENALTY_USERNAME_LASTNAME_MISMATCH
                    reasons.append(
                        f"username implies '{signals.username_lastname_b}' not '{last_a}'"
                    )

        # LCS first-name-only penalty
        # If the LCS is just the first name and last names are different, remove LCS boost
        if signals.lcs_length >= self.MIN_LCS_LENGTH and signals.lcs_string:
            first_a = words_a[0].lower() if words_a else ""
            first_b = words_b[0].lower() if words_b else ""
            lcs_lower = signals.lcs_string.lower()

            # Check if LCS is essentially just the first name
            lcs_is_first_name = (
                len(words_a) >= 2
                and len(words_b) >= 2
                and first_a == first_b
                and (
                    lcs_lower == first_a
                    or first_a.startswith(lcs_lower)
                    or lcs_lower.startswith(first_a)
                )
                and last_a != last_b
                and len(last_a) >= 3
                and len(last_b) >= 3
            )

            if lcs_is_first_name:
                # Remove the LCS boost we added earlier
                lcs_bonus = min(
                    (signals.lcs_length - self.MIN_LCS_LENGTH + 1)
                    * self.SCORE_LCS_PER_CHAR,
                    self.SCORE_LCS_MAX,
                )
                confidence -= lcs_bonus
                # Remove the LCS reason
                reasons = [r for r in reasons if "char match" not in r]
                reasons.append(f"LCS '{signals.lcs_string}' is just first name")

        # Cap at 0.95 (below definitive threshold)
        confidence = min(confidence, 0.95)

        return confidence, reasons

    def _load_contact_data(self) -> list[ContactData]:
        """
        Load all contacts and pre-compute matching data.

        Returns:
            List of ContactData with pre-computed tokens, normalized names, etc.
        """
        contact_data_list = []

        with get_connection() as conn:
            # Load all non-me contacts with display names
            contacts = conn.execute(
                """
                SELECT id, display_name, collapsed_name
                FROM contacts
                WHERE display_name IS NOT NULL
                AND display_name != ''
                AND is_me = FALSE
                """
            ).fetchall()

            # Load all identities for platform/username info
            identities = conn.execute(
                """
                SELECT contact_id, platform, identity_type, identity_value
                FROM contact_identities
                """
            ).fetchall()

            # Build identity lookup by contact_id
            identity_by_contact: dict[str, list[tuple]] = {}
            for ident in identities:
                cid = ident["contact_id"]
                if cid not in identity_by_contact:
                    identity_by_contact[cid] = []
                identity_by_contact[cid].append(
                    (ident["platform"], ident["identity_type"], ident["identity_value"])
                )

        # Process each contact
        for contact in contacts:
            display_name = contact["display_name"]

            # Skip placeholders and non-names
            if self._is_placeholder_contact(display_name):
                continue
            if self._is_phone_number(display_name) or self._is_email_address(
                display_name
            ):
                continue

            contact_id = contact["id"]

            # Normalized name for LCS matching
            normalized_name = self._normalize_for_substring(display_name)

            # Extract tokens
            tokens = self._extract_tokens(display_name)

            # Word count
            words = [w for w in re.split(r"[\s\-_.,;:!?\'\"()]+", display_name) if w]
            word_count = len(words)

            # Platform, username, and email info
            platforms = set()
            usernames = []
            email_local_parts = set()

            contact_identities = identity_by_contact.get(contact_id, [])
            for platform, identity_type, identity_value in contact_identities:
                platforms.add(platform)
                if identity_type == "username" and identity_value:
                    usernames.append(identity_value)
                elif (
                    identity_type == "email"
                    and identity_value
                    and "@" in identity_value
                ):
                    # Extract local part (before @) for matching
                    local_part = identity_value.split("@")[0].lower()
                    if len(local_part) >= 3:
                        email_local_parts.add(local_part)

            # Generate initial+lastname patterns (e.g., "jdoe" from "John Doe")
            initial_patterns = set()
            first_name = words[0].lower() if words else ""
            last_initial = ""
            if len(words) >= 2:
                last_name = words[-1]
                initial_patterns = self._generate_initial_patterns(words[0], last_name)
                last_initial = last_name[0].lower() if last_name else ""

            # Generate cleaned usernames (with decorators stripped)
            cleaned_usernames = set()
            for username in usernames:
                cleaned = self._strip_username_decorators(username)
                if len(cleaned) >= 3:  # Only keep if meaningful
                    cleaned_usernames.add(cleaned)

            # Parse usernames as firstname+initial patterns
            username_firstname_initials = set()
            for username in usernames:
                parsed = self._parse_firstname_initial(username)
                if parsed:
                    username_firstname_initials.add(parsed)

            contact_data_list.append(
                ContactData(
                    contact_id=contact_id,
                    display_name=display_name,
                    normalized_name=normalized_name,
                    tokens=tokens,
                    word_count=word_count,
                    platforms=platforms,
                    usernames=usernames,
                    initial_patterns=initial_patterns,
                    email_local_parts=email_local_parts,
                    first_name=first_name,
                    cleaned_usernames=cleaned_usernames,
                    username_firstname_initials=username_firstname_initials,
                    last_initial=last_initial,
                    collapsed_name=contact["collapsed_name"] or "",
                )
            )

        return contact_data_list

    def _generate_candidate_pairs(
        self, contact_data_list: list[ContactData]
    ) -> Iterator[tuple[ContactData, ContactData]]:
        """
        Generate candidate pairs for scoring using blocking.

        Uses blocking to avoid O(n^2) comparisons: only pairs that share
        at least one token OR have similar normalized prefixes are generated.

        Args:
            contact_data_list: List of pre-computed ContactData

        Yields:
            Tuples of (ContactData_A, ContactData_B) for pairs worth comparing
        """
        # Build token index for blocking
        token_to_contacts: dict[str, list[int]] = {}
        for idx, cd in enumerate(contact_data_list):
            for token in cd.tokens:
                if token not in token_to_contacts:
                    token_to_contacts[token] = []
                token_to_contacts[token].append(idx)

            # Also index by username tokens
            for username in cd.usernames:
                username_tokens = self._extract_tokens(username)
                for token in username_tokens:
                    if token not in token_to_contacts:
                        token_to_contacts[token] = []
                    token_to_contacts[token].append(idx)

            # Index by initial patterns
            for pattern in cd.initial_patterns:
                if pattern not in token_to_contacts:
                    token_to_contacts[pattern] = []
                token_to_contacts[pattern].append(idx)

            # Index by cleaned usernames (for decorator-stripped matching)
            for cleaned in cd.cleaned_usernames:
                if cleaned not in token_to_contacts:
                    token_to_contacts[cleaned] = []
                token_to_contacts[cleaned].append(idx)

            # Index by first name (for cleaned username -> first name matching)
            if cd.first_name and len(cd.first_name) >= 3:
                if cd.first_name not in token_to_contacts:
                    token_to_contacts[cd.first_name] = []
                token_to_contacts[cd.first_name].append(idx)

            # Index by firstname+initial patterns from usernames
            for firstname, initial in cd.username_firstname_initials:
                # Create a key like "wyatt_b" for blocking
                fi_key = f"{firstname}_{initial}"
                if fi_key not in token_to_contacts:
                    token_to_contacts[fi_key] = []
                token_to_contacts[fi_key].append(idx)

            # Also create blocking keys for contacts that could match firstname+initial
            # e.g., "Wyatt Brown" should be indexed as "wyatt_b"
            if cd.first_name and cd.last_initial:
                fi_key = f"{cd.first_name}_{cd.last_initial}"
                if fi_key not in token_to_contacts:
                    token_to_contacts[fi_key] = []
                token_to_contacts[fi_key].append(idx)

        # Build prefix index for LCS-style matching (first 4 chars of normalized name)
        prefix_to_contacts: dict[str, list[int]] = {}
        for idx, cd in enumerate(contact_data_list):
            if len(cd.normalized_name) >= 4:
                prefix = cd.normalized_name[:4]
                if prefix not in prefix_to_contacts:
                    prefix_to_contacts[prefix] = []
                prefix_to_contacts[prefix].append(idx)

        # Build email local part index for matching same email across domains
        email_to_contacts: dict[str, list[int]] = {}
        for idx, cd in enumerate(contact_data_list):
            for local_part in cd.email_local_parts:
                if local_part not in email_to_contacts:
                    email_to_contacts[local_part] = []
                email_to_contacts[local_part].append(idx)

        # Track seen pairs to avoid duplicates
        seen_pairs: set[tuple[int, int]] = set()

        # Generate pairs from token blocking
        for token, indices in token_to_contacts.items():
            # Deduplicate indices (same contact can appear multiple times)
            unique_indices = sorted(set(indices))
            if len(unique_indices) > 100:
                # Skip very common tokens to avoid explosion
                continue

            for i, idx_a in enumerate(unique_indices):
                for idx_b in unique_indices[i + 1 :]:
                    # Skip self-pairs (should not happen after dedup, but be safe)
                    if idx_a == idx_b:
                        continue
                    pair_key = (
                        idx_a,
                        idx_b,
                    )  # Already sorted since unique_indices is sorted
                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        yield contact_data_list[idx_a], contact_data_list[idx_b]

        # Generate pairs from prefix blocking (for LCS matching)
        for prefix, indices in prefix_to_contacts.items():
            unique_indices = sorted(set(indices))
            if len(unique_indices) > 50:
                continue

            for i, idx_a in enumerate(unique_indices):
                for idx_b in unique_indices[i + 1 :]:
                    if idx_a == idx_b:
                        continue
                    pair_key = (idx_a, idx_b)
                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        yield contact_data_list[idx_a], contact_data_list[idx_b]

        # Generate pairs from email local part blocking
        for local_part, indices in email_to_contacts.items():
            unique_indices = sorted(set(indices))
            if len(unique_indices) > 20:
                continue

            for i, idx_a in enumerate(unique_indices):
                for idx_b in unique_indices[i + 1 :]:
                    if idx_a == idx_b:
                        continue
                    pair_key = (min(idx_a, idx_b), max(idx_a, idx_b))
                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        yield contact_data_list[idx_a], contact_data_list[idx_b]

    def _collect_signals(
        self, contact_a: ContactData, contact_b: ContactData
    ) -> PairSignals:
        """
        Collect all matching signals for a contact pair.

        Checks all signal types (username decomposition, LCS, tokens,
        Levenshtein, etc.) and returns a PairSignals object.

        Args:
            contact_a: Pre-computed data for first contact
            contact_b: Pre-computed data for second contact

        Returns:
            PairSignals with all collected signal values
        """
        signals = PairSignals(
            contact_a_id=contact_a.contact_id,
            contact_b_id=contact_b.contact_id,
            name_a=contact_a.display_name,
            name_b=contact_b.display_name,
            platforms_a=contact_a.platforms,
            platforms_b=contact_b.platforms,
            name_a_word_count=contact_a.word_count,
            name_b_word_count=contact_b.word_count,
        )

        # === Check username decomposition match ===
        # Does contact A's username match contact B's full name (or vice versa)?
        name_a_collapsed = self.normalizer.collapse_for_matching(contact_a.display_name)
        name_b_collapsed = self.normalizer.collapse_for_matching(contact_b.display_name)

        for username in contact_a.usernames:
            # Try both raw collapsed and cleaned (numbers stripped) versions
            clean_username = self.normalizer.collapse_for_matching(username)
            cleaned_username = self._strip_username_decorators(username)
            if name_b_collapsed:
                if clean_username == name_b_collapsed:
                    signals.username_decomposition_match = True
                    signals.username_decomposition_length = len(clean_username)
                    break
                elif cleaned_username == name_b_collapsed:
                    signals.username_decomposition_match = True
                    signals.username_decomposition_length = len(cleaned_username)
                    break

        if not signals.username_decomposition_match:
            for username in contact_b.usernames:
                clean_username = self.normalizer.collapse_for_matching(username)
                cleaned_username = self._strip_username_decorators(username)
                if name_a_collapsed:
                    if clean_username == name_a_collapsed:
                        signals.username_decomposition_match = True
                        signals.username_decomposition_length = len(clean_username)
                        break
                    elif cleaned_username == name_a_collapsed:
                        signals.username_decomposition_match = True
                        signals.username_decomposition_length = len(cleaned_username)
                        break

        # === Check longest common substring ===
        if contact_a.normalized_name and contact_b.normalized_name:
            lcs_str, lcs_len = self._longest_common_substring(
                contact_a.normalized_name, contact_b.normalized_name
            )
            signals.lcs_length = lcs_len
            signals.lcs_string = lcs_str

        # === Extract last names from usernames (for mismatch detection) ===
        # Try to decompose usernames like "chris.vale91" into potential last names
        for username in contact_a.usernames:
            decomposed = self._decompose_username(username)
            if decomposed:
                # Take the first valid decomposition's last name
                signals.username_lastname_a = decomposed[0][1].lower()
                break

        for username in contact_b.usernames:
            decomposed = self._decompose_username(username)
            if decomposed:
                signals.username_lastname_b = decomposed[0][1].lower()
                break

        # === Check shared tokens ===
        shared_tokens = contact_a.tokens & contact_b.tokens
        signals.shared_token_count = len(shared_tokens)

        # === Check Levenshtein similarity ===
        signals.levenshtein_similarity = self._name_similarity(
            contact_a.display_name, contact_b.display_name
        )

        # === Check initial+lastname pattern ===
        # Does contact A's username match one of contact B's initial patterns (or vice versa)?
        for username in contact_a.usernames:
            # Try both raw collapsed and cleaned (numbers stripped) versions
            clean_username = self.normalizer.collapse_for_matching(username)
            cleaned_username = self._strip_username_decorators(username)
            if (clean_username and clean_username in contact_b.initial_patterns) or \
               (cleaned_username and cleaned_username in contact_b.initial_patterns):
                signals.initial_lastname_match = True
                break

        if not signals.initial_lastname_match:
            for username in contact_b.usernames:
                clean_username = self.normalizer.collapse_for_matching(username)
                cleaned_username = self._strip_username_decorators(username)
                if (clean_username and clean_username in contact_a.initial_patterns) or \
                   (cleaned_username and cleaned_username in contact_a.initial_patterns):
                    signals.initial_lastname_match = True
                    break

        # === Check cross-platform username match ===
        # Same username appears on different platforms
        usernames_a_clean = {
            self.normalizer.collapse_for_matching(u) for u in contact_a.usernames
        }
        usernames_b_clean = {
            self.normalizer.collapse_for_matching(u) for u in contact_b.usernames
        }
        common_usernames = usernames_a_clean & usernames_b_clean
        if common_usernames and contact_a.platforms != contact_b.platforms:
            signals.cross_platform_username_match = True

        # === Check nickname match ===
        # First names are known nickname pairs (Josh/Joshua, Mike/Michael, etc.)
        if contact_a.first_name and contact_b.first_name:
            first_a = contact_a.first_name.lower()
            first_b = contact_b.first_name.lower()

            # Check if they're nickname pairs (in either direction)
            if first_a != first_b:
                # Check a -> b direction
                if first_a in self.NICKNAME_PAIRS:
                    if self.NICKNAME_PAIRS[first_a] == first_b:
                        signals.nickname_match = True
                # Check b -> a direction
                if first_b in self.NICKNAME_PAIRS:
                    if self.NICKNAME_PAIRS[first_b] == first_a:
                        signals.nickname_match = True
                # Check if both map to same canonical name
                canonical_a = self.NICKNAME_PAIRS.get(first_a, first_a)
                canonical_b = self.NICKNAME_PAIRS.get(first_b, first_b)
                if canonical_a == canonical_b:
                    signals.nickname_match = True

        # === Check email local part match ===
        # Same email local part (before @) on different domains
        common_email_locals = contact_a.email_local_parts & contact_b.email_local_parts
        if common_email_locals:
            signals.email_local_match = True

        # === Check cleaned username match ===
        # Does a cleaned username from contact A match contact B's first name?
        # e.g., "xxharperxx" (cleaned: "harper") matches "Harper Brook"
        if contact_b.first_name and len(contact_b.first_name) >= 3:
            for cleaned in contact_a.cleaned_usernames:
                if cleaned == contact_b.first_name:
                    signals.cleaned_username_match = True
                    signals.cleaned_username_length = len(cleaned)
                    break

        if not signals.cleaned_username_match:
            if contact_a.first_name and len(contact_a.first_name) >= 3:
                for cleaned in contact_b.cleaned_usernames:
                    if cleaned == contact_a.first_name:
                        signals.cleaned_username_match = True
                        signals.cleaned_username_length = len(cleaned)
                        break

        # === Check firstname+initial match ===
        # Does a username from contact A parse as firstname+initial that matches contact B?
        # e.g., "wyattb123" parses as ("wyatt", "b"), matches "Wyatt Brown"
        if contact_b.first_name and contact_b.last_initial:
            target_pattern = (contact_b.first_name, contact_b.last_initial)
            if target_pattern in contact_a.username_firstname_initials:
                signals.firstname_initial_match = True

        if not signals.firstname_initial_match:
            if contact_a.first_name and contact_a.last_initial:
                target_pattern = (contact_a.first_name, contact_a.last_initial)
                if target_pattern in contact_b.username_firstname_initials:
                    signals.firstname_initial_match = True

        return signals

    def _is_placeholder_contact(self, display_name: Optional[str]) -> bool:
        """
        Check if a contact name is a placeholder that should be excluded from matching.

        Args:
            display_name: The contact's display name

        Returns:
            True if this is a placeholder contact
        """
        if not display_name or not display_name.strip():
            return True

        name = display_name.strip()

        # Check against placeholder patterns
        for pattern in PLACEHOLDER_PATTERNS:
            if pattern.match(name):
                return True

        return False

    def _is_phone_number(self, display_name: Optional[str]) -> bool:
        """
        Check if a display name looks like a phone number.

        Phone numbers should not be matched by name similarity since
        a single digit difference means completely different people.

        Args:
            display_name: The contact's display name

        Returns:
            True if the name looks like a phone number
        """
        if not display_name:
            return False

        name = display_name.strip()
        return bool(PHONE_NUMBER_PATTERN.match(name))

    def _is_email_address(self, display_name: Optional[str]) -> bool:
        """
        Check if a display name looks like an email address.

        Email addresses should not be matched by name similarity since
        similar emails (e.g., 'pixelmatic' vs 'pixelmatrix') are different people.

        Args:
            display_name: The contact's display name

        Returns:
            True if the name looks like an email address
        """
        if not display_name:
            return False

        name = display_name.strip()
        return bool(EMAIL_PATTERN.match(name))

    def find_definitive_match(
        self,
        identity_value: str,
        identity_type: IdentityType,
        exclude_contact_id: Optional[str] = None,
    ) -> MatchResult:
        """
        Find a definitive (auto-merge) match for an identity.

        Only phone and email are definitive matches.

        Args:
            identity_value: Normalized identity value
            identity_type: Type of identity
            exclude_contact_id: Don't match this contact (for merge preview)

        Returns:
            MatchResult with contact_id if found
        """
        # Only phone and email are definitive
        if identity_type not in (IdentityType.PHONE, IdentityType.EMAIL):
            return MatchResult(
                contact_id=None,
                is_definitive=False,
                confidence=0.0,
                reason="Username matches are not definitive",
            )

        # Search for existing identity with same normalized value
        with get_connection() as conn:
            query = """
                SELECT ci.contact_id, c.display_name
                FROM contact_identities ci
                JOIN contacts c ON c.id = ci.contact_id
                WHERE ci.identity_type = ? AND ci.identity_value = ?
            """
            params: list = [identity_type.value, identity_value]

            if exclude_contact_id:
                query += " AND ci.contact_id != ?"
                params.append(exclude_contact_id)

            query += " LIMIT 1"

            row = conn.execute(query, params).fetchone()

            if row:
                return MatchResult(
                    contact_id=row["contact_id"],
                    is_definitive=True,
                    confidence=1.0,
                    reason=f"Same {identity_type.value}: {identity_value}",
                )

        return MatchResult(
            contact_id=None,
            is_definitive=False,
            confidence=0.0,
            reason="No definitive match found",
        )

    def _find_exact_matches(self) -> list[SuggestedMatchCandidate]:
        """
        Find contacts with exact matching identities that should have been auto-merged.

        These are 100% confidence matches for:
        - Same phone number on different contacts
        - Same email on different contacts
        - Same username on different contacts
        - Exact same display name (case-insensitive, whitespace-normalized)

        Returns:
            List of exact match suggestions with 100% confidence
        """
        suggestions = []

        with get_connection() as conn:
            # Find duplicate phone numbers across different contacts
            phone_dupes = conn.execute(
                """
                SELECT 
                    ci1.contact_id as contact_a,
                    ci2.contact_id as contact_b,
                    ci1.identity_value as value,
                    c1.display_name as name_a,
                    c2.display_name as name_b
                FROM contact_identities ci1
                JOIN contact_identities ci2 
                    ON ci1.identity_value = ci2.identity_value
                    AND ci1.identity_type = 'phone'
                    AND ci2.identity_type = 'phone'
                    AND ci1.contact_id < ci2.contact_id
                JOIN contacts c1 ON c1.id = ci1.contact_id
                JOIN contacts c2 ON c2.id = ci2.contact_id
                WHERE ci1.contact_id != ci2.contact_id
                AND c1.is_me = FALSE AND c2.is_me = FALSE
            """
            ).fetchall()

            for row in phone_dupes:
                if not self._is_placeholder_contact(
                    row["name_a"]
                ) and not self._is_placeholder_contact(row["name_b"]):
                    suggestions.append(
                        SuggestedMatchCandidate(
                            contact_a_id=row["contact_a"],
                            contact_b_id=row["contact_b"],
                            confidence=1.0,
                            reason=f"Exact match: phone {row['value']}",
                        )
                    )

            # Find duplicate emails across different contacts
            email_dupes = conn.execute(
                """
                SELECT 
                    ci1.contact_id as contact_a,
                    ci2.contact_id as contact_b,
                    ci1.identity_value as value,
                    c1.display_name as name_a,
                    c2.display_name as name_b
                FROM contact_identities ci1
                JOIN contact_identities ci2 
                    ON ci1.identity_value = ci2.identity_value
                    AND ci1.identity_type = 'email'
                    AND ci2.identity_type = 'email'
                    AND ci1.contact_id < ci2.contact_id
                JOIN contacts c1 ON c1.id = ci1.contact_id
                JOIN contacts c2 ON c2.id = ci2.contact_id
                WHERE ci1.contact_id != ci2.contact_id
                AND c1.is_me = FALSE AND c2.is_me = FALSE
            """
            ).fetchall()

            for row in email_dupes:
                if not self._is_placeholder_contact(
                    row["name_a"]
                ) and not self._is_placeholder_contact(row["name_b"]):
                    suggestions.append(
                        SuggestedMatchCandidate(
                            contact_a_id=row["contact_a"],
                            contact_b_id=row["contact_b"],
                            confidence=1.0,
                            reason=f"Exact match: email {row['value']}",
                        )
                    )

            # Find duplicate usernames on same platform (different contacts)
            username_dupes = conn.execute(
                """
                SELECT 
                    ci1.contact_id as contact_a,
                    ci2.contact_id as contact_b,
                    ci1.identity_value as value,
                    ci1.platform as platform,
                    c1.display_name as name_a,
                    c2.display_name as name_b
                FROM contact_identities ci1
                JOIN contact_identities ci2 
                    ON ci1.identity_value = ci2.identity_value
                    AND ci1.identity_type = 'username'
                    AND ci2.identity_type = 'username'
                    AND ci1.platform = ci2.platform
                    AND ci1.contact_id < ci2.contact_id
                JOIN contacts c1 ON c1.id = ci1.contact_id
                JOIN contacts c2 ON c2.id = ci2.contact_id
                WHERE ci1.contact_id != ci2.contact_id
                AND c1.is_me = FALSE AND c2.is_me = FALSE
            """
            ).fetchall()

            for row in username_dupes:
                if not self._is_placeholder_contact(
                    row["name_a"]
                ) and not self._is_placeholder_contact(row["name_b"]):
                    suggestions.append(
                        SuggestedMatchCandidate(
                            contact_a_id=row["contact_a"],
                            contact_b_id=row["contact_b"],
                            confidence=1.0,
                            reason=f"Exact match: username @{row['value']} on {row['platform']}",
                        )
                    )

            # Find exact display name matches (case-insensitive, whitespace-normalized)
            name_dupes = conn.execute(
                """
                SELECT 
                    c1.id as contact_a,
                    c2.id as contact_b,
                    c1.display_name as name_a,
                    c2.display_name as name_b
                FROM contacts c1
                JOIN contacts c2 
                    ON LOWER(TRIM(c1.display_name)) = LOWER(TRIM(c2.display_name))
                    AND c1.id < c2.id
                WHERE c1.display_name IS NOT NULL 
                AND c1.display_name != ''
                AND c1.is_me = FALSE AND c2.is_me = FALSE
            """
            ).fetchall()

            for row in name_dupes:
                if not self._is_placeholder_contact(
                    row["name_a"]
                ) and not self._is_placeholder_contact(row["name_b"]):
                    suggestions.append(
                        SuggestedMatchCandidate(
                            contact_a_id=row["contact_a"],
                            contact_b_id=row["contact_b"],
                            confidence=1.0,
                            reason=f"Exact match: display name '{row['name_a']}'",
                        )
                    )

            # Find collapsed name matches (username 'maxwinter' matches display name 'Max Winter')
            # Get all contacts with their usernames and display names
            contacts_with_usernames = conn.execute(
                """
                SELECT 
                    c.id as contact_id,
                    c.display_name,
                    ci.identity_value as username
                FROM contacts c
                LEFT JOIN contact_identities ci 
                    ON ci.contact_id = c.id 
                    AND ci.identity_type = 'username'
                WHERE c.is_me = FALSE
                AND (c.display_name IS NOT NULL OR ci.identity_value IS NOT NULL)
            """
            ).fetchall()

            # Build lookup of collapsed names/usernames -> contact info
            collapsed_lookup: dict[str, list[tuple[str, str, str]]] = (
                {}
            )  # collapsed -> [(contact_id, original_name, type)]

            for row in contacts_with_usernames:
                contact_id = row["contact_id"]
                display_name = row["display_name"]
                username = row["username"]

                # Skip placeholders
                if self._is_placeholder_contact(display_name):
                    continue

                # Add display name (collapsed)
                if display_name:
                    collapsed = self.normalizer.collapse_for_matching(display_name)
                    if len(collapsed) >= 4:  # Skip very short names
                        if collapsed not in collapsed_lookup:
                            collapsed_lookup[collapsed] = []
                        collapsed_lookup[collapsed].append(
                            (contact_id, display_name, "display_name")
                        )

                # Add username (collapsed)
                if username:
                    collapsed = self.normalizer.collapse_for_matching(username)
                    if len(collapsed) >= 4:
                        if collapsed not in collapsed_lookup:
                            collapsed_lookup[collapsed] = []
                        collapsed_lookup[collapsed].append(
                            (contact_id, username, "username")
                        )

            # Find collapsed matches (different contacts with same collapsed name)
            # Only match when at least one original name is a proper multi-word name
            # This prevents false positives like "sarah~" matching "sarah^^" or "s a r a h"
            # while still catching "Max Winter" matching "maxwinter"
            seen_pairs: set[tuple[str, str]] = set()
            for collapsed, entries in collapsed_lookup.items():
                # Get unique contact IDs in this group
                contact_ids = list(set(e[0] for e in entries))
                if len(contact_ids) < 2:
                    continue

                # Check if any entry has a proper multi-word name
                # A proper multi-word name has at least 2 words where each word is 2+ chars
                # This excludes "s a r a h" (single letters) while including "Max Winter"
                def is_proper_multiword(name: str) -> bool:
                    words = name.split()
                    meaningful_words = [w for w in words if len(w) >= 2]
                    return len(meaningful_words) >= 2

                has_proper_multiword = any(is_proper_multiword(e[1]) for e in entries)

                # Skip if no proper multi-word names (just decorated usernames)
                if not has_proper_multiword:
                    continue

                # Create pairs
                for i, id_a in enumerate(contact_ids):
                    for id_b in contact_ids[i + 1 :]:
                        pair = (min(id_a, id_b), max(id_a, id_b))
                        if pair in seen_pairs:
                            continue
                        seen_pairs.add(pair)

                        # Get the original names for the reason string
                        names_a = [e[1] for e in entries if e[0] == id_a]
                        names_b = [e[1] for e in entries if e[0] == id_b]

                        suggestions.append(
                            SuggestedMatchCandidate(
                                contact_a_id=id_a,
                                contact_b_id=id_b,
                                confidence=1.0,
                                reason=f"Collapsed name match: '{names_a[0]}' = '{names_b[0]}'",
                            )
                        )

        return suggestions

    def _extract_tokens(self, name: str) -> set[str]:
        """
        Extract significant tokens from a name for matching.

        Args:
            name: Display name to tokenize

        Returns:
            Set of normalized tokens (lowercase, min length, no stopwords)
        """
        if not name:
            return set()

        # Split on whitespace and punctuation
        raw_tokens = re.split(r"[\s\-_.,;:!?\'\"()]+", name.lower())

        tokens = set()
        for token in raw_tokens:
            # Skip short tokens
            if len(token) < self.MIN_TOKEN_LENGTH:
                continue

            # Skip stopwords
            if token in STOPWORDS:
                continue

            # Skip pure numbers
            if token.isdigit():
                continue

            tokens.add(token)

        return tokens

    def _decompose_username(self, username: str) -> list[tuple[str, str]]:
        """
        Try to split a username into first+last name combinations.

        For usernames like 'emilybrook' or 'oliverfox', try splitting at
        various positions to find potential first+last name pairs.

        Args:
            username: The username to decompose

        Returns:
            List of (first, last) tuples that could be valid name splits
        """
        # Normalize: lowercase, remove non-alpha characters
        clean = "".join(c for c in username.lower() if c.isalpha())

        if len(clean) < 6:  # Need at least 3 chars for each part
            return []

        candidates = []
        # Try splits at each position (min 3 chars each part)
        for i in range(3, len(clean) - 2):
            first = clean[:i]
            last = clean[i:]
            # Both parts should be alphabetic (already guaranteed) and reasonable length
            if len(first) >= 3 and len(last) >= 3:
                candidates.append((first, last))

        return candidates

    def _generate_initial_patterns(self, first_name: str, last_name: str) -> set[str]:
        """
        Generate common username patterns from first and last name.

        Patterns generated:
        - flast: first initial + last name (e.g., "jsmith")
        - firstl: first name + last initial (e.g., "johns")
        - lastf: last name + first initial (e.g., "smithj")
        - first.last, first_last, first-last (common separators)

        Args:
            first_name: First name (e.g., "John")
            last_name: Last name (e.g., "Smith")

        Returns:
            Set of lowercase pattern strings
        """
        first = first_name.lower().strip()
        last = last_name.lower().strip()

        if not first or not last:
            return set()

        patterns = set()

        # flast: first initial + last name (e.g., "jsmith", "danah")
        patterns.add(first[0] + last)

        # firstl: first name + last initial (e.g., "johnd")
        patterns.add(first + last[0])

        # lastf: last name + first initial (e.g., "smithj")
        patterns.add(last + first[0])

        # Common separator patterns
        for sep in [".", "_", "-"]:
            patterns.add(first + sep + last)
            patterns.add(last + sep + first)
            patterns.add(first[0] + sep + last)
            patterns.add(first + sep + last[0])

        return patterns

    def _strip_username_decorators(self, username: str) -> str:
        """
        Strip common decorators from a username to extract the core name.

        Handles patterns like:
        - "xxharperxx" -> "harper"
        - "wyattb123" -> "wyattb"
        - "mendozaa" -> "mendoza"
        - "_username_" -> "username"

        Args:
            username: The raw username

        Returns:
            Cleaned username with decorators removed
        """
        if not username:
            return ""

        # Normalize to lowercase
        cleaned = username.lower().strip()

        # Apply each pattern in order
        for pattern, replacement in USERNAME_DECORATOR_PATTERNS:
            cleaned = pattern.sub(replacement, cleaned)

        # Remove any remaining non-alpha characters for matching
        cleaned = "".join(c for c in cleaned if c.isalpha())

        return cleaned

    def _parse_firstname_initial(self, username: str) -> Optional[tuple[str, str]]:
        """
        Try to parse a username as firstname + last initial.

        Handles patterns like:
        - "wyattb" -> ("wyatt", "b")
        - "wyattb123" -> ("wyatt", "b") (after stripping numbers)
        - "jasminev" -> ("jasmine", "v")

        Args:
            username: The username to parse

        Returns:
            Tuple of (firstname, initial) if pattern matches, None otherwise
        """
        if not username:
            return None

        # First strip decorators (especially trailing numbers)
        cleaned = self._strip_username_decorators(username)

        if len(cleaned) < 5:  # Need at least 4-char name + 1 initial
            return None

        # Try to match firstname + single initial pattern
        match = FIRSTNAME_INITIAL_PATTERN.match(cleaned)
        if match:
            firstname = match.group(1).lower()
            initial = match.group(2).lower()
            return (firstname, initial)

        return None

    def _normalize_for_substring(self, name: str) -> str:
        """Normalize a name for substring matching: lowercase, alpha only."""
        return "".join(c.lower() for c in name if c.isalpha())

    def _longest_common_substring(self, s1: str, s2: str) -> tuple[str, int]:
        """
        Find the longest common substring between two strings.

        Args:
            s1: First string
            s2: Second string

        Returns:
            Tuple of (longest_common_substring, length)
        """
        if not s1 or not s2:
            return "", 0

        # Dynamic programming approach
        m, n = len(s1), len(s2)
        # dp[i][j] = length of LCS ending at s1[i-1] and s2[j-1]
        dp = [[0] * (n + 1) for _ in range(m + 1)]
        max_len = 0
        end_pos = 0

        for i in range(1, m + 1):
            for j in range(1, n + 1):
                if s1[i - 1] == s2[j - 1]:
                    dp[i][j] = dp[i - 1][j - 1] + 1
                    if dp[i][j] > max_len:
                        max_len = dp[i][j]
                        end_pos = i

        lcs = s1[end_pos - max_len : end_pos] if max_len > 0 else ""
        return lcs, max_len

    def generate_suggestions(
        self,
        limit: int = 100,
        auto_merge_exact: bool = True,
        triggered_by: str = "user",
    ) -> list[SuggestedMatchCandidate]:
        """
        Generate suggested contact matches for user review using composite scoring.

        Uses a unified scoring approach where multiple signals are combined:
        - Additive boosts for positive signals (username match, LCS, tokens, etc.)
        - Multiplicative penalties for negative indicators (same platform, etc.)

        Args:
            limit: Maximum number of suggestions to return
            auto_merge_exact: If True, automatically merge 100% confidence matches
            triggered_by: Who the merges are attributed to, "user" or "import"
                            instead of returning them as suggestions

        Returns:
            List of suggested matches above confidence threshold (excludes auto-merged)
        """
        suggestions: list[SuggestedMatchCandidate] = []

        # 1. Handle exact matches separately (definitive matches)
        exact_matches = self._find_exact_matches()
        if auto_merge_exact and exact_matches:
            certain, uncertain = self._split_by_certainty(exact_matches)
            auto_merged = self._auto_merge_exact_matches(certain, triggered_by)
            logger.info("Auto-merged %d exact match pairs", auto_merged)
            suggestions.extend(uncertain)
        else:
            suggestions.extend(exact_matches)

        # 2. Load and pre-compute contact data
        contact_data_list = self._load_contact_data()
        logger.info("Loaded %d contacts for composite scoring", len(contact_data_list))

        # 3. Generate candidate pairs and score each one
        pair_count = 0
        for contact_a, contact_b in self._generate_candidate_pairs(contact_data_list):
            pair_count += 1

            # Collect all signals for this pair
            signals = self._collect_signals(contact_a, contact_b)

            # Calculate composite confidence
            confidence, reasons = self._calculate_composite_confidence(signals)

            # Only keep suggestions above threshold
            if confidence >= self.SUGGESTION_THRESHOLD:
                suggestions.append(
                    SuggestedMatchCandidate(
                        contact_a_id=signals.contact_a_id,
                        contact_b_id=signals.contact_b_id,
                        confidence=confidence,
                        reason="; ".join(reasons) if reasons else "matched",
                    )
                )

        logger.info(
            "Evaluated %d candidate pairs, found %d suggestions",
            pair_count,
            (
                len(suggestions) - len(exact_matches)
                if not auto_merge_exact
                else len(suggestions)
            ),
        )

        # Contacts with messages first, so that the limit drops empty ones
        with get_connection() as conn:
            with_messages = {
                row["id"]
                for row in conn.execute("SELECT id FROM contacts WHERE message_count > 0")
            }
        suggestions.sort(
            key=lambda s: (
                (s.contact_a_id in with_messages) + (s.contact_b_id in with_messages),
                s.confidence,
            ),
            reverse=True,
        )

        return suggestions[:limit]

    def _split_by_certainty(
        self, exact_matches: list[SuggestedMatchCandidate]
    ) -> tuple[list[SuggestedMatchCandidate], list[SuggestedMatchCandidate]]:
        """
        Separate matches to merge right away from those the user should decide.

        A shared first name ("Sarah") can be two people, so it is only suggested.
        Pairs that the user rejected or split apart are left out entirely.
        """
        with get_connection() as conn:
            rejected = {
                frozenset((row["contact_a_id"], row["contact_b_id"]))
                for row in conn.execute(
                    """SELECT contact_a_id, contact_b_id FROM suggested_matches
                       WHERE status = 'rejected'"""
                )
            }
            names = {
                row["id"]: row["display_name"] or ""
                for row in conn.execute("SELECT id, display_name FROM contacts")
            }

        certain = []
        uncertain = []
        for match in exact_matches:
            if frozenset((match.contact_a_id, match.contact_b_id)) in rejected:
                continue

            has_full_name = any(
                len([word for word in names.get(contact_id, "").split() if len(word) >= 2]) >= 2
                for contact_id in (match.contact_a_id, match.contact_b_id)
            )
            if match.reason.startswith(IDENTIFIER_MATCH_REASONS) or has_full_name:
                certain.append(match)
            else:
                uncertain.append(replace(match, confidence=NAME_ONLY_CONFIDENCE))
        return certain, uncertain

    def _auto_merge_exact_matches(
        self, exact_matches: list[SuggestedMatchCandidate], triggered_by: str
    ) -> int:
        """
        Automatically merge all 100% confidence (exact) matches.

        This is called during suggestion generation to immediately merge
        contacts that are definitively the same person (same phone, email,
        username, or exact display name).

        Args:
            exact_matches: List of 100% confidence match candidates

        Returns:
            Number of successful merges performed
        """
        from viewer.contacts.merger import (
            ContactMerger,
            MERGE_TYPE_AUTO_PHONE,
            MERGE_TYPE_AUTO_EMAIL,
            MERGE_TYPE_AUTO_NAME,
        )

        merger = ContactMerger()
        merged_count = 0
        merged_into: dict[str, str] = {}  # Merged contact -> contact that has it now

        for match in exact_matches:
            # Follow earlier merges, so that three contacts of one person all join
            source_id, target_id = match.contact_a_id, match.contact_b_id
            while source_id in merged_into:
                source_id = merged_into[source_id]
            while target_id in merged_into:
                target_id = merged_into[target_id]
            if source_id == target_id:
                continue

            # Determine merge type from reason
            if match.reason.startswith("Exact match: phone"):
                merge_type = MERGE_TYPE_AUTO_PHONE
            elif match.reason.startswith("Exact match: email"):
                merge_type = MERGE_TYPE_AUTO_EMAIL
            else:
                merge_type = MERGE_TYPE_AUTO_NAME

            try:
                # Merge contact_a into contact_b (alphabetically, target survives)
                merger.merge(
                    source_id=source_id,
                    target_id=target_id,
                    merge_type=merge_type,
                    reason=match.reason,
                    triggered_by=triggered_by,
                )
                merged_into[source_id] = target_id
                merged_count += 1
                logger.debug(
                    f"Auto-merged {source_id} into {target_id}: {match.reason}"
                )
            except Exception as e:
                logger.warning(
                    f"Failed to auto-merge {source_id} into {target_id}: {e}"
                )

        return merged_count

    def _name_similarity(self, name1: str, name2: str) -> float:
        """
        Calculate similarity between two names.

        Uses normalized Levenshtein distance.
        """
        if not name1 or not name2:
            return 0.0

        # Normalize: lowercase, remove extra whitespace
        n1 = " ".join(name1.lower().split())
        n2 = " ".join(name2.lower().split())

        if n1 == n2:
            return 1.0

        # Levenshtein distance
        distance = self._levenshtein(n1, n2)
        max_len = max(len(n1), len(n2))

        return 1.0 - (distance / max_len)

    def _levenshtein(self, s1: str, s2: str) -> int:
        """Calculate Levenshtein edit distance."""
        if len(s1) < len(s2):
            return self._levenshtein(s2, s1)

        if not s2:
            return len(s1)

        prev_row = list(range(len(s2) + 1))
        for i, c1 in enumerate(s1):
            curr_row = [i + 1]
            for j, c2 in enumerate(s2):
                insertions = prev_row[j + 1] + 1
                deletions = curr_row[j] + 1
                substitutions = prev_row[j] + (c1 != c2)
                curr_row.append(min(insertions, deletions, substitutions))
            prev_row = curr_row

        return prev_row[-1]

    def save_suggestions(self, suggestions: list[SuggestedMatchCandidate]) -> int:
        """
        Save generated suggestions to the database.

        Args:
            suggestions: List of suggestions to save

        Returns:
            Number of suggestions saved
        """
        from uuid import uuid4

        saved = 0
        with get_connection() as conn:
            for s in suggestions:
                # Check if suggestion already exists
                existing = conn.execute(
                    """SELECT id FROM suggested_matches 
                       WHERE (contact_a_id = ? AND contact_b_id = ?)
                          OR (contact_a_id = ? AND contact_b_id = ?)""",
                    (s.contact_a_id, s.contact_b_id, s.contact_b_id, s.contact_a_id),
                ).fetchone()

                if not existing:
                    conn.execute(
                        """INSERT INTO suggested_matches 
                           (id, contact_a_id, contact_b_id, confidence, reason, status, created_at)
                           VALUES (?, ?, ?, ?, ?, 'pending', datetime('now'))""",
                        (
                            str(uuid4()),
                            s.contact_a_id,
                            s.contact_b_id,
                            s.confidence,
                            s.reason,
                        ),
                    )
                    saved += 1

            conn.commit()

        logger.info(f"Saved {saved} new suggested matches")
        return saved

    def regenerate_suggestions_for_contact(self, contact_id: str) -> dict:
        """
        Regenerate suggested matches for a specific contact after a merge.

        This is called after a merge to find new potential matches for the merged
        contact, which now has combined identities from both original contacts.

        Args:
            contact_id: ID of the contact to regenerate suggestions for

        Returns:
            Dict with 'removed' (old suggestions cleared) and 'created' (new suggestions)
        """
        from uuid import uuid4

        # 1. Remove any pending suggestions involving this contact
        with get_connection() as conn:
            result = conn.execute(
                """DELETE FROM suggested_matches 
                   WHERE status = 'pending' 
                   AND (contact_a_id = ? OR contact_b_id = ?)""",
                (contact_id, contact_id),
            )
            removed = result.rowcount
            conn.commit()

        if removed > 0:
            logger.info(
                "Removed %d pending suggestions for contact %s", removed, contact_id
            )

        # 2. Load contact data for the target contact
        all_contacts = self._load_contact_data()
        target_contact = None
        other_contacts = []

        for c in all_contacts:
            if c.contact_id == contact_id:
                target_contact = c
            else:
                other_contacts.append(c)

        if not target_contact:
            logger.warning("Contact %s not found for suggestion regeneration", contact_id)
            return {"removed": removed, "created": 0}

        # 3. Build indexes from other contacts for candidate generation
        # (Similar to _generate_candidate_pairs but just for one contact)
        collapsed_names: dict[str, list[ContactData]] = {}
        first_names: dict[str, list[ContactData]] = {}
        usernames: dict[str, list[ContactData]] = {}
        cleaned_usernames: dict[str, list[ContactData]] = {}
        firstname_initials: dict[str, list[ContactData]] = {}

        for c in other_contacts:
            if c.collapsed_name:
                collapsed_names.setdefault(c.collapsed_name, []).append(c)
            if c.first_name:
                first_names.setdefault(c.first_name, []).append(c)
            for u in c.usernames:
                usernames.setdefault(u, []).append(c)
            for cu in c.cleaned_usernames:
                cleaned_usernames.setdefault(cu, []).append(c)
            for fp in c.username_firstname_initials:
                firstname_initials.setdefault(fp, []).append(c)

        # 4. Generate candidates for this contact
        candidates: set[str] = set()

        # Match by collapsed name
        if target_contact.collapsed_name:
            for match in collapsed_names.get(target_contact.collapsed_name, []):
                candidates.add(match.contact_id)

        # Match by first name
        if target_contact.first_name:
            for match in first_names.get(target_contact.first_name, []):
                candidates.add(match.contact_id)

        # Match by username
        for u in target_contact.usernames:
            for match in usernames.get(u, []):
                candidates.add(match.contact_id)

        # Match by cleaned username -> first name
        for cu in target_contact.cleaned_usernames:
            for match in first_names.get(cu, []):
                candidates.add(match.contact_id)

        # Match first name -> cleaned usernames
        if target_contact.first_name:
            for match in cleaned_usernames.get(target_contact.first_name, []):
                candidates.add(match.contact_id)

        # Match by firstname+initial patterns
        for fp in target_contact.username_firstname_initials:
            for match in firstname_initials.get(fp, []):
                candidates.add(match.contact_id)

        # 5. Score each candidate pair
        suggestions: list[SuggestedMatchCandidate] = []
        candidate_map = {c.contact_id: c for c in other_contacts}

        for candidate_id in candidates:
            candidate = candidate_map.get(candidate_id)
            if not candidate:
                continue

            signals = self._collect_signals(target_contact, candidate)
            confidence, reasons = self._calculate_composite_confidence(signals)

            if confidence >= self.SUGGESTION_THRESHOLD:
                suggestions.append(
                    SuggestedMatchCandidate(
                        contact_a_id=target_contact.contact_id,
                        contact_b_id=candidate.contact_id,
                        confidence=confidence,
                        reason="; ".join(reasons) if reasons else "matched",
                    )
                )

        # 6. Save new suggestions
        created = 0
        with get_connection() as conn:
            for s in suggestions:
                # Check if suggestion already exists (including rejected ones)
                existing = conn.execute(
                    """SELECT id, status FROM suggested_matches 
                       WHERE (contact_a_id = ? AND contact_b_id = ?)
                          OR (contact_a_id = ? AND contact_b_id = ?)""",
                    (s.contact_a_id, s.contact_b_id, s.contact_b_id, s.contact_a_id),
                ).fetchone()

                if not existing:
                    conn.execute(
                        """INSERT INTO suggested_matches 
                           (id, contact_a_id, contact_b_id, confidence, reason, status, created_at)
                           VALUES (?, ?, ?, ?, ?, 'pending', datetime('now'))""",
                        (
                            str(uuid4()),
                            s.contact_a_id,
                            s.contact_b_id,
                            s.confidence,
                            s.reason,
                        ),
                    )
                    created += 1

            conn.commit()

        logger.info(
            "Regenerated suggestions for contact %s: removed=%d, created=%d",
            contact_id, removed, created
        )
        return {"removed": removed, "created": created}
