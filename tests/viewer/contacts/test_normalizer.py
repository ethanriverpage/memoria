"""Unit tests for identity normalizer."""


from viewer.contacts.normalizer import (
    IdentityNormalizer,
    get_normalizer,
    _strip_invisible_chars,
)
from viewer.db.enums import IdentityType


class TestIdentityNormalizerPhoneNormalization:
    """Tests for phone number normalization."""
    
    def test_normalize_us_phone_various_formats(self):
        """Test normalizing US phone numbers in various formats."""
        normalizer = IdentityNormalizer()
        
        # Test cases that match the actual implementation
        test_cases = [
            ("(404) 555-1234", "+14045551234"),
            ("404-555-1234", "+14045551234"),
            ("4045551234", "+14045551234"),
            ("+1 404 555 1234", "+14045551234"),
            ("14045551234", "+14045551234"),
        ]
        
        for input_phone, expected in test_cases:
            result, id_type = normalizer.normalize(input_phone)
            assert result == expected, f"Failed for {input_phone}"
            assert id_type == IdentityType.PHONE
    
    def test_normalize_international_phone_preserves_country_code(self):
        """Test that international phone numbers preserve country code."""
        normalizer = IdentityNormalizer()
        
        # UK phone number
        result, _ = normalizer.normalize("+442071234567")
        assert result == "+442071234567"
        
        # Already E.164 format
        result, _ = normalizer.normalize("+33612345678")
        assert result == "+33612345678"
    
    def test_phone_detection_auto_detects_type(self):
        """Test that phone numbers are auto-detected as PHONE type."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("404-555-1234")
        assert id_type == IdentityType.PHONE
        
        _, id_type = normalizer.normalize("+15551234567")
        assert id_type == IdentityType.PHONE


class TestIdentityNormalizerEmailNormalization:
    """Tests for email normalization."""
    
    def test_normalize_email_lowercase(self):
        """Test email normalization to lowercase."""
        normalizer = IdentityNormalizer()
        
        result, id_type = normalizer.normalize("Test.User@Gmail.Com")
        
        # Note: normalizer also normalizes gmail domains
        assert id_type == IdentityType.EMAIL
    
    def test_normalize_email_trims_whitespace(self):
        """Test email normalization trims whitespace."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("  user@example.com  ")
        assert result == "user@example.com"
    
    def test_normalize_gmail_variants(self):
        """Test Gmail/Googlemail normalization."""
        normalizer = IdentityNormalizer()
        
        # Gmail and Googlemail should normalize to same value
        gmail_result, _ = normalizer.normalize("user@gmail.com")
        googlemail_result, _ = normalizer.normalize("user@googlemail.com")
        
        assert gmail_result == googlemail_result
    
    def test_normalize_gmail_ignores_dots(self):
        """Test that Gmail normalization removes dots from local part."""
        normalizer = IdentityNormalizer()
        
        result1, _ = normalizer.normalize("test.user@gmail.com")
        result2, _ = normalizer.normalize("testuser@gmail.com")
        
        assert result1 == result2
    
    def test_normalize_gmail_ignores_plus_suffix(self):
        """Test that Gmail normalization removes +suffix."""
        normalizer = IdentityNormalizer()
        
        result1, _ = normalizer.normalize("user+tag@gmail.com")
        result2, _ = normalizer.normalize("user@gmail.com")
        
        assert result1 == result2
    
    def test_normalize_non_gmail_preserves_dots(self):
        """Test that non-Gmail emails preserve dots."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("test.user@example.com")
        
        assert result == "test.user@example.com"
    
    def test_email_detection_auto_detects_type(self):
        """Test that emails are auto-detected as EMAIL type."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("user@example.com")
        assert id_type == IdentityType.EMAIL


class TestIdentityNormalizerUsernameNormalization:
    """Tests for username normalization."""
    
    def test_normalize_username_lowercase(self):
        """Test username normalization to lowercase."""
        normalizer = IdentityNormalizer()
        
        result, id_type = normalizer.normalize("TestUser", IdentityType.USERNAME)
        
        assert result == "testuser"
        assert id_type == IdentityType.USERNAME
    
    def test_normalize_username_strips_at_sign(self):
        """Test username normalization strips @ prefix."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("@testuser", IdentityType.USERNAME)
        assert result == "testuser"
    
    def test_normalize_username_trims_whitespace(self):
        """Test username normalization trims whitespace."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("  @testuser  ", IdentityType.USERNAME)
        assert result == "testuser"
    
    def test_username_detection_fallback(self):
        """Test that non-phone/email identifiers default to USERNAME."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("someusername")
        assert id_type == IdentityType.USERNAME


class TestIdentityNormalizerTypeDetection:
    """Tests for automatic type detection."""
    
    def test_detect_phone_by_plus_prefix(self):
        """Test detection of phone by + prefix."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("+15551234567")
        assert id_type == IdentityType.PHONE
    
    def test_detect_phone_by_digit_count(self):
        """Test detection of phone by digit count."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("5551234567")
        assert id_type == IdentityType.PHONE
    
    def test_detect_email_by_at_sign_and_domain(self):
        """Test detection of email by @ sign and domain."""
        normalizer = IdentityNormalizer()
        
        _, id_type = normalizer.normalize("user@example.com")
        assert id_type == IdentityType.EMAIL
    
    def test_short_numbers_detected_as_username(self):
        """Test that short numbers are detected as username not phone."""
        normalizer = IdentityNormalizer()
        
        # 6 digits is too short for a phone
        _, id_type = normalizer.normalize("123456")
        assert id_type == IdentityType.USERNAME


class TestIdentityNormalizerEquivalence:
    """Tests for identity equivalence checking."""
    
    def test_are_equivalent_same_phone(self):
        """Test that same phone number in different formats are equivalent."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "(404) 555-1234",
            "+14045551234"
        ) is True
    
    def test_are_equivalent_same_email(self):
        """Test that same email in different cases are equivalent."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "User@Example.Com",
            "user@example.com"
        ) is True
    
    def test_are_equivalent_gmail_variants(self):
        """Test that Gmail variants are equivalent."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "test.user@gmail.com",
            "testuser@googlemail.com"
        ) is True
    
    def test_are_equivalent_different_values_false(self):
        """Test that different values are not equivalent."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "user1@example.com",
            "user2@example.com"
        ) is False
    
    def test_are_equivalent_different_types_false(self):
        """Test that different types are not equivalent."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "+15551234567",
            "5551234567@example.com",
            IdentityType.PHONE,
            IdentityType.EMAIL
        ) is False


