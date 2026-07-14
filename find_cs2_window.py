#!/usr/bin/env python3
"""
Utility to find CS2 window on Linux.
Run this while CS2 is open to find the correct window title.
"""

import subprocess
import sys


def find_cs2_window():
    """Find CS2 window using xdotool."""
    print("Searching for CS2-related windows...\n")

    search_terms = [
        "Counter-Strike",
        "cs2",
        "CS2",
        "steam_app",
    ]

    found_windows = []

    for term in search_terms:
        try:
            result = subprocess.run(
                ["xdotool", "search", "--name", term],
                capture_output=True,
                text=True,
                check=False
            )

            if result.stdout.strip():
                window_ids = result.stdout.strip().split('\n')

                for wid in window_ids:
                    if not wid:
                        continue

                    # Get window title
                    title_result = subprocess.run(
                        ["xdotool", "getwindowname", wid],
                        capture_output=True,
                        text=True,
                        check=False
                    )

                    title = title_result.stdout.strip()

                    # Get window geometry
                    geom_result = subprocess.run(
                        ["xdotool", "getwindowgeometry", "--shell", wid],
                        capture_output=True,
                        text=True,
                        check=False
                    )

                    geometry = {}
                    for line in geom_result.stdout.strip().split('\n'):
                        if '=' in line:
                            key, value = line.split('=', 1)
                            geometry[key] = value

                    found_windows.append({
                        'id': wid,
                        'title': title,
                        'geometry': geometry,
                        'search_term': term,
                    })

        except Exception as e:
            print(f"Error searching for '{term}': {e}")

    # Remove duplicates
    seen_ids = set()
    unique_windows = []
    for w in found_windows:
        if w['id'] not in seen_ids:
            seen_ids.add(w['id'])
            unique_windows.append(w)

    if not unique_windows:
        print("❌ No CS2 windows found!")
        print("\nMake sure:")
        print("  1. CS2 is running")
        print("  2. xdotool is installed (sudo pacman -S xdotool)")
        print("\nAlternatively, you can manually set the capture region in run.py")
        return 1

    print(f"✅ Found {len(unique_windows)} window(s):\n")

    for i, w in enumerate(unique_windows, 1):
        print(f"Window #{i}:")
        print(f"  ID: {w['id']}")
        print(f"  Title: '{w['title']}'")
        print(f"  Size: {w['geometry'].get('WIDTH', '?')}x{w['geometry'].get('HEIGHT', '?')}")
        print(f"  Position: ({w['geometry'].get('X', '?')}, {w['geometry'].get('Y', '?')})")
        print(f"  Found by: '{w['search_term']}'")
        print()

    print("\n" + "="*60)
    print("Update run.py with the correct window title:")
    print("="*60)

    if unique_windows:
        likely_window = unique_windows[0]
        print(f"WINDOW_TITLE = \"{likely_window['title']}\"")

    print("\nOr use manual capture region (recommended):")
    print("Add to run.py after create_config():")
    print("    config.capture_region = CaptureRegion(")
    print("        left=0,")
    print("        top=0,")
    print("        width=1920,")
    print("        height=1080,")
    print("    )")

    return 0


if __name__ == "__main__":
    sys.exit(find_cs2_window())
