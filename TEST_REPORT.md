# Validation report — 16 December 2026

## Summary

The updated generator and its shell steps were tested in a fresh Python 3.12.16 virtual environment with Requests 2.34.2 and Beautiful Soup 4.15.0. All 22 automated tests passed, including the 9 original tests and 13 additional fixture/integration tests. `pip check` and Python compilation passed. No full MP3 downloads were performed.

## Live BR checks

- Homepage: HTTP 200, 3 distinct matching dated broadcasts.
- Official BR archive: HTTP 200, 12 distinct matching dated broadcasts in the combined homepage/archive listing. The script selected the latest five in chronological order, retrieved each episode page, and verified all five enclosure lengths using successful HEAD requests. RSS XML parsed successfully with 5 items. The first live test exposed incorrectly decoded German characters because BR sometimes sends `text/html` without an HTTP charset; the code was fixed and a second five-episode live test passed with correct characters.
- The actual workflow's Fetch and validate shell step was then executed locally with `EPISODE_COUNT=3`, a test HTTPS Pages URL, and a temporary diagnostics directory. It exited with status 0, produced a valid 3-item feed, and saved `feed.log`.

| Selected episode | Date | Verified MP3 bytes |
| --- | --- | ---: |
| Der Sonntag! | 06.12.2026 | 52635693 |
| Schraube locker! | 29.11.2026 | 53042349 |
| Träume und Wünsche | 22.11.2026 | 52128429 |
| Live on stage in Freyung | 15.11.2026 | 48658989 |
| Achtung! Extrem gefährlich | 11.10.2026 | 53070765 |

These were live results at test time; BR can change or remove listings and audio. Only the five selected MP3s were verified, not every archive entry.

## Automated and local workflow checks

- Default/variable counts, archive fallback with deduplication and ordering, invalid counts, too few episodes, and exact item count.
- HTTP 403 and 404 errors, missing MP3, HEAD 405 to streamed Range fallback, total byte lengths, duplicate audio URLs, stale upstream dates, unchanged output, UTF-8 decoding, XML and error annotations.
- Failed updates do not replace the last good feed.
- Workflow YAML parsed; all shell scripts passed `bash -n`.
- Configuration-step scripts tested with default, repository, and manual count sources; invalid counts produced a nonzero exit status and retained log output. Missing Pages URL and a failing Python command also propagated a nonzero exit through `tee` and retained `feed.log`.
- Build and deploy summary scripts were tested for success and failure outcomes, including skipped downstream steps.
- Git commit step tested with an isolated local bare repository: changed feed was committed and pushed, unchanged feed skipped the commit, and a forced push failure was logged and propagated through `tee`.

## Remaining validation

GitHub-hosted runners, repository configuration/permissions, third-party GitHub action execution, diagnostic artifact upload, and actual Pages deployment were not executed against the user's repository. Full GitHub-specific workflow linting was not available; YAML parsing and shell checks are not a substitute for GitHub's own workflow validation. Trigger a manual run on `main` after replacing the files, inspect the summary, and confirm that both jobs succeed. If any step fails, download the diagnostic artifact and inspect the first failure. No personal credentials are required for the local tests. The test-generated XML and logs are not included in this project archive because they contain a test Pages URL and are not production files.
