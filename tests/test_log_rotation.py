from app.singbox_manager import rotate_log_if_large


def _lines(count: int) -> bytes:
    return b"".join(b"line %06d some log text\n" % i for i in range(count))


def test_small_log_is_left_alone(tmp_path):
    log, backup = tmp_path / "singbox.log", tmp_path / "singbox.log.1"
    log.write_bytes(_lines(10))
    rotate_log_if_large(log, backup, max_bytes=10_000, keep_bytes=1_000)
    assert log.read_bytes() == _lines(10)
    assert not backup.exists()


def test_large_log_keeps_tail_from_whole_line_and_starts_fresh(tmp_path):
    log, backup = tmp_path / "singbox.log", tmp_path / "singbox.log.1"
    content = _lines(5000)
    log.write_bytes(content)
    rotate_log_if_large(log, backup, max_bytes=10_000, keep_bytes=1_000)

    assert log.read_bytes() == b""
    kept = backup.read_bytes()
    assert 0 < len(kept) <= 1_000
    assert content.endswith(kept)
    assert kept.startswith(b"line ")  # starts at a whole line
    assert kept.endswith(b"line 004999 some log text\n")


def test_rotation_replaces_previous_backup(tmp_path):
    log, backup = tmp_path / "singbox.log", tmp_path / "singbox.log.1"
    backup.write_bytes(b"old backup\n")
    log.write_bytes(_lines(5000))
    rotate_log_if_large(log, backup, max_bytes=10_000, keep_bytes=1_000)
    assert b"old backup" not in backup.read_bytes()


def test_missing_log_does_not_raise(tmp_path):
    rotate_log_if_large(tmp_path / "nope.log", tmp_path / "nope.log.1")
