"""Unit tests for date formatting utilities."""

from datetime import datetime
from unittest.mock import patch

from viewer.utils.date_formatting import format_date_range, parse_relative_date


class TestFormatDateRange:
    """Tests for format_date_range function."""
    
    def test_format_same_day(self):
        """Test formatting when start and end are same day."""
        date = datetime(2024, 1, 15, 10, 0, 0)
        
        result = format_date_range(date, date)
        
        assert result == "2024-01-15"
    
    def test_format_different_days(self):
        """Test formatting when start and end are different days."""
        start = datetime(2024, 1, 15, 10, 0, 0)
        end = datetime(2024, 1, 20, 14, 0, 0)
        
        result = format_date_range(start, end)
        
        assert result == "2024-01-15 to 2024-01-20"
    
    def test_format_none_start(self):
        """Test formatting when start is None."""
        end = datetime(2024, 1, 20, 14, 0, 0)
        
        result = format_date_range(None, end)
        
        assert result == "Unknown date"
    
    def test_format_none_end(self):
        """Test formatting when end is None."""
        start = datetime(2024, 1, 15, 10, 0, 0)
        
        result = format_date_range(start, None)
        
        assert result == "Unknown date"
    
    def test_format_both_none(self):
        """Test formatting when both are None."""
        result = format_date_range(None, None)
        
        assert result == "Unknown date"


class TestParseRelativeDate:
    """Tests for parse_relative_date function."""
    
    def test_parse_yesterday(self):
        """Test parsing 'yesterday'."""
        result = parse_relative_date("yesterday")
        
        assert result is not None
        assert "after" in result
        assert "before" in result
    
    def test_parse_today(self):
        """Test parsing 'today'."""
        result = parse_relative_date("today")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_last_week(self):
        """Test parsing 'last week'."""
        result = parse_relative_date("last week")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_last_month(self):
        """Test parsing 'last month'."""
        result = parse_relative_date("last month")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_this_week(self):
        """Test parsing 'this week'."""
        result = parse_relative_date("this week")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_this_month(self):
        """Test parsing 'this month'."""
        result = parse_relative_date("this month")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_last_n_days(self):
        """Test parsing 'last N days'."""
        result = parse_relative_date("last 7 days")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_last_30_days(self):
        """Test parsing 'last 30 days'."""
        result = parse_relative_date("last 30 days")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_case_insensitive(self):
        """Test that parsing is case-insensitive."""
        result1 = parse_relative_date("YESTERDAY")
        result2 = parse_relative_date("Yesterday")
        result3 = parse_relative_date("yesterday")
        
        assert result1 is not None
        assert result2 is not None
        assert result3 is not None
    
    def test_parse_with_whitespace(self):
        """Test parsing with extra whitespace."""
        result = parse_relative_date("  today  ")
        
        assert result is not None
        assert "after" in result
    
    def test_parse_unrecognized_returns_none(self):
        """Test that unrecognized input returns None."""
        result = parse_relative_date("next century")
        
        assert result is None
    
    def test_parse_empty_returns_none(self):
        """Test that empty string returns None."""
        result = parse_relative_date("")
        
        assert result is None


class TestParseRelativeDateValues:
    """Tests for actual date values from parse_relative_date."""
    
    @patch('viewer.utils.date_formatting.datetime')
    def test_yesterday_date_range(self, mock_datetime):
        """Test that yesterday produces correct date range."""
        # Mock 'now' to be 2024-01-15 12:00:00
        mock_now = datetime(2024, 1, 15, 12, 0, 0)
        mock_datetime.now.return_value = mock_now
        # Allow timedelta to work normally
        mock_datetime.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        
        # Since we mock datetime.now() but not datetime itself, 
        # we need to import fresh
        from viewer.utils.date_formatting import parse_relative_date
        
        result = parse_relative_date("yesterday")
        
        # Should have after and before for yesterday
        assert result is not None
        assert "after" in result
        assert "before" in result
    
    def test_last_7_days_goes_back_7_days(self):
        """Test that 'last 7 days' goes back approximately 7 days."""
        result = parse_relative_date("last 7 days")
        
        assert result is not None
        after_date = datetime.fromisoformat(result["after"])
        now = datetime.now()
        
        # Should be approximately 7 days ago (within a few hours)
        diff = now - after_date
        assert 6 <= diff.days <= 7

