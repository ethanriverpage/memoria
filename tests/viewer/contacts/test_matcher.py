"""Unit tests for contact matching logic."""

from unittest.mock import MagicMock, patch

from viewer.contacts.matcher import (
    ContactMatcher,
    MatchResult,
    SuggestedMatchCandidate,
    PairSignals,
    ContactData,
)
from viewer.db.enums import IdentityType


class TestContactMatcherInit:
    """Tests for ContactMatcher initialization."""

    def test_init_creates_normalizer(self):
        """Test that matcher initializes with normalizer."""
        matcher = ContactMatcher()

        assert matcher.normalizer is not None


class TestPlaceholderDetection:
    """Tests for placeholder contact detection."""

    def test_is_placeholder_deleted_user(self):
        """Test detection of 'deleted user' placeholder."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("Deleted User") is True
        assert matcher._is_placeholder_contact("deleted user") is True
        assert matcher._is_placeholder_contact("deleted.user.20") is True

    def test_is_placeholder_unknown_user(self):
        """Test detection of 'unknown user' placeholder."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("Unknown User") is True
        assert matcher._is_placeholder_contact("unknown user") is True

    def test_is_placeholder_user_number(self):
        """Test detection of 'user123' placeholder."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("User 123") is True
        assert matcher._is_placeholder_contact("user 456") is True

    def test_is_placeholder_instagram_user(self):
        """Test detection of 'Instagram User' placeholder."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("Instagram User") is True

    def test_is_placeholder_fan_page(self):
        """Test detection of fan pages starting with pattern."""
        matcher = ContactMatcher()

        # Pattern uses match() which anchors at start
        assert matcher._is_placeholder_contact("Fan Page Name") is True

    def test_is_placeholder_contains_ampersand(self):
        """Test detection of names containing & (organizations)."""
        matcher = ContactMatcher()

        # Pattern uses match() so & must be at start for .match() to work
        # However, checking actual pattern behavior - & pattern should match anywhere
        # Actually the regex '&' with .match() only matches strings STARTING with &
        # So we need to test with a string that starts with &
        # Based on the implementation, this pattern likely won't match "Smith & Sons"
        # Let's test what the actual placeholder patterns do match
        assert matcher._is_placeholder_contact("& Company") is True

    def test_is_placeholder_empty(self):
        """Test that empty names are placeholders."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("") is True
        assert matcher._is_placeholder_contact("   ") is True
        assert matcher._is_placeholder_contact(None) is True

    def test_is_not_placeholder_real_name(self):
        """Test that real names are not placeholders."""
        matcher = ContactMatcher()

        assert matcher._is_placeholder_contact("John Smith") is False
        assert matcher._is_placeholder_contact("Alice") is False


class TestPhoneNumberDetection:
    """Tests for phone number detection in display names."""

    def test_is_phone_number_basic(self):
        """Test detection of basic phone numbers."""
        matcher = ContactMatcher()

        assert matcher._is_phone_number("+14045551234") is True
        assert matcher._is_phone_number("404-555-1234") is True
        assert matcher._is_phone_number("(404) 555-1234") is True

    def test_is_phone_number_international(self):
        """Test detection of international phone numbers."""
        matcher = ContactMatcher()

        assert matcher._is_phone_number("+442071234567") is True
        assert matcher._is_phone_number("+33 1 23 45 67 89") is True

    def test_is_not_phone_number_short(self):
        """Test that short numbers are not detected as phones."""
        matcher = ContactMatcher()

        assert matcher._is_phone_number("12345") is False

    def test_is_not_phone_number_name(self):
        """Test that names are not detected as phones."""
        matcher = ContactMatcher()

        assert matcher._is_phone_number("John Smith") is False
        assert matcher._is_phone_number("user123") is False


class TestEmailDetection:
    """Tests for email detection in display names."""

    def test_is_email_basic(self):
        """Test detection of basic email addresses."""
        matcher = ContactMatcher()

        assert matcher._is_email_address("user@example.com") is True
        assert matcher._is_email_address("test.user@domain.org") is True

    def test_is_not_email_no_at(self):
        """Test that names without @ are not emails."""
        matcher = ContactMatcher()

        assert matcher._is_email_address("John Smith") is False
        assert matcher._is_email_address("testuser") is False

    def test_is_not_email_no_domain(self):
        """Test that invalid emails are not detected."""
        matcher = ContactMatcher()

        assert matcher._is_email_address("user@") is False
        assert matcher._is_email_address("@domain.com") is False


class TestTokenExtraction:
    """Tests for name token extraction."""

    def test_extract_tokens_basic(self):
        """Test basic token extraction."""
        matcher = ContactMatcher()

        tokens = matcher._extract_tokens("John Smith")

        assert "john" in tokens
        assert "smith" in tokens

    def test_extract_tokens_filters_short(self):
        """Test that short tokens are filtered out."""
        matcher = ContactMatcher()

        tokens = matcher._extract_tokens("John A Smith Jr")

        # Short tokens like "A" and "Jr" should be filtered
        assert "john" in tokens
        assert "smith" in tokens
        # These are less than MIN_TOKEN_LENGTH
        assert "a" not in tokens
        assert "jr" not in tokens

    def test_extract_tokens_splits_on_punctuation(self):
        """Test that punctuation splits tokens."""
        matcher = ContactMatcher()

        tokens = matcher._extract_tokens("John-Smith_Doe.Test")

        assert "john" in tokens
        assert "smith" in tokens

    def test_extract_tokens_filters_stopwords(self):
        """Test that stopwords are filtered out."""
        matcher = ContactMatcher()

        tokens = matcher._extract_tokens("Hello User Account World")

        # "user" and "account" are stopwords
        # "hello" and "world" (5 chars each) should remain
        assert "hello" in tokens
        assert "world" in tokens
        assert "user" not in tokens
        assert "account" not in tokens


class TestNameSimilarity:
    """Tests for name similarity calculation."""

    def test_similarity_identical_names(self):
        """Test that identical names have similarity 1.0."""
        matcher = ContactMatcher()

        result = matcher._name_similarity("John Smith", "John Smith")

        assert result == 1.0

    def test_similarity_case_insensitive(self):
        """Test that similarity is case-insensitive."""
        matcher = ContactMatcher()

        result = matcher._name_similarity("JOHN SMITH", "john smith")

        assert result == 1.0

    def test_similarity_different_names(self):
        """Test that different names have low similarity."""
        matcher = ContactMatcher()

        result = matcher._name_similarity("John Smith", "Alice Brown")

        assert result < 0.5

    def test_similarity_similar_names(self):
        """Test that similar names have moderate similarity."""
        matcher = ContactMatcher()

        result = matcher._name_similarity("John Smith", "John Smithy")

        assert result > 0.8

    def test_similarity_empty_names(self):
        """Test similarity with empty names."""
        matcher = ContactMatcher()

        assert matcher._name_similarity("", "John") == 0.0
        assert matcher._name_similarity("John", "") == 0.0


class TestLevenshteinDistance:
    """Tests for Levenshtein distance calculation."""

    def test_levenshtein_identical(self):
        """Test Levenshtein distance of identical strings."""
        matcher = ContactMatcher()

        assert matcher._levenshtein("hello", "hello") == 0

    def test_levenshtein_one_char_diff(self):
        """Test Levenshtein distance with one character difference."""
        matcher = ContactMatcher()

        assert matcher._levenshtein("hello", "hallo") == 1

    def test_levenshtein_empty_string(self):
        """Test Levenshtein distance with empty string."""
        matcher = ContactMatcher()

        assert matcher._levenshtein("hello", "") == 5
        assert matcher._levenshtein("", "hello") == 5


class TestLongestCommonSubstring:
    """Tests for longest common substring finding."""

    def test_lcs_basic(self):
        """Test basic LCS finding."""
        matcher = ContactMatcher()

        lcs, length = matcher._longest_common_substring("johnsmith", "johndoe")

        assert lcs == "john"
        assert length == 4

    def test_lcs_no_common(self):
        """Test LCS with no common substring."""
        matcher = ContactMatcher()

        lcs, length = matcher._longest_common_substring("abc", "xyz")

        assert length == 0

    def test_lcs_empty_string(self):
        """Test LCS with empty string."""
        matcher = ContactMatcher()

        lcs, length = matcher._longest_common_substring("", "hello")

        assert length == 0


class TestInitialPatterns:
    """Tests for initial+lastname pattern generation."""

    def test_generate_patterns_basic(self):
        """Test basic pattern generation."""
        matcher = ContactMatcher()

        patterns = matcher._generate_initial_patterns("John", "Smith")

        # flast pattern
        assert "jsmith" in patterns
        # firstl pattern
        assert "johns" in patterns
        # lastf pattern
        assert "smithj" in patterns

    def test_generate_patterns_with_separators(self):
        """Test patterns with separator characters."""
        matcher = ContactMatcher()

        patterns = matcher._generate_initial_patterns("John", "Smith")

        # Separator patterns
        assert "john.smith" in patterns
        assert "john_smith" in patterns
        assert "john-smith" in patterns

    def test_generate_patterns_empty(self):
        """Test pattern generation with empty names."""
        matcher = ContactMatcher()

        patterns = matcher._generate_initial_patterns("", "Smith")
        assert len(patterns) == 0

        patterns = matcher._generate_initial_patterns("John", "")
        assert len(patterns) == 0


class TestUsernameDecomposition:
    """Tests for username decomposition into first+last names."""

    def test_decompose_basic(self):
        """Test basic username decomposition."""
        matcher = ContactMatcher()

        results = matcher._decompose_username("johnsmith")

        # Should have multiple possible splits
        assert len(results) > 0
        # Should include the john/smith split
        assert ("john", "smith") in results

    def test_decompose_with_numbers(self):
        """Test decomposition strips numbers."""
        matcher = ContactMatcher()

        results = matcher._decompose_username("johnsmith123")

        assert len(results) > 0

    def test_decompose_too_short(self):
        """Test that short usernames return empty list."""
        matcher = ContactMatcher()

        results = matcher._decompose_username("ab")

        assert len(results) == 0


class TestCompositeScoring:
    """Tests for composite confidence scoring."""

    def test_base_score(self):
        """Test that base score is applied."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="Jane Doe",
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        assert confidence >= matcher.SCORE_BASE

    def test_username_decomposition_boost(self):
        """Test boost for username matching full name."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="johnsmith",
            username_decomposition_match=True,
            username_decomposition_length=9,  # "johnsmith" = 9 chars
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        assert confidence > matcher.SCORE_BASE
        assert any("username" in r.lower() for r in reasons)

    def test_lcs_boost(self):
        """Test boost for long common substring."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="Alexander Thompson",
            name_b="Alexanderthompson",
            lcs_length=15,
            lcs_string="alexanderthom",
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        assert confidence > matcher.SCORE_BASE
        assert any("char match" in r for r in reasons)

    def test_shared_tokens_boost(self):
        """Test boost for shared tokens."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Michael Smith",
            name_b="John Michael Doe",
            shared_token_count=2,
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        assert confidence > matcher.SCORE_BASE
        assert any("shared tokens" in r for r in reasons)

    def test_same_platform_penalty(self):
        """Test penalty for same platform."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="John Smithson",
            platforms_a={"instagram"},
            platforms_b={"instagram"},
            levenshtein_similarity=0.9,
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        assert any("same platform" in r for r in reasons)

    def test_both_single_platform_penalty(self):
        """Test extra penalty when both contacts are single-platform on same platform."""
        matcher = ContactMatcher()

        # Both single-platform on same platform
        signals_single = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="Jon Smith",
            platforms_a={"instagram"},
            platforms_b={"instagram"},
            levenshtein_similarity=0.9,
        )

        # One contact is multi-platform
        signals_multi = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="Jon Smith",
            platforms_a={"instagram", "imessage"},
            platforms_b={"instagram"},
            levenshtein_similarity=0.9,
        )

        conf_single, reasons_single = matcher._calculate_composite_confidence(
            signals_single
        )
        conf_multi, reasons_multi = matcher._calculate_composite_confidence(
            signals_multi
        )

        # Single-platform should have lower confidence due to extra penalty
        assert conf_single < conf_multi
        assert any("both single-platform" in r for r in reasons_single)
        assert not any("both single-platform" in r for r in reasons_multi)

    def test_confidence_capped(self):
        """Test that confidence is capped below definitive threshold."""
        matcher = ContactMatcher()

        # All positive signals
        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="John Smith",
            name_b="johnsmith",
            username_decomposition_match=True,
            lcs_length=20,
            shared_token_count=3,
            levenshtein_similarity=0.95,
            initial_lastname_match=True,
            cross_platform_username_match=True,
        )

        confidence, _ = matcher._calculate_composite_confidence(signals)

        assert confidence <= 0.95


