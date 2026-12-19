"""Offline tests for the Windows libtorrent artifact handoff."""
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

SPEC = importlib.util.spec_from_file_location(
    "artifact", Path(__file__).resolve().parents[1] / ".github/scripts/libtorrent-ci-artifact.py"
)
artifact = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(artifact)


class InstallArtifactTests(unittest.TestCase):
    def test_select_only_exact_successful_push(self):
        sha = "1" * 40
        valid = dict(id=42, head_sha=sha, head_branch=artifact.BRANCH, event="push",
                     conclusion="success")
        other_runs = [dict(valid, id=1, head_sha="2" * 40),
                      dict(valid, id=2, event="pull_request"),
                      dict(valid, id=3, conclusion="failure")]
        item = dict(id=92, name=f"qbittorrent-libtorrent-install-x64-{sha}", expired=False)
        with patch.object(artifact, "api_json", side_effect=(
            {"workflow_runs": other_runs + [valid]}, {"artifacts": [item]}
        )) as api:
            self.assertEqual(artifact.find_artifact(sha), (42, item))
            self.assertIn(f"head_sha={sha}", api.call_args_list[0].args[0])
            self.assertIn("/42/artifacts", api.call_args_list[1].args[0])

    def test_select_exact_post_sync_dispatch_and_skip_unpublished_manual_build(self):
        sha = "1" * 40
        valid = dict(id=42, head_sha=sha, head_branch=artifact.BRANCH,
                     event="workflow_dispatch", conclusion="success")
        item = dict(id=92, name=f"qbittorrent-libtorrent-install-x64-{sha}", expired=False)
        with patch.object(artifact, "api_json", side_effect=(
            {"workflow_runs": [dict(valid, id=41), valid]},
            {"artifacts": []}, {"artifacts": [item]}
        )) as api:
            self.assertEqual(artifact.find_artifact(sha), (42, item))
            self.assertNotIn("event=push", api.call_args_list[0].args[0])

    def bundle(self, manifest):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as z:
            z.writestr(artifact.MANIFEST, json.dumps(manifest))
            z.writestr("lib/torrent-rasterbar.lib", b"library fixture")
            z.writestr("lib/cmake/LibtorrentRasterbar/LibtorrentRasterbarConfig.cmake", b"")
        return buf.getvalue()

    def test_extract_exact_manifest_and_digest(self):
        manifest = {"commit": "1" * 40, "asio_reactor": "patched"}
        data = self.bundle(manifest)
        metadata = dict(id=92, digest=f"sha256:{hashlib.sha256(data).hexdigest()}",
                        size_in_bytes=len(data))
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "find_artifact", return_value=(42, metadata)
        ), patch.object(artifact, "open_api", return_value=io.BytesIO(data)):
            install = Path(work) / "install"
            artifact.reuse(manifest, install)
            self.assertTrue((install / "lib/torrent-rasterbar.lib").is_file())

    def test_expanded_install_can_exceed_download_cap(self):
        manifest = {"commit": "1" * 40}
        data = self.bundle(manifest)
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "MAX_DOWNLOAD_BYTES", 8
        ), patch.object(artifact, "MAX_EXTRACTED_BYTES", 128):
            install = Path(work)
            artifact.extract_verified(io.BytesIO(data), manifest, install)
            self.assertEqual((install / "lib/torrent-rasterbar.lib").read_bytes(), b"library fixture")

    def test_expanded_install_above_cap_is_not_extracted(self):
        manifest = {"commit": "1" * 40}
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "MAX_EXTRACTED_BYTES", 8
        ):
            install = Path(work)
            with self.assertRaisesRegex(ValueError, "extraction limits"):
                artifact.extract_verified(io.BytesIO(self.bundle(manifest)), manifest, install)
            self.assertEqual(list(install.iterdir()), [])

    def test_download_cap_checks_metadata_and_stream(self):
        manifest = {"commit": "1" * 40}
        data = self.bundle(manifest)
        metadata = dict(id=92, digest=f"sha256:{hashlib.sha256(data).hexdigest()}",
                        size_in_bytes=len(data))
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "MAX_DOWNLOAD_BYTES", len(data) - 1
        ), patch.object(artifact, "find_artifact", return_value=(42, metadata)), patch.object(
            artifact, "open_api", return_value=io.BytesIO(data)
        ) as download:
            install = Path(work) / "install"
            with self.assertRaisesRegex(ValueError, "invalid archive size"):
                artifact.reuse(manifest, install)
            download.assert_not_called()
            metadata["size_in_bytes"] -= 1
            with self.assertRaisesRegex(ValueError, "Download exceeds archive size limit"):
                artifact.reuse(manifest, install)
            self.assertFalse(install.exists())

    def test_mismatched_manifest_never_promoted(self):
        actual = {"commit": "1" * 40, "asio_reactor": "unpatched"}
        data = self.bundle(actual)
        metadata = dict(id=92, digest=f"sha256:{hashlib.sha256(data).hexdigest()}",
                        size_in_bytes=len(data))
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "find_artifact", return_value=(42, metadata)
        ), patch.object(artifact, "open_api", return_value=io.BytesIO(data)):
            install = Path(work) / "install"
            with self.assertRaisesRegex(ValueError, "manifest"):
                artifact.reuse(dict(actual, asio_reactor="patched"), install)
            self.assertFalse(install.exists())

    def test_invalid_digest_never_promoted(self):
        manifest = {"commit": "1" * 40}
        data = self.bundle(manifest)
        metadata = dict(id=92, digest="sha256:" + "0" * 64, size_in_bytes=len(data))
        with tempfile.TemporaryDirectory() as work, patch.object(
            artifact, "find_artifact", return_value=(42, metadata)
        ), patch.object(artifact, "open_api", return_value=io.BytesIO(data)):
            install = Path(work) / "install"
            with self.assertRaisesRegex(ValueError, "digest"):
                artifact.reuse(manifest, install)
            self.assertFalse(install.exists())


if __name__ == "__main__":
    unittest.main()