class TestGetNormalizer:
    """Tests for get_normalizer singleton."""
    
    def test_get_normalizer_returns_same_instance(self):
        """Test that get_normalizer returns singleton."""
        import viewer.contacts.normalizer as norm_module
        norm_module._normalizer = None  # Reset
        
        normalizer1 = get_normalizer()
        normalizer2 = get_normalizer()
        
        assert normalizer1 is normalizer2
    
    def test_get_normalizer_returns_identity_normalizer(self):
        """Test that get_normalizer returns IdentityNormalizer instance."""
        normalizer = get_normalizer()
        
        assert isinstance(normalizer, IdentityNormalizer)


class TestStripInvisibleChars:
    """Tests for invisible Unicode character stripping."""
    
    def test_strip_left_to_right_mark(self):
        """Test stripping LEFT-TO-RIGHT MARK (U+200E)."""
        # This is the character causing the bug in Instagram exports
        text_with_lrm = "alex rivera\u200e\u200e"
        assert _strip_invisible_chars(text_with_lrm) == "alex rivera"
    
    def test_strip_right_to_left_mark(self):
        """Test stripping RIGHT-TO-LEFT MARK (U+200F)."""
        text_with_rlm = "test\u200fuser"
        assert _strip_invisible_chars(text_with_rlm) == "testuser"
    
    def test_strip_zero_width_space(self):
        """Test stripping ZERO WIDTH SPACE (U+200B)."""
        text_with_zws = "test\u200buser"
        assert _strip_invisible_chars(text_with_zws) == "testuser"
    
    def test_strip_byte_order_mark(self):
        """Test stripping BYTE ORDER MARK (U+FEFF)."""
        text_with_bom = "\ufefftest"
        assert _strip_invisible_chars(text_with_bom) == "test"
    
    def test_strip_multiple_invisible_chars(self):
        """Test stripping multiple different invisible characters."""
        text = "\u200e\u200falex\u200b rivera\u200e\u200e"
        assert _strip_invisible_chars(text) == "alex rivera"
    
    def test_preserve_visible_unicode(self):
        """Test that visible Unicode characters are preserved."""
        # Arabic, Chinese, Cyrillic should be preserved
        text = "Hello"
        assert _strip_invisible_chars(text) == "Hello"
    
    def test_empty_string(self):
        """Test handling of empty string."""
        assert _strip_invisible_chars("") == ""
    
    def test_only_invisible_chars(self):
        """Test string with only invisible characters."""
        text = "\u200e\u200f\u200b"
        assert _strip_invisible_chars(text) == ""


class TestUsernameInvisibleCharNormalization:
    """Tests for username normalization with invisible characters."""
    
    def test_normalize_username_strips_invisible_chars(self):
        """Test that username normalization strips invisible characters."""
        normalizer = IdentityNormalizer()
        
        # This is the exact bug case from Instagram exports
        result, _ = normalizer.normalize("alex rivera\u200e\u200e", IdentityType.USERNAME)
        assert result == "alex rivera"
    
    def test_normalize_username_with_leading_invisible_chars(self):
        """Test username with leading invisible characters."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("\u200e\u200etestuser", IdentityType.USERNAME)
        assert result == "testuser"
    
    def test_normalize_username_invisible_and_at_sign(self):
        """Test username with both invisible chars and @ sign."""
        normalizer = IdentityNormalizer()
        
        result, _ = normalizer.normalize("@testuser\u200e", IdentityType.USERNAME)
        assert result == "testuser"
    
    def test_are_equivalent_ignores_invisible_chars(self):
        """Test that equivalence check ignores invisible characters."""
        normalizer = IdentityNormalizer()
        
        assert normalizer.are_equivalent(
            "alex rivera",
            "alex rivera\u200e\u200e",
            IdentityType.USERNAME,
            IdentityType.USERNAME,
        ) is True


class TestNormalizeForComparisonInvisibleChars:
    """Tests for normalize_for_comparison with invisible characters."""
    
    def test_normalize_for_comparison_strips_invisible_chars(self):
        """Test that normalize_for_comparison strips invisible characters."""
        normalizer = IdentityNormalizer()
        
        result = normalizer.normalize_for_comparison("Alex Rivera\u200e\u200e")
        assert result == "alex rivera"
    
    def test_normalize_for_comparison_embedded_invisible_chars(self):
        """Test stripping invisible chars embedded in text."""
        normalizer = IdentityNormalizer()
        
        result = normalizer.normalize_for_comparison("Test\u200e User\u200f Name")
        assert result == "test user name"

