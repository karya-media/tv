"""Use case: confirm with FFprobe that streams HTTP already found
reachable can really be read, and record their media characteristics
(resolution, codecs, ...).

HTTP reachability is only the first test: a server can answer and still
serve something no player can decode. FFprobe is far heavier than an
HTTP request (it spawns a process and opens the stream), so it is run
*selectively*: only streams that passed HTTP validation, at most
`limit` of them per run, with `priority_urls` (e.g. channels pinned in
channel_order.txt, the ones people actually watch) probed first. An
overall deadline stops it from running past a CI job's time limit.

What a probe result means:
- FFprobe read the stream -> media_info is recorded (health stays
  ACTIVE).
- FFprobe could not read it (timeout, unreadable container, empty
  output) -> the result is marked probed with no media_info, which
  makes its health RECHECK: a stream HTTP likes but FFprobe cannot
  decode is suspect, not proven dead.
- The probe itself could not run (e.g. the ffprobe binary is missing)
  -> the result is left untouched. That is a problem with the
  environment, not evidence about the stream, so it must never be
  allowed to downgrade a channel.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from iptv_manager.application.use_cases.validate_streams import StreamValidationSummary
from iptv_manager.domain.entities.stream_media_info import StreamMediaInfo
from iptv_manager.domain.ports.media_analyzer import MediaAnalyzer


@dataclass(slots=True)
class ProbeStreamsUseCase:
    analyzer: MediaAnalyzer

    async def execute(
        self,
        summary: StreamValidationSummary,
        *,
        limit: int,
        priority_urls: set[str] | None = None,
        deadline_seconds: float | None = None,
    ) -> StreamValidationSummary:
        """Returns a new summary; `summary` itself is not modified."""
        if limit <= 0:
            return summary

        priority = priority_urls or set()
        results = summary.results
        candidates = [i for i, r in enumerate(results) if r.is_online and not r.probed]
        # sorted() is stable: within each group, original order is kept.
        candidates.sort(key=lambda i: 0 if results[i].channel.url.raw in priority else 1)
        selected = candidates[:limit]
        if not selected:
            return summary

        tasks = {
            i: asyncio.ensure_future(self._probe(results[i].channel.url.raw)) for i in selected
        }
        _done, pending = await asyncio.wait(tasks.values(), timeout=deadline_seconds)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        updated = list(results)
        for index, task in tasks.items():
            if task in pending:
                continue  # ran out of time: no verdict
            attempted, info = task.result()
            if attempted:
                updated[index] = results[index].with_media_info(info)
        return StreamValidationSummary(results=updated)

    async def _probe(self, url: str) -> tuple[bool, StreamMediaInfo | None]:
        """(attempted, info). attempted is False when the probe could
        not run at all."""
        try:
            info = await self.analyzer.analyze(url)
        except Exception:  # noqa: BLE001 - an unrunnable probe says nothing about the stream
            return False, None
        if info is not None and info.is_empty:
            info = None
        return True, info
