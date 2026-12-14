"""The kiosk serves its own copy of the brand files (the static server does not
follow links outside its folder). They must stay identical to shared/brand."""

import filecmp
import os

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "..", "evactis_station", "web", "brand")
SHARED = os.path.join(HERE, "..", "..", "..", "shared", "brand")


def test_kiosk_brand_files_match_shared_brand():
    for rel in ["evactis-logo-on-dark.svg", "evactis-mark-on-light.svg", "tokens.css",
                "fonts/Poppins-Regular.ttf", "fonts/Poppins-Medium.ttf", "fonts/Poppins-SemiBold.ttf",
                "fonts/Poppins-ExtraBold.ttf", "fonts/OFL.txt"]:
        assert filecmp.cmp(os.path.join(WEB, rel), os.path.join(SHARED, rel), shallow=False), rel


def test_font_licence_ships_with_fonts():
    assert "SIL Open Font License" in open(os.path.join(WEB, "fonts", "OFL.txt")).read()