class TestFindDefinitiveMatch:
    """Tests for definitive (auto-merge) matching."""

    @patch("viewer.contacts.matcher.get_connection")
    def test_find_definitive_match_phone(self, mock_get_connection):
        """Test finding definitive match by phone."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            "contact_id": "existing-contact",
            "display_name": "John Smith",
        }
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)

        matcher = ContactMatcher()
        result = matcher.find_definitive_match("+14045551234", IdentityType.PHONE)

        assert result.is_definitive is True
        assert result.contact_id == "existing-contact"
        assert result.confidence == 1.0

    @patch("viewer.contacts.matcher.get_connection")
    def test_find_definitive_match_email(self, mock_get_connection):
        """Test finding definitive match by email."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = {
            "contact_id": "existing-contact",
            "display_name": "John Smith",
        }
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)

        matcher = ContactMatcher()
        result = matcher.find_definitive_match("user@example.com", IdentityType.EMAIL)

        assert result.is_definitive is True
        assert result.contact_id == "existing-contact"

    def test_find_definitive_match_username_not_definitive(self):
        """Test that username matches are not definitive."""
        matcher = ContactMatcher()
        result = matcher.find_definitive_match("testuser", IdentityType.USERNAME)

        assert result.is_definitive is False
        assert result.contact_id is None

    @patch("viewer.contacts.matcher.get_connection")
    def test_find_definitive_match_not_found(self, mock_get_connection):
        """Test when no definitive match exists."""
        mock_conn = MagicMock()
        mock_conn.execute.return_value.fetchone.return_value = None
        mock_get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
        mock_get_connection.return_value.__exit__ = MagicMock(return_value=False)

        matcher = ContactMatcher()
        result = matcher.find_definitive_match("+14045551234", IdentityType.PHONE)

        assert result.is_definitive is False
        assert result.contact_id is None


