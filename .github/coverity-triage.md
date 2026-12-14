# Coverity triage notes

Triage of the Coverity Scan export of 2026-11-30 (129 outstanding defects).
Use this file to mark defects in the Coverity UI and to avoid re-reviewing
them. Update it when a scan adds new first-party findings.

Status values:

- **False positive**: read and confirmed not to be a bug.
- **Intentional**: flagged code is correct and deliberate.
- **Deferred**: possibly real, but needs a design decision or more context.
- **Third-party**: outside this repository's code; exclude from analysis.
- **Fixed**: fixed in this repository.

## Fixed

| CID | Location | Fix |
| --- | --- | --- |
| 1690494 | `src/base/search/searchpluginmanager.cpp` `updateNova` | Log when removing or copying a bundled search engine file fails. Before, a failed copy after the delete left the engine without the file, silently. |

## Third-party (exclude, do not patch)

62 of 129 defects are not in qBittorrent code:

- `src/base/3rdparty/lua`, `src/base/3rdparty/luabridge`: 27
- `/home/runner/work/qBittorrent/Qt/...`, `/home/runner/work/qBittorrent/boost/...`: 26
- `/usr/include/c++/...`: 9

Recommendation: exclude `src/base/3rdparty/` and toolchain headers in the
Coverity project settings.

## False positives / intentional (read and confirmed)

| CID | Location | Reason |
| --- | --- | --- |
| 1690495 | `src/gui/search/searchwidget.cpp` `generateTabID` | Intentional: `return {};` after an infinite loop only satisfies compilers that warn about a missing return. |
| 1690493 | `src/gui/transferlistwidget.cpp` `dropEvent` | Intentional: the "Create torrent" loop `break`s after the first entry (commented stub that only handles one file), so its increment is unreachable. |
| 1690511 | `src/app/filelogger.cpp` `flushLog` | `QFile::flush()` result ignored on a periodic best-effort flush; write errors surface on the next write. |
| 1690472, 1690518 | `src/base/bittorrent/filterparserthread.cpp` `parseDATFilterFile`, `parseP2PFilterFile` | Buffer offsets are bounds-checked before every read and `memmove`; `memmove` is only reached with `offset > 0`. |
| 1690521 | `src/gui/optionsdialog.cpp` `on_randomButton_clicked` | `Utils::Random::rand(1024, 65535)` fits in `int`; no overflow. |
| 1690508 | `src/base/utils/version.h` `toString` | Branch is dead only for some template instantiations (`Mandatory == N`); needed for others. |
| 1690528 | `src/base/utils/password.cpp` `generate` | Index from `Utils::Random::rand(0, size - 1)` is always in range. |
| 1690512 | `src/webui/webapplication.cpp` `processAPIRequest` | `controller` is either set from the session or assigned `m_authController`; the null path throws before use. |

## Data races (reviewed 2026-12-01)

No first-party reports. All three (1690505, 1690534, 1690532) are inside
Boost.Asio (`service_registry.ipp`, `conditionally_enabled_mutex.hpp`).

## Uncaught exception (reviewed 2026-12-01)

| CID | Location | What can throw |
| --- | --- | --- |
| 1690453 | `src/app/main.cpp` `main` | `main` catches qBittorrent's `RuntimeError` (and `CommandLineParameterError`). Other `Exception` subclasses that could escape (`InvalidArgument` from `TorrentFilesWatcher::setWatchedFolder`) are caught by their callers: the WebUI uses `catch (...)` and `WatchedFoldersModel::apply()` only passes paths `addFolder` already validated. What remains is allocation failure or a libtorrent error during startup, which is upstream behaviour. |
| 1690473 | `src/gui/rss/automatedrssdownloader.cpp` `~AutomatedRssDownloader` | Allocation only (saving the rule and settings). |
| 1690515 | `src/base/bittorrent/sessionimpl.cpp` `~SessionImpl` | Allocation, or libtorrent `system_error` for an invalid handle. The native session is alive for every call and torrents are only removed through qBittorrent, so handles are valid at shutdown. Upstream code. |

Three more reports are in Qt/Boost headers.

## Out-of-bounds (reviewed 2026-12-01)

No first-party reports. All eight are in the vendored Lua and LuaBridge
sources under `src/base/3rdparty/` (three already marked "Fix Submitted").

## Resource leak (reviewed 2026-12-01)

| CID | Location | Verdict |
| --- | --- | --- |
| 1690467 | `src/base/bittorrent/sessionimpl.cpp` `~SessionImpl` | Intentional. The `lt::session_proxy` is deleted by `sessionTerminateThread`; when shutdown times out, the thread is deliberately released and left running until the process exits (commented in the code), since `QThread::terminate()` cannot stop it. |

