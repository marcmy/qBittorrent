"""Record or consume a compatible Windows libtorrent CI install."""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

API = "https://api.github.com/repos/marcmy/libtorrent"
WORKFLOW = "custom-windows-fast.yml"
BRANCH = "custom/qbittorrent-2.1"
MANIFEST = "libtorrent-ci.json"
MAX_DOWNLOAD_BYTES = 1 << 30
# The MSVC library embeds debug information and can exceed the download cap once expanded.
MAX_EXTRACTED_BYTES = 1536 << 20
CONFIG = "windows-x64-msvc-relwithdebinfo-cxx20-static-md-cfg-webtorrent-no-deprecated-v1"


def sha256(path):
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def normalized_header_sha256(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def compatibility(args):
    get = os.environ.get
    sdk = get("WindowsSDKVersion", "").strip("\\/")
    msvc = get("VCToolsVersion", "").strip("\\/")
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit) or not re.fullmatch(
        r"[0-9a-f]{40}", args.vcpkg
    ):
        raise ValueError("Expected exact libtorrent and vcpkg commits")
    if not sdk or not msvc or args.triplet != "x64-windows-static-md-release":
        raise ValueError("Missing or incompatible Windows toolchain")
    return {
        "schema": 1,
        "commit": args.commit,
        "vcpkg": args.vcpkg,
        "triplet": args.triplet,
        "config": CONFIG,
        "msvc": msvc,
        "sdk": sdk,
        "boost_version_header": normalized_header_sha256(args.boost / "boost/version.hpp"),
        "asio_reactor": normalized_header_sha256(args.boost / "boost/asio/detail/impl/select_reactor.ipp"),
    }


class NoCrossOriginCredentials(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Unexpected non-HTTPS artifact redirect")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and urlsplit(newurl).netloc != urlsplit(req.full_url).netloc:
            redirected.remove_header("Authorization")
        return redirected


def open_api(path):
    headers = {"Accept": "application/vnd.github+json", "Accept-Encoding": "identity"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    return build_opener(NoCrossOriginCredentials()).open(
        Request(API + path, headers=headers), timeout=25
    )


def api_json(path):
    with open_api(path) as response:
        return json.load(response)


def find_artifact(commit):
    # Production installs can originate from a human push or the explicit
    # post-sync dispatch. Exact branch, commit, conclusion, artifact name and
    # compatibility/digest validation still apply; PR merge artifacts are excluded.
    params = urlencode(dict(branch=BRANCH, status="success",
                            head_sha=commit, per_page=20))
    for run in api_json(f"/actions/workflows/{WORKFLOW}/runs?{params}")["workflow_runs"]:
        if (
            (run["head_sha"], run["head_branch"], run["conclusion"])
            != (commit, BRANCH, "success")
            or run["event"] not in {"push", "workflow_dispatch"}
        ):
            continue
        run_id = int(run["id"])
        artifacts = api_json(f"/actions/runs/{run_id}/artifacts?per_page=50")["artifacts"]
        matches = [
            art for art in artifacts
            if art["name"] == f"qbittorrent-libtorrent-install-x64-{commit}" and not art["expired"]
        ]
        if len(matches) == 1:
            return run_id, matches[0]
    raise ValueError("No successful canonical push or post-sync build has a compatible artifact candidate")


def extract_verified(archive, expected, out):
    with ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > 25000 or sum(m.file_size for m in members) > MAX_EXTRACTED_BYTES:
            raise ValueError("Install archive exceeds extraction limits")
        manifest = z.getinfo(MANIFEST)
        if manifest.file_size > 8192 or json.loads(z.read(manifest)) != expected:
            raise ValueError("Artifact compatibility manifest does not match this build")
        names = set()
        for entry in members:
            raw = entry.filename.rstrip("/")
            name = PurePosixPath(raw)
            if (
                not name.parts or name.is_absolute()
                or any(x in ("", ".", "..") for x in raw.split("/"))
                or "\\" in raw or ":" in raw
                or stat.S_ISLNK(entry.external_attr >> 16)
                or (raw != MANIFEST and name.parts[0] not in {"lib", "include", "share", "bin"})
                or raw.casefold() in names
            ):
                raise ValueError("Unexpected install archive entry")
            names.add(raw.casefold())
        if not {"lib/torrent-rasterbar.lib",
                "lib/cmake/libtorrentrasterbar/libtorrentrasterbarconfig.cmake"} <= names:
            raise ValueError("Missing libtorrent library or CMake package")
        z.extractall(out)


def reuse(expected, install):
    run_id, artifact = find_artifact(expected["commit"])
    digest = artifact.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or artifact["size_in_bytes"] > MAX_DOWNLOAD_BYTES:
        raise ValueError("Missing artifact digest or invalid archive size")
    install.parent.mkdir(parents=True, exist_ok=True)
    if install.exists():
        raise ValueError("Refusing to replace an existing install directory")
    with tempfile.TemporaryDirectory(dir=install.parent) as temp:
        temp = Path(temp)
        archive = temp / "install.zip"
        with open_api(f"/actions/artifacts/{int(artifact['id'])}/zip") as source:
            with archive.open("wb") as target:
                total = 0
                while data := source.read(1 << 20):
                    total += len(data)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise ValueError("Download exceeds archive size limit")
                    target.write(data)
        if f"sha256:{sha256(archive)}" != digest:
            raise ValueError("Artifact archive digest does not match GitHub")
        stage = temp / "install"
        extract_verified(archive, expected, stage)
        shutil.move(stage, install)
    print(f"Reused verified libtorrent {expected['commit']} from run {run_id}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("record", "key", "reuse"))
    p.add_argument("--commit", required=True)
    p.add_argument("--vcpkg", required=True)
    p.add_argument("--triplet", required=True)
    p.add_argument("--boost", required=True, type=Path)
    p.add_argument("--install", required=True, type=Path)
    args = p.parse_args()
    try:
        expected = compatibility(args)
        if args.mode == "record":
            (args.install / MANIFEST).write_text(json.dumps(expected, sort_keys=True), encoding="utf-8")
        elif args.mode == "key":
            encoded = json.dumps(expected, sort_keys=True).encode()
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                print(f"key={hashlib.sha256(encoded).hexdigest()}", file=handle)
        else:
            reuse(expected, args.install)
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                print("reused=true", file=handle)
    except (OSError, URLError, ValueError, KeyError, BadZipFile, RuntimeError) as exc:
        if args.mode != "reuse":
            raise
        # No partial install is promoted. The existing source build stays authoritative.
        msg = " ".join(str(exc).splitlines())
        print(f"Compatible libtorrent artifact unavailable; building from source ({msg[:180]}).")


if __name__ == "__main__":
    main()