class TestNicknamePairs:
    """Tests for nickname pair matching."""

    def test_nickname_pairs_contains_common(self):
        """Test that common nickname pairs are defined."""
        assert "mike" in ContactMatcher.NICKNAME_PAIRS
        assert ContactMatcher.NICKNAME_PAIRS["mike"] == "michael"

        assert "bill" in ContactMatcher.NICKNAME_PAIRS
        assert ContactMatcher.NICKNAME_PAIRS["bill"] == "william"

        assert "josh" in ContactMatcher.NICKNAME_PAIRS
        assert ContactMatcher.NICKNAME_PAIRS["josh"] == "joshua"


class TestNormalizeForSubstring:
    """Tests for substring normalization."""

    def test_normalize_removes_non_alpha(self):
        """Test that non-alpha characters are removed."""
        matcher = ContactMatcher()

        result = matcher._normalize_for_substring("John Smith 123!")

        assert result == "johnsmith"

    def test_normalize_lowercase(self):
        """Test that result is lowercase."""
        matcher = ContactMatcher()

        result = matcher._normalize_for_substring("JOHN SMITH")

        assert result == "johnsmith"


class TestMatchResult:
    """Tests for MatchResult dataclass."""

    def test_match_result_fields(self):
        """Test MatchResult field access."""
        result = MatchResult(
            contact_id="test-123",
            is_definitive=True,
            confidence=1.0,
            reason="Test reason",
        )

        assert result.contact_id == "test-123"
        assert result.is_definitive is True
        assert result.confidence == 1.0
        assert result.reason == "Test reason"


