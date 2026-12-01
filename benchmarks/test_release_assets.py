from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.release_assets import verify


class ReleaseAssetTests(unittest.TestCase):
    def test_checks_uploaded_assets_and_resolved_source_commit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            approved, downloaded = root / "approved", root / "download"
            approved.mkdir()
            downloaded.mkdir()
            tag, commit = "v0.1.0a9", "a" * 40
            wheel = "verify_anything-0.1.0a9-py3-none-any.whl"
            source = "verify_anything-0.1.0a9.tar.gz"
            files = {wheel: b"wheel", source: b"source"}
            files["SHA256SUMS"] = "".join(f"{sha256(data).hexdigest()}  {name}\n"
                                          for name, data in files.items()).encode()
            for name, data in files.items():
                for directory in (approved, downloaded):
                    (directory / name).write_bytes(data)
            assets = [{"name": name, "state": "uploaded", "size": len(data), "digest": f"sha256:{sha256(data).hexdigest()}"}
                      for name, data in files.items()]
            assets.append({"name": "optional-demo.zip"})
            base = {"tagName": tag, "targetCommitish": commit, "isDraft": True, "isPrerelease": True, "assets": assets}
            options = {"tag": tag, "commit": commit, "draft": True}
            self.assertEqual(set(verify(base, approved, downloaded, **options)["assets"]), set(files))
            published = base | {"isDraft": False, "targetCommitish": "main"}
            self.assertFalse(verify(published, approved, downloaded,
                                    **(options | {"draft": False, "tag_commit": commit}))["draft"])

            for change, expected in (
                ({"targetCommitish": "b" * 40}, "different source commit"),
                ({"assets": assets[1:]}, "exactly one asset"),
                ({"assets": [*assets, assets[0]]}, "exactly one asset"),
                ({"assets": [assets[0] | {"state": "starter"}, *assets[1:]]}, "metadata differs"),
                ({"assets": [assets[0] | {"digest": "sha256:" + "f" * 64}, *assets[1:]]}, "metadata differs"),
                ({"assets": [assets[0] | {"size": len(files[wheel]) + 1}, *assets[1:]]}, "metadata differs"),
            ):
                with self.subTest(error=expected), self.assertRaisesRegex(ValueError, expected):
                    verify(base | change, approved, downloaded, **options)
            with self.assertRaisesRegex(ValueError, "public tag resolves to a different source"):
                verify(published, approved, downloaded, **(options | {"draft": False, "tag_commit": "b" * 40}))

            (downloaded / wheel).write_bytes(b"substituted")
            with self.assertRaisesRegex(ValueError, "downloaded bytes differ"):
                verify(base, approved, downloaded, **options)
            (downloaded / wheel).write_bytes(files[wheel])
            unrelated_sums = b"wrong"
            for directory in (approved, downloaded):
                (directory / "SHA256SUMS").write_bytes(unrelated_sums)
            altered = deepcopy(base)
            altered["assets"][2] |= {"size": len(unrelated_sums), "digest": f"sha256:{sha256(unrelated_sums).hexdigest()}"}
            with self.assertRaisesRegex(ValueError, "SHA256SUMS does not describe"):
                verify(altered, approved, downloaded, **options)
