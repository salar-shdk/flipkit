"""App list for the launcher: filtering, de-duplication, sorting (fake AppInfos)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit.launcher import Favorites, launch, list_apps  # noqa: E402


class FakeInfo:
    def __init__(self, id_, name, show=True, fail=None):
        self.id_, self.name, self.show, self.fail = id_, name, show, fail
        self.launched = 0

    def get_id(self): return self.id_
    def get_display_name(self): return self.name
    def get_name(self): return self.name
    def get_icon(self): return None

    def should_show(self):
        if self.show is None:
            raise RuntimeError("broken .desktop")
        return self.show

    def launch(self, uris, ctx):
        if self.fail:
            raise RuntimeError(self.fail)
        self.launched += 1


class Launcher(unittest.TestCase):
    def test_filter_dedupe_sort(self):
        apps = list_apps([FakeInfo("zed.desktop", "zed"), FakeInfo("a.desktop", "Alpha"),
                          FakeInfo("hidden.desktop", "Hidden", show=False),
                          FakeInfo("broken.desktop", "Broken", show=None),
                          FakeInfo("a.desktop", "Alpha again"), FakeInfo("", "No id"),
                          FakeInfo("b.desktop", "beta")])
        self.assertEqual([a.name for a in apps], ["Alpha", "beta", "zed"])

    def test_launch(self):
        ok_app, bad_app = list_apps([FakeInfo("ok.desktop", "Ok"),
                                     FakeInfo("bad.desktop", "Bad", fail="no such file")])[::-1]
        self.assertEqual(launch(ok_app), (True, ""))
        self.assertEqual(ok_app.info.launched, 1)
        self.assertEqual(launch(bad_app), (False, "no such file"))

    def test_favorites(self):
        path = os.path.join(tempfile.mkdtemp(), "sub", "favorites.json")
        f = Favorites(path)
        self.assertEqual(f.ids, [])
        self.assertTrue(f.toggle("b.desktop"))
        self.assertTrue(f.toggle("gone.desktop"))
        self.assertTrue(f.toggle("a.desktop"))
        self.assertFalse(f.toggle("gone.desktop"))          # removed again
        self.assertEqual(Favorites(path).ids, ["b.desktop", "a.desktop"])   # saved, in order
        apps = list_apps([FakeInfo("a.desktop", "A"), FakeInfo("b.desktop", "B")])
        self.assertEqual([e.id for e in Favorites(path).pick(apps)], ["b.desktop", "a.desktop"])
        with open(path, "w") as fh:
            fh.write("not json")
        self.assertEqual(Favorites(path).ids, [])           # a broken file is not fatal

    def test_real_system(self):
        for a in list_apps():                # whatever is installed: must not raise
            self.assertTrue(a.id and a.name)


if __name__ == "__main__":
    unittest.main(verbosity=1)