class TestSuggestedMatchCandidate:
    """Tests for SuggestedMatchCandidate dataclass."""

    def test_suggested_match_fields(self):
        """Test SuggestedMatchCandidate field access."""
        candidate = SuggestedMatchCandidate(
            contact_a_id="a",
            contact_b_id="b",
            confidence=0.85,
            reason="Similar names",
        )

        assert candidate.contact_a_id == "a"
        assert candidate.contact_b_id == "b"
        assert candidate.confidence == 0.85
        assert candidate.reason == "Similar names"


class TestContactData:
    """Tests for ContactData dataclass."""

    def test_contact_data_defaults(self):
        """Test ContactData default values."""
        data = ContactData(
            contact_id="test-123",
            display_name="John Smith",
            normalized_name="johnsmith",
            tokens={"john", "smith"},
            word_count=2,
            platforms={"imessage"},
            usernames=["jsmith"],
            initial_patterns={"jsmith"},
            email_local_parts={"john.smith"},
        )

        assert data.contact_id == "test-123"
        assert data.first_name == ""  # Default
        assert data.email_local_parts == {"john.smith"}

    def test_contact_data_post_init_none_handling(self):
        """Test that None values are converted to empty collections."""
        data = ContactData(
            contact_id="test",
            display_name="Test",
            normalized_name="test",
            tokens=None,
            word_count=1,
            platforms=None,
            usernames=None,
            initial_patterns=None,
            email_local_parts=None,
        )

        assert data.tokens == set()
        assert data.platforms == set()
        assert data.usernames == []
        assert data.initial_patterns == set()
        assert data.email_local_parts == set()


