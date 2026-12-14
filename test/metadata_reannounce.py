#!/usr/bin/env python3
"""Check that torrents without metadata look for peers more often than trackers ask for.

Two loopback trackers request a 30 minute interval. A magnet link that is waiting
for metadata must be announced to the working tracker again after about 5 minutes.
The failing tracker must keep its own retry schedule, and a stopped magnet link must
not be announced at all.
"""

import argparse
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from completed_storage import Client, bencode

ACTIVE_HASH = "11" * 20
STOPPED_HASH = "22" * 20
SETTLE_SECONDS = 60
REANNOUNCE_TIMEOUT_SECONDS = 360


class Tracker:
    def __init__(self, response):
        self.announces = []
        self.lock = threading.Lock()
        tracker = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # pylint: disable=invalid-name
                query = urllib.parse.urlsplit(self.path).query
                fields = urllib.parse.parse_qs(query, encoding="latin-1")
                info_hash = fields["info_hash"][0].encode("latin-1").hex()
                with tracker.lock:
                    tracker.announces.append((time.monotonic(), info_hash))
                body = bencode(response)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # pylint: disable=arguments-differ
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/announce"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def count(self, info_hash, since=0.0):
        with self.lock:
            return sum(1 for when, value in self.announces if (value == info_hash) and (when >= since))

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def add_magnet(client, info_hash, trackers, stopped):
    magnet = f"magnet:?xt=urn:btih:{info_hash}" + "".join(
        "&tr=" + urllib.parse.quote(tracker.url, safe="") for tracker in trackers)
    client.api("torrents/add", {"urls": magnet, "stopped": str(stopped).lower()})
    client.wait(lambda rows: any(row["hash"] == info_hash for row in rows), "added magnet link")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=False)

    working = Tracker({b"interval": 1800, b"min interval": 60, b"peers": b""})
    failing = Tracker({b"interval": 1800, b"failure reason": b"generated failure"})
    client = Client(args.exe.resolve(strict=True), root / "client", "SQLite")
    with open(client.profile / "qBittorrent" / "config" / "qBittorrent.ini", "a", encoding="utf-8") as file:
        # The generated configuration ends with the [BitTorrent] section.
        file.write("Session\\AnnounceToAllTrackers=true\nSession\\AnnounceToAllTiers=true\n")
    try:
        client.launch()
        add_magnet(client, ACTIVE_HASH, (working, failing), False)
        add_magnet(client, STOPPED_HASH, (working, failing), True)

        time.sleep(SETTLE_SECONDS)
        settled = time.monotonic()
        initial = {"working": working.count(ACTIVE_HASH), "failing": failing.count(ACTIVE_HASH)}
        print(json.dumps({"stage": "initial", **initial}), flush=True)
        assert initial["working"] and initial["failing"], "The trackers did not get the initial announces"

        deadline = settled + REANNOUNCE_TIMEOUT_SECONDS
        while (time.monotonic() < deadline) and not working.count(ACTIVE_HASH, settled):
            time.sleep(1)
        assert working.count(ACTIVE_HASH, settled), "The working tracker did not get another announce"
        print(json.dumps({"stage": "reannounced", "after_seconds": round(time.monotonic() - settled)}), flush=True)

        # Give a wrong announce to the failing tracker time to arrive.
        time.sleep(5)
        assert not failing.count(ACTIVE_HASH, settled), "The retry delay of the failing tracker was ignored"
        assert not (working.count(STOPPED_HASH) + failing.count(STOPPED_HASH)), "A stopped torrent was announced"
        print("PASS: metadata reannounce regression", flush=True)
    finally:
        client.close()
        working.close()
        failing.close()


if __name__ == "__main__":
    main()
