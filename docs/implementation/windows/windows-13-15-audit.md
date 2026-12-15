# Windows release tooling audit (W-13/W-14/W-15)

## Scope and evidence

This audit compares the current Windows implementation with the macOS reference without treating macOS history or unrun package tests as Windows evidence. The repository has no requirement for mypy/pyright and the Windows implementation continues to preserve its Media Foundation boundary.

## W-13 jobs runtime parity

| Contract | Windows evidence | Result |
|---|---|---|
| Shared `kind+key` reuse | `core/jobs.py::start()` deduplicates queued/running jobs | Present |
| Explicit active limits | `max_active` is counted under the jobs lock | Present |
| Cancel / canceling retry boundary | `block_canceling`, cancel callback, and terminal cancellation tests | Present |
| Timeout/cancel checkpoint | `checkpoint()` and service-specific deadlines | Present |
| Commit gate | `begin_commit()` serializes cancellation/deadline against irreversible writes | Present |
| Legacy synchronous compatibility | `service/jobs.py` and async HTTP tests cover wait/pending behavior | Present |
| Shutdown acceptance | `stop_accepting()` and shutdown tests | Present |
| Vocals completion refresh | Same-UID authoritative song refresh and LRC wave refresh | Present (W-06) |

No additional jobs runtime rewrite is justified by this audit. Remaining uncertainty is target-machine behavior under real long-running workloads, not a statically identified parity gap.

## W-14 cache/reference boundary

- Authoritative song/library data remains in library/index and curated state.
- Lyrics, annotations, waveform, and vocals are runtime caches; waveform/vocals publication is atomic and incomplete outputs are treated as misses.
- W-12 routes writable runtime data through `STATE_DATA`; source resources remain under `SOURCE_DATA`.
- W-04 routes Torch/Hugging Face caches through app-owned state cache paths and does not package checkpoints.
- The cache cleanup implementation and reference documents were checked for Windows state-root usage; no migration of existing `data/lyrics/` or experimental runtime data is performed.

Unverified boundary: cold-cache model download/retry, frozen-package startup, and target Windows version behavior still require a real release environment and network conditions.

## W-15 release tooling

`packaging/clean-dist.ps1` now provides a Windows-native, `SupportsShouldProcess` cleanup command. It accepts `thin`, `full`, or `all`, removes only generated app directories, ZIP archives, and release summaries under `dist/win64`, validates path containment, and explicitly protects native helpers, `build/`, model caches, and user state. Use `-WhatIf` before a real cleanup.

`packaging/build.ps1` also supports explicit `-SkipNative` repackaging when prebuilt `dist/native/momo-audio.exe` and `momo-media.exe` are present; it refuses to proceed without both helpers. This avoids silently rebuilding or accepting a partial native payload. Helper hash/signature policy and a real clean package run still require release-machine validation.

The existing builder continues to emit variant/version/commit metadata, SHA-256 sums, and package gates. W-15 does not perform remote release operations or delete native helper outputs.


This audit is complete for locally observable source/tooling. Do not claim W-13/W-14/W-15 as frozen-package or remote-release acceptance until the unverified items above are run and recorded.