The other two (1690007, 1690448) are in Boost headers.

## Null dereference (reviewed 2026-12-01)

One first-party report, 1690512 (`processAPIRequest`), a false positive (see
above). The other six are in Qt, Boost and Lua.

## Improper use of negative value (reviewed 2026-12-05)

All six are false positives; no code changes.

| CID | Location | Why the value is never negative there |
| --- | --- | --- |
| 1690459 | `src/base/bittorrent/torrentimpl.cpp` `handleFileRenamed` | Was deferred. `fileIndexFromNative()` returns -1 only for files missing from `m_indexMap` (pad files). `file_renamed_alert` is only posted for `rename_file()` calls, and qBittorrent only renames files it shows (directly or into `.unwanted`), never pad files. An early return would also be wrong: the handler must still dequeue `m_renamingFiles` to stay in step. The `Q_ASSERT` is the right guard. |
| 1690498 | `src/base/bittorrent/torrentimpl.cpp` `applyFirstLastPiecePriority` | `filePieces()` returns an empty range (where `last()` is -1) only for an invalid index or a zero-size file. Indices here are valid, and a zero-size file gives `numPieces == 0`, so no piece is indexed. |
| 1690499 | `src/base/bittorrent/torrentimpl.cpp` `updateProgress` | `fileIndicesForPiece()` only appends indices it found in `m_nativeIndexes`. |
| 1690517, 1690535 | `src/base/bittorrent/torrentimpl.cpp` constructor, `endReceivedMetadataHandling` | The priority vectors are resized to `num_files()` before being indexed with native file indices, which are always in range. |
| 1690460 | `src/gui/addnewtorrentdialog.cpp` `setupTreeview` | `contentLayoutComboBox->currentIndex()` is -1 only for an empty combo; it's filled from the `.ui` file and given an explicit index. The native-index lookup is bounds-checked. |

## Loop bound and `reserve()` (reviewed 2026-12-05)

All three are false positives; no code changes.

| CID | Location | Reason |
| --- | --- | --- |
| 1690500 | `src/base/bittorrent/sessionimpl.cpp` constructor | "Untrusted loop bound" is the random SSL port: `while (m_sslPort == port())` redraws from 1024-65535 until it differs from the listen port, which almost always takes zero or one retry. |
| 1690451, 1690464 | `src/base/bittorrent/sessionimpl.cpp` `downloadMetadata`, `addTorrent_impl` | Each `reserve(size() + n)` runs once per add on a fresh `lt::add_torrent_params`, not in a loop, so the exact-size reallocation pattern Coverity looks for cannot repeat. At most two such reserves happen per add (extra trackers, then trackers from URL). |

## Low-impact performance reports (reviewed 2026-12-05)

No code changes. All 44 are in upstream qBittorrent code, and none is on a
path where the copy matters, so changing them would only add merge conflicts
with upstream.

| CIDs | Report | Verdict |
| --- | --- | --- |
| 1690444, 1690449, 1690450, 1690458, 1690462, 1690463, 1690465, 1690474, 1690475, 1690476, 1690478, 1690482, 1690484, 1690485, 1690486, 1690487, 1690488, 1690491, 1690509, 1690513, 1690525, 1690527 | Big parameter passed by value | Mostly sink parameters (`LoadTorrentParams`, `AddTorrentParams`, resume data) taken by value and then `std::move`d into place, e.g. `SessionImpl::createTorrent` -> `TorrentImpl::TorrentImpl` -> `m_ltAddTorrentParams`. That is the idiomatic pattern; the rest run once per torrent add or save. |
| 1690440, 1690442, 1690445, 1690446, 1690456, 1690457, 1690461, 1690468, 1690469, 1690470, 1690496, 1690501, 1690503, 1690507, 1690519, 1690530, 1690531, 1690533 | Variable copied when it could be moved | Mostly Qt containers (`QVariantMap`, `QString`, `QList`), which are copy-on-write, so the "copy" is an atomic reference-count increment. That includes the WebUI sync code that runs about once a second. The rest are once-per-event (RSS parsing, torrent creation, tracker announce responses). |
| 1690441, 1690502, 1690516 | Use of auto that causes a copy | Copy-on-write Qt values in dialog and fast-resume-rejected handlers. |
| 1690471 | Missing move assignment operator | `RSS::AutoDownloadRule` holds a single `QSharedDataPointer`; copy assignment is a reference-count increment. |

## Not yet reviewed

Nothing outstanding as of the 2026-12-05 scan.
