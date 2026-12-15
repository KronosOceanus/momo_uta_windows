# Windows TODO completion boundary

This report is the stopping boundary for the current local Windows pass. It records what was implemented or audited and what cannot be honestly marked complete without a different environment or a remote release decision.

## Implemented and locally verified

- **W-04**: model checkpoints removed from package build/spec; app-owned Torch/Hugging Face cache, background prefetch, shared first-use wait, model endpoint/UI state, and denylist tests exist. Full cold-cache network and frozen package smoke remain environment-dependent.
- **W-05**: native/auto/ffmpeg backend semantics and Windows Media Foundation path remain covered by the existing architecture/media tests. No macOS AVFoundation code was copied.
- **W-06**: authoritative same-UID song refresh after vocals completion, LRC waveform refresh, stale-view protection, and no audio-source reload.
- **W-09**: `LibraryState`, stable owner containers, validated reset/snapshot APIs, owner locks/journals, production missing snapshot reads. Compatibility aliases remain temporarily because the existing test suite still has direct fixture rebinding.
- **W-10**: `JobState`, `JobSnapshot`, typed jobs snapshot APIs, existing `ProbeResult`, and lightweight contract tests.
- **W-12**: source/state roots and bootstrap behavior were already implemented and remain covered by the existing path/config tests.
- **W-13**: jobs runtime parity audit found no additional source gap requiring a rewrite.
- **W-14**: cache/reference boundaries audited and Windows state-root/model-cache boundaries documented.
- **W-15**: safe `packaging/clean-dist.ps1` with `-WhatIf`, variant selection, containment checks, and protected native/build/cache/state boundaries.

## Evidence

```text
Focused W-09/W-10/W-13/W-14/W-15 pass: 66 passed
Full Windows Python suite: 701 passed, 25 skipped
```

The media matrix still reports FLAC `decode_failed`; this is retained as an explicit known boundary, not broadened into a support claim.

## Not locally completable

- **W-07/W-11**: clean frozen thin/full package rebuild and no-CMake repackaging require the target packaging toolchain and native artifact policy. Existing gates remain; no fake package result is recorded.
- **W-08**: remote tags/releases/assets/checksums require live release-owner confirmation. Local files cannot establish remote publication state.
- **W-04 cold cache**: success/failure/retry behavior depends on stable network access to the configured Hugging Face mirror and a clean target state root.
- **W-01/W-03/W-12 frozen acceptance**: target Windows versions and a clean frozen launch need a separate release machine/run.

No generated runtime data under `data/lyrics/` or `experiments/vocal-model-ab/` is included in the commits. When the user resumes, the next safe action is either to migrate remaining tests off W-09 compatibility aliases or run the target-machine release acceptance checklist; do not claim those environment-dependent items as complete from this workspace.
