import os
from conftest import LIB_A
from media_type import probe, proper_filename, mime_type


def test_mp4_named_mp3_is_detected():
    path = os.path.join(LIB_A, "Brandon Sanderson", "Mistborn", "Mistborn 01 - The Final Empire.mp3")
    real, mismatch, _ = probe(path)
    assert real == "audio/mp4" and mismatch
    assert proper_filename(path) == "Mistborn 01 - The Final Empire.m4b"


def test_correctly_named_file_keeps_its_name():
    path = os.path.join(LIB_A, "Madeline Miller", "Circe.m4b")
    assert mime_type(path) == "audio/mp4"
    assert proper_filename(path) == "Circe.m4b"


def test_index_position():
    assert probe(os.path.join(LIB_A, "Madeline Miller", "Circe.m4b"))[2] is True
    assert probe(os.path.join(LIB_A, "Madeline Miller", "The Song of Achilles.m4b"))[2] is False


def test_mp3_by_content(tmp_path):
    p = tmp_path / "x.m4b"
    p.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 100)
    assert mime_type(str(p)) == "audio/mpeg"
    assert proper_filename(str(p)) == "x.mp3"
