"""
Comprehensive test suite for Messages Archive.

Test Structure:
---------------

tests/
    conftest.py         - Shared fixtures and test configuration
    
    db/                 - Database layer tests
        test_models.py      - Pydantic model tests
        test_connection.py  - Connection management tests
        test_enums.py       - Enum value tests
    
    processors/         - Platform processor tests
        test_base.py        - Base processor interface tests
        test_imessage.py    - iMessage processor tests
        test_registry.py    - Processor registry tests
    
    contacts/           - Contact system tests
        test_normalizer.py  - Identity normalization tests
        test_service.py     - Contact service tests
    
    pipeline/           - Import pipeline tests
        test_deduplication.py   - Deduplication engine tests
        test_history.py         - Import history tests
        test_reimport.py        - Reimport handler tests
        test_identity_resolver.py - Identity resolution tests
        test_coordinator.py     - Import coordinator tests
    
    integration/        - Integration tests
        test_import_flow.py     - End-to-end import tests
    
    api/                - API tests
        test_routes.py          - Route existence tests


Running Tests:
--------------

# Run all tests
pytest

# Run specific test file
pytest tests/db/test_models.py

# Run tests by marker
pytest -m integration

# Run tests with coverage
pytest --cov=src --cov-report=html

# Skip slow tests
pytest -m "not slow"

# Verbose output
pytest -v

# Run specific test class
pytest tests/pipeline/test_deduplication.py::TestDeduplicationEngine

# Run specific test method
pytest tests/pipeline/test_deduplication.py::TestDeduplicationEngine::test_canonical_id_dedup_first_message_inserted
"""
