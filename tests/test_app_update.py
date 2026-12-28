"""Offline release contract and portable upgrade tests."""
from pathlib import Path
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from perch import app_update as u, apply_update as worker


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        p = patch.dict(os.environ, PERCH_DATA_DIR=str(self.root))
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(u, "APP_VERSION", "2.1.0")
        p.start()
        self.addCleanup(p.stop)

    def test_quiet_and_ignore(self):
        with patch.object(u, "latest", return_value=("2.10.0",)) as latest:
            self.assertTrue(u.handle({"action":"auto"})["newer"])
            u.handle({"action":"auto"})
            self.assertEqual(latest.call_count, 1)
            self.assertTrue(u.handle({"action":"ignore","version":"2.10.0"})["ignored"])
            self.assertTrue(u.handle({"action":"check"})["ignored"])
            latest.return_value = ("2.11.0",)
            self.assertFalse(u.handle({"action":"check"})["ignored"])
            u.handle({"action":"off"})
            count = latest.call_count
            for action in ("auto","check","status"):
                self.assertTrue(u.handle({"action":action})["off"])
            self.assertEqual(count,latest.call_count)
            self.assertFalse(u.handle({"action":"on"})["off"])
            self.assertEqual(count+1,latest.call_count)

    def test_no_downgrade_or_beta(self):
        for tag in ("2.0.0","2.1.0"):
            with patch.object(u, "latest", return_value=(tag,)):
                self.assertFalse(u.handle({"action":"check"})["newer"])
        for tag in ("2.0.0-beta.1","2.0", "2.1.0/../x","9.0.0 "):
            with self.assertRaises(ValueError):
                u.version(tag)
        for url in ("http://github.com/","https://github.com.other.org","https://host.invalid"):
            self.assertFalse(u.trusted(url))

    def test_api_contract(self):
        a = dict(name=u.ASSET,browser_download_url=u.BASE+"2.2.0/"+u.ASSET, digest="sha256:"+"a"*64,size=1024)
        obj = dict(tag_name="v2.2.0",draft=False,prerelease=False,assets=[a])
        with patch.object(u,"fetch",side_effect=lambda *_:io.BytesIO(json.dumps(obj).encode())):
            self.assertEqual(u.latest()[0],"2.2.0")
            obj["prerelease"]=True
            with self.assertRaises(ValueError): u.latest()
            obj["prerelease"]=False
            a["digest"]=""
            with self.assertRaises(ValueError): u.latest()

    def test_fallback(self):
        sums = ("a"*64+"  Perch-win-x64-v2.3.0.zip\n"+"a"*64+"  "+u.ASSET+"\n").encode()
        with patch.object(u, "fetch", side_effect=[OSError(),io.BytesIO(sums)]):
            self.assertEqual(u.latest()[0],"2.3.0")
        with patch.object(u, "fetch", side_effect=[OSError(),io.BytesIO(b"b"+sums[1:])]):
            with self.assertRaises(ValueError): u.latest()
        with patch.object(u, "fetch", side_effect=OSError()):
            self.assertTrue(u.handle({"action":"check"})["error"])

    def test_fail_closed(self):
        (self.root/"Perch.exe").write_bytes(b"original")
        with patch.object(u,"fetch",return_value=io.BytesIO(b"abc")):
            with self.assertRaises(ValueError): u.prepare(self.root,("2.2.0","", "0"*64,3))
        self.assertEqual(list(self.root.iterdir()),[self.root/"Perch.exe"])
        (self.root/".git").mkdir()
        with self.assertRaises(ValueError): u.check_tree(self.root)

    def test_unsafe_zip(self):
        for entry in ("Perch/data/settings.json","Perch/perch/../user","Perch/ui/x:abc","root/a"):
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z: z.writestr(entry,b"x")
            with self.assertRaises(ValueError): u.unpack(buf,self.root,"2.3.0")

    def test_rollback(self):
        self.assertEqual(u.PRODUCT,worker.PRODUCT)
        for mode in ("middle","startup","success"):
            root=self.root/mode
            work=root/"test"
            new=work/"Perch"
            new.mkdir(parents=True)
            for name in worker.PRODUCT:
                (root/name).write_text("old")
                (new/name).write_text("new")
            for name in ("data","portable.flag","settings.json","config.json"):
                (root/name).write_text("mine")
            def start(_):
                if mode=="startup": raise RuntimeError()
            if mode=="middle": (new/"runtime").unlink()
            if mode=="success":
                worker.apply(root,work,start)
                self.assertEqual((work/"previous"/"Perch.exe").read_text(),"old")
            else:
                with self.assertRaises((ValueError,RuntimeError)): worker.apply(root,work,start)
            for name in worker.PRODUCT:
                self.assertEqual((root/name).read_text(),"new" if mode=="success" else "old")
            for name in ("data","portable.flag","settings.json","config.json"):
                self.assertEqual((root/name).read_text(),"mine")


if __name__ == "__main__":
    unittest.main(verbosity=2)
