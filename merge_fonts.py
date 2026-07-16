#!/usr/bin/env python3
"""
merge_fonts.py

Merges several single-script Noto Sans fonts (Devanagari, Bengali, Tamil,
Telugu, Malayalam, Kannada, Gujarati, Gurmukhi, + Latin) into ONE physical
.ttf that can render every language the pipeline supports.

1. Download each font below from https://fonts.google.com/noto and place
   the .ttf files in this same folder (keep the original filenames).
2. Run:  python merge_fonts.py
3. It produces assets/fonts/Multilingual-Regular.ttf
4. Point every language at that one file in language_detector.py (see note
   at the bottom of this script).
"""
import os
from fontTools import merge

SOURCE_FONTS = [
    "NotoSans-Regular.ttf",            # Latin / English (base font, keep first)
    "NotoSansDevanagari-Regular.ttf",  # Hindi, Marathi
    "NotoSansBengali-Regular.ttf",
    "NotoSansTamil-Regular.ttf",
    "NotoSansTelugu-Regular.ttf",
    "NotoSansMalayalam-Regular.ttf",
    "NotoSansKannada-Regular.ttf",
    "NotoSansGujarati-Regular.ttf",
    "NotoSansGurmukhi-Regular.ttf",
]

OUTPUT_PATH = os.path.join("assets", "fonts", "Multilingual-Regular.ttf")

def main():
    missing = [f for f in SOURCE_FONTS if not os.path.exists(f)]
    if missing:
        print("❌ Missing font files (download from fonts.google.com/noto first):")
        for f in missing:
            print(f"   - {f}")
        return

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    merger = merge.Merger()
    merged_font = merger.merge(SOURCE_FONTS)
    merged_font.save(OUTPUT_PATH)
    print(f"✅ Merged font written to {OUTPUT_PATH}")
    print("   Now point every language at this single file in language_detector.py")

if __name__ == "__main__":
    main()
