"""Groundsoar: a voice agent for Windows."""
# Importing comtypes fixes the COM mode of the importing thread. Do it here, on the main thread, so that
# the screen-reading thread is always free to choose its own.
import comtypes  # noqa: F401
