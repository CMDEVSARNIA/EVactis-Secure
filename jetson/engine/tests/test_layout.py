from evactis_engine import layout


def sector(sig=b"\x00\x00", ptype=0x00):
    s = bytearray(512)
    s[450] = ptype
    s[510:512] = sig
    return bytes(s)


def test_detect_layout_b_requires_signature_and_type():
    assert layout.detect(sector(b"\x55\xaa", 0xDA)) == layout.LAYOUT_B
    assert layout.detect(sector(b"\x55\xaa", 0x07)) == layout.LAYOUT_A   # random 55AA in a header
    assert layout.detect(sector(b"\x00\x00", 0xDA)) == layout.LAYOUT_A


def test_signature_check():
    assert layout.has_mbr_signature(sector(b"\x55\xaa"))
    assert not layout.has_mbr_signature(sector(b"\xaa\x55"))
    assert not layout.has_mbr_signature(b"\x55\xaa")


def test_sfdisk_script_is_single_0xda_partition_at_1mib():
    assert layout.sfdisk_script() == "label: dos\nstart=2048, type=da\n"
