"""Stage 1: Watch NSE/BSE corporate announcements, filter concall transcripts, and cache PDFs."""

from watcher.poller import FilingWatcher

__all__ = ["FilingWatcher"]
