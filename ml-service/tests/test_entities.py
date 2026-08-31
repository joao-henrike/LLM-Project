from app.entities import extract_entities


def test_extracts_ip_address():
    result = extract_entities("Failed to connect to database at 10.0.4.15:5432 after 3 retries")
    assert result["ip_address"] == ["10.0.4.15"]


def test_extracts_multiple_entity_types_from_one_line():
    text = (
        "User request to https://api.example.com/v1/orders returned 502, "
        "trace 5f2a1c9e-3b4d-4e2a-8f1a-1234567890ab"
    )
    result = extract_entities(text)
    assert result["url"] == ["https://api.example.com/v1/orders"]
    assert result["http_status"] == ["502"]
    assert result["uuid"] == ["5f2a1c9e-3b4d-4e2a-8f1a-1234567890ab"]
    # the URL's own path segments must not be double-counted as a file_path
    assert "file_path" not in result


def test_no_entities_returns_empty_dict():
    assert extract_entities("Deployment completed successfully") == {}


def test_deduplicates_repeated_entities():
    result = extract_entities("10.0.0.1 talked to 10.0.0.1 again")
    assert result["ip_address"] == ["10.0.0.1"]


def test_extracts_email_and_iso_timestamp():
    result = extract_entities("Contact admin@example.com about error at 2026-08-20T10:21:44Z")
    assert result["email"] == ["admin@example.com"]
    assert result["iso_timestamp"] == ["2026-08-20T10:21:44Z"]


def test_directory_path_without_extension_is_not_flagged_as_file_path():
    # file_path intentionally requires a literal ".ext" so it doesn't fire on
    # every directory-shaped string (which would be extremely noisy).
    result = extract_entities("Disk usage at 97% on /var/lib/postgresql/data")
    assert "file_path" not in result
