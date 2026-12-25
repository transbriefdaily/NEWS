#!/usr/bin/env python3
"""Retired 2026-12-25: voice playback uses browser speechSynthesis.

Kept as a no-op so any stale workflow step succeeds without producing
stale mp3 files. The workflow step itself should be removed via browser.
"""
if __name__ == "__main__":
    print("generate_audio retired: browser TTS is used; no mp3 generated")
