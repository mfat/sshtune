# Architecture and extraction audit

Source snapshot: [SSH Pilot dev at 5ccca2b](https://github.com/mfat/sshpilot/commit/5ccca2b297efaa19abc9ec4f8e61d40695fe5840), 2026-11-27. Static audit; no execution or extraction has been performed.

## Existing reusable code

| Source under src/sshpilot | Action |
| --- | --- |
| ssh_config_document.py | Extract document/token parsing and host declarations. |
| ssh_config_blocks.py | Extract editable blocks, serialization and source line maps. |
| advanced_config_model.py | Extract DraftEditor, mutation rules and undo/redo. |
| core/ssh_config_draft.py | Extract native ssh -G evaluation, probes, Include mirroring, cancellation; generalize DraftContext. |
| core/ssh_config_effective.py | Separate discovery/evaluation/provenance from SSH Pilot launch semantics. |
| advanced_config_fields.py, ssh_config_answer.py | Separate platform-independent field/answer logic from GTK translations and app imports. |
| advanced_config_{window,structured_view,effective_view,raw_view,sidebar,widgets,block_row}.py | Reuse views; abstract controller, host callbacks, resource and preferences dependencies. |
| core/connections/ssh_config_store.py | Extract atomic write, revisions, symlink and permission handling; do not carry connection projections. |
| core/connections/ssh_config_loader.py | Separate graph discovery and revision computation from ConnectionRecord conversion. |
| core/connections/repository.py | Keep SSH Pilot identity, sidecar, event and transaction coordination in SSH Pilot. |

## Current call paths

AdvancedConfigBase receives a client. Its get_ssh_config_text, save_ssh_config_text and evaluate_ssh_config_draft calls form the initial extraction seam. The SSH Pilot service adds capability checks and launch context, and the repository coordinates safe writes, identity reconciliation, synchronous reload and rollback. Preserve this adapter behavior in SSH Pilot.

evaluate_draft uses unmodified ssh -G and a second instrumented query with SendEnv probes; then internal source walks infer provenance. Values, matches and inferred provenance must not be conflated. Included-file drafts are mirrored with the target substituted. Generalize the context and overlay rather than replacing native evaluation.

## Target

One repository initially houses pure Python sshconfig-core, shared GTK4/libadwaita sshconfig-gtk, and the standalone application. Package names are provisional. SSH Pilot consumes pinned compatible releases; retain its daemon adapter. sshtune uses an in-process local adapter with worker threads. No shared package imports sshpilot, connection models, vault, terminal or daemon modules.

Define typed document snapshots, revisions, file IDs, evaluation contexts, requests/results, structured errors, trust policy and cancellation. Inject executable discovery, system-config policy, overrides and platform helpers. Keep OpenSSH-compatible user/system Include semantics even for arbitrary roots.

## Audit risks and acceptance

- P0: saved Match exec commands currently bypass new-command consent; probes can execute a command twice concurrently. Adopt explicit trust, inspect the complete evaluation graph including system files, and prevent execution during background checks. Test command side effects and consent boundaries.
- P0: store reads via Path.read_text normalize CRLF before parsing; preserve bytes or newline='' and test BOM, mixed endings and missing final newline end-to-end.
- P1: provenance walks may silently omit sources or label unknown winners applied; return uncertainty and test conditional Includes, multipass matching and probe interference.
- P1: only one active draft; extend single-file mirroring to multi-file overlays. Define save failure and recovery semantics; do not promise atomic multi-file commits.
- P1: pattern candidates are derived from active blocks and generated samples; inventory all reachable literal hosts plus explicit test targets; never imply exhaustive wildcard coverage.
- P1: evaluation target falls back to selected block; separate inspection context from selection.
- P1: cache keys must account for workspace dependency revisions, executable/options and execution policy; cancel and invalidate stale answers.

## Tests to migrate

tests/test_advanced_config_no_damage.py, tests/test_advanced_config_model.py, tests/test_ssh_config_blocks.py, tests/test_ssh_config_document.py, tests/core/test_ssh_config_draft.py, tests/test_gui_advanced_config.py, tests/core/test_ssh_config_text_editor.py and tests/test_parser_matches_ssh_g.py (split app-specific integration tests from shared contract tests).

Source citations: [window](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/advanced_config_window.py), [draft evaluator](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/ssh_config_draft.py), [store](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/connections/ssh_config_store.py), [repository](https://github.com/mfat/sshpilot/blob/5ccca2b297efaa19abc9ec4f8e61d40695fe5840/src/sshpilot/core/connections/repository.py).

## Open decisions

Verify upstream licensing and notices before moving source; settle package names and versioning, packaging/sandbox policy, workspace file permissions, and trust policy UX. Do not change SSH Pilot until a separately reviewed migration is approved.
