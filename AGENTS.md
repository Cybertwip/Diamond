# Diamond build outputs

Keep exactly two directories directly under `build/`.

- Use `build/stage/<target>/` for intermediates, toolchains, caches, logs, test fixtures and local experiments. Put board reports in `build/stage/reports/<architecture>/<board>/`.
- Use `build/package/` for finished, independently usable releases. Board firmware goes in `build/package/<architecture>/<board>/`. Shared `apps.img` and signed `update/` belong directly under that architecture. Stream goes in `build/package/stream/<platform>/` and flash tools in `build/package/tools/`.
- Keep the trees independent. Never bind mount, symlink or hard-link one to the other. A released package must work after its stage is removed. Keep device originals in `firmware/backups/` outside both trees.

Use the default publication paths even when logging a build or running it in the background. Keep the logs in staging. Avoid nesting a second package tree inside a staged project. Preserve other targets, running builds and existing device backups during cleanup.

Run `make j36-ultra -j16` for the board, `make apps -j16` for shared apps, or `make j36-ultra WITH_APPS=1 -j16` for both. Use `make stream -j16` for Stream. Verify signed J36 releases offline with `./flash j36-ultra --ota dashboard --dry-run` and `./flash j36-ultra --ota --dry-run` from the repository root.

# Localization

Whenever you add or change user-facing text, localize it in every language supported by the affected product in the same change. Use the product’s translation catalog for labels, notifications, boot messages, errors and formatted text. Check that translated text fits and that all required glyphs render.

For the shared Diamond dashboard and boot splash, use the language list in `device/j36-ultra/rust/src/localization.rs` and update `localization.tsv` alongside it. Regenerate the font assets with `python3 device/j36-ultra/generate-localized-font.py --update-source` and verify them with `python3 device/j36-ultra/generate-localized-font.py --check`.