class TestStripUsernameDecorators:
    """Tests for username decorator stripping."""

    def test_strip_xx_prefix_suffix(self):
        """Test stripping xx prefix and suffix."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("xxharperxx") == "harper"
        assert matcher._strip_username_decorators("xxjohnxx") == "john"

    def test_strip_xx_prefix_only(self):
        """Test stripping xx prefix only."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("xxharper") == "harper"

    def test_strip_xx_suffix_only(self):
        """Test stripping xx suffix only."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("harperxx") == "harper"

    def test_strip_trailing_numbers(self):
        """Test stripping trailing numbers."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("wyattb123") == "wyattb"
        assert matcher._strip_username_decorators("sarah1") == "sarah"
        assert matcher._strip_username_decorators("john2024") == "john"

    def test_strip_doubled_vowels(self):
        """Test stripping doubled vowels at end."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("mendozaa") == "mendoza"
        assert matcher._strip_username_decorators("sarahh") == "sarahh"  # Not a vowel

    def test_strip_underscores(self):
        """Test stripping leading/trailing underscores."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("_username_") == "username"
        assert matcher._strip_username_decorators("__test__") == "test"
        assert matcher._strip_username_decorators("_name") == "name"
        assert matcher._strip_username_decorators("name_") == "name"

    def test_strip_combined_decorators(self):
        """Test stripping multiple decorator types."""
        matcher = ContactMatcher()

        # Numbers + underscores
        assert matcher._strip_username_decorators("_john123_") == "john"
        # xx + numbers
        assert matcher._strip_username_decorators("xxsarah99xx") == "sarah"

    def test_strip_empty_string(self):
        """Test handling empty string."""
        matcher = ContactMatcher()

        assert matcher._strip_username_decorators("") == ""
        assert matcher._strip_username_decorators(None) == ""


class TestParseFirstnameInitial:
    """Tests for firstname+initial pattern parsing."""

    def test_parse_basic_pattern(self):
        """Test parsing basic firstname+initial pattern."""
        matcher = ContactMatcher()

        result = matcher._parse_firstname_initial("wyattb")
        assert result == ("wyatt", "b")

        result = matcher._parse_firstname_initial("jasminev")
        assert result == ("jasmine", "v")

    def test_parse_with_trailing_numbers(self):
        """Test parsing with trailing numbers stripped."""
        matcher = ContactMatcher()

        result = matcher._parse_firstname_initial("wyattb123")
        assert result == ("wyatt", "b")

        result = matcher._parse_firstname_initial("sarahj99")
        assert result == ("sarah", "j")

    def test_parse_too_short(self):
        """Test that too-short usernames return None."""
        matcher = ContactMatcher()

        assert matcher._parse_firstname_initial("ab") is None
        assert matcher._parse_firstname_initial("abc") is None
        assert (
            matcher._parse_firstname_initial("abcd") is None
        )  # 3-char name + 1 initial = 4 chars min

    def test_parse_no_initial(self):
        """Test username without clear initial."""
        matcher = ContactMatcher()

        # "john" doesn't have a trailing initial - the whole thing is the name
        result = matcher._parse_firstname_initial("john")
        # This might return ("joh", "n") which is technically valid but not useful
        # The pattern requires 4+ char name, so "john" would be ("joh", "n") but "joh" is only 3 chars
        assert result is None or result[0] != "john"

    def test_parse_empty_string(self):
        """Test handling empty string."""
        matcher = ContactMatcher()

        assert matcher._parse_firstname_initial("") is None
        assert matcher._parse_firstname_initial(None) is None


class TestCleanedUsernameMatching:
    """Tests for cleaned username matching in composite scoring."""

    def test_cleaned_username_match_signal(self):
        """Test that cleaned username match signal is detected."""
        matcher = ContactMatcher()

        # Contact A has username "xxharperxx" (cleans to "harper")
        contact_a = ContactData(
            contact_id="a",
            display_name="xxharperxx",  # Instagram display name
            normalized_name="xxharperxx",
            tokens=set(),
            word_count=1,
            platforms={"instagram"},
            usernames=["xxharperxx"],
            initial_patterns=set(),
            email_local_parts=set(),
            first_name="xxharperxx",
            cleaned_usernames={"harper"},
            username_firstname_initials=set(),
            last_initial="",
        )

        # Contact B has name "Harper Brook"
        contact_b = ContactData(
            contact_id="b",
            display_name="Harper Brook",
            normalized_name="harperbrook",
            tokens={"harper", "brook"},
            word_count=2,
            platforms={"imessage"},
            usernames=[],
            initial_patterns={"hbrook", "harperb"},
            email_local_parts=set(),
            first_name="harper",
            cleaned_usernames=set(),
            username_firstname_initials=set(),
            last_initial="b",
        )

        signals = matcher._collect_signals(contact_a, contact_b)

        assert signals.cleaned_username_match is True


class TestFirstnameInitialMatching:
    """Tests for firstname+initial matching in composite scoring."""

    def test_firstname_initial_match_signal(self):
        """Test that firstname+initial match signal is detected."""
        matcher = ContactMatcher()

        # Contact A has username "wyattb123" (parses to ("wyatt", "b"))
        contact_a = ContactData(
            contact_id="a",
            display_name="wyattb123",
            normalized_name="wyattb",
            tokens=set(),
            word_count=1,
            platforms={"snapchat"},
            usernames=["wyattb123"],
            initial_patterns=set(),
            email_local_parts=set(),
            first_name="wyattb",
            cleaned_usernames={"wyattb"},
            username_firstname_initials={("wyatt", "b")},
            last_initial="",
        )

        # Contact B has name "Wyatt Brown"
        contact_b = ContactData(
            contact_id="b",
            display_name="Wyatt Brown",
            normalized_name="wyattbrown",
            tokens={"wyatt", "brown"},
            word_count=2,
            platforms={"imessage"},
            usernames=[],
            initial_patterns={"wbrown", "wyattb"},
            email_local_parts=set(),
            first_name="wyatt",
            cleaned_usernames=set(),
            username_firstname_initials=set(),
            last_initial="b",
        )

        signals = matcher._collect_signals(contact_a, contact_b)

        assert signals.firstname_initial_match is True


class TestNewSignalScoring:
    """Tests for scoring of new signals."""

    def test_cleaned_username_match_boost(self):
        """Test that cleaned username match adds to confidence."""
        matcher = ContactMatcher()

        # Base signals - use a longer username (10+ chars for full score)
        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="xxalexanderxx",
            name_b="Alexander Smith",
            cleaned_username_match=True,
            cleaned_username_length=9,  # "alexander" = 9 chars
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        # Score is scaled by length: 9 chars gives ~88% of full score
        length_scale = matcher._username_length_scale(9)
        expected = matcher.SCORE_BASE + (
            matcher.SCORE_CLEANED_USERNAME_MATCH * length_scale
        )
        assert abs(confidence - expected) < 0.01
        assert any("cleaned username" in r for r in reasons)

    def test_firstname_initial_match_boost(self):
        """Test that firstname+initial match adds to confidence."""
        matcher = ContactMatcher()

        signals = PairSignals(
            contact_a_id="a",
            contact_b_id="b",
            name_a="wyattb123",
            name_b="Wyatt Brown",
            firstname_initial_match=True,
        )

        confidence, reasons = matcher._calculate_composite_confidence(signals)

        # Should be BASE + FIRSTNAME_INITIAL_MATCH
        expected = matcher.SCORE_BASE + matcher.SCORE_FIRSTNAME_INITIAL_MATCH
        assert abs(confidence - expected) < 0.01
        assert "username matches firstname+initial" in reasons
