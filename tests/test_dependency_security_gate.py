from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from tools.dependency_security_gate import inventory, classify, evaluate, LOCKS, next_cursor


class DependencySecurityTests(unittest.TestCase):
    def lock_root(self, root, content):
        root = Path(root)
        for name in LOCKS:
            (root / name).write_text(content)
        return root

    def test_exact_inventory_and_all_platform_markers(self):
        with TemporaryDirectory() as d:
            root = self.lock_root(d, "Some_Pkg==1.2.3 ; sys_platform == 'darwin' \\\n    --hash=sha256:"+"a"*64+"\n")
            pairs, hashes = inventory(root)
            self.assertEqual(pairs,[("some-pkg","1.2.3")])
            self.assertEqual(set(hashes),LOCKS)
            (root/"requirements-extra-lock.txt").write_text("extra==2.0 \\\n    --hash=sha256:"+"b"*64+"\n")
            self.assertEqual(len(inventory(root)[0]),2)

    def test_unpinned_missing_and_unterminated_are_rejected(self):
        with TemporaryDirectory() as d:
            root = self.lock_root(d,"x>=1\n")
            with self.assertRaises(ValueError): inventory(root)
            root = self.lock_root(d,"x==1 \\\n")
            with self.assertRaises(ValueError): inventory(root)
            root = self.lock_root(d,"x==1 \\\n    --hash=sha256:"+"c"*64+"\n")
            (root/next(iter(LOCKS))).unlink()
            with self.assertRaises(ValueError): inventory(root)

    def test_advisory_per_version_paged_and_withdrawn(self):
        calls=[]
        def fetch(p,v,page):
            calls.append((p,v,page))
            return [{"ghsa_id":"GHSA-abcd-efgh-ijkl","severity":"high","withdrawn_at":None},
                    {"ghsa_id":"GHSA-abcd-efgh-mnop","severity":"critical","withdrawn_at":"2026-01-01T00:00:00Z"}], None
        rows=classify([("p","2")],fetch)
        self.assertEqual(calls,[("p","2",None)])
        self.assertEqual(rows,[{"package":"p","version":"2","ghsa":"GHSA-abcd-efgh-ijkl","severity":"high"}])

    def test_fail_closed_on_network_or_wrong_schema(self):
        def fail(*a): raise OSError("offline")
        for fn in (fail,lambda *a: ({},None),lambda *a: ([{"ghsa_id":"invalid"}],None),lambda *a: ([{"ghsa_id":"GHSA-abcd-efgh-ijkl","severity":"bogus","withdrawn_at":None}],None)):
            with self.assertRaises((ValueError,OSError)): classify([("p","1")],fn)

    def test_exact_exception_expiry_and_unknown_block(self):
        base={"package":"p","version":"2","ghsa":"GHSA-abcd-efgh-ijkl","severity":"high"}
        low=base|{"severity":"low"}; unknown=base|{"version":"3","severity":"unknown"}
        today=date(2026,12,25)
        valid={"package":"p","version":"2","ghsa":base["ghsa"],"expires":"2026-12-26","reason":"reviewed","issue":"#64"}
        self.assertEqual(evaluate([base,low,unknown],[],today),[base,unknown])
        self.assertEqual(evaluate([base,low,unknown],[valid],today),[unknown])
        for bad in (valid|{"expires":"2026-12-24"},valid|{"issue":"none"},valid|{"reason":""}):
            with self.assertRaises(ValueError): evaluate([base],[bad],today)

    def test_pagination_continues_and_duplicate_fails(self):
        sample=[{"ghsa_id":f"GHSA-{i:04d}-abcd-efgh","severity":"medium","withdrawn_at":None} for i in range(100)]
        calls=[]
        def fetch(p,v,page):
            calls.append(page)
            return (sample,"cursor") if page is None else ([],None)
        self.assertEqual(len(classify([("p","1")],fetch)),100)
        self.assertEqual(calls,[None,"cursor"])
        with self.assertRaises(ValueError): classify([("p","1")],lambda *a:(sample,"cursor"))


    def test_link_cursor_does_not_change_host_or_query(self):
        self.assertEqual(next_cursor('<https://api.github.com/advisories?after=hello>; rel="next"'),"hello")
        self.assertIsNone(next_cursor(None))
        for link in ('<https://evil.example/advisories?after=x>; rel="next"',
                     '<https://api.github.com/other?after=x>; rel="next"',
                     '<https://api.github.com/advisories?page=2>; rel="next"'):
            with self.assertRaises(ValueError): next_cursor(link)


    def test_release_workflows_gate_both_public_routes(self):
        root = Path(__file__).resolve().parent.parent
        for name, resolve, next_job in (("build","plan","build"),("container","resolve","validate")):
            text=(root/".github/workflows"/(name+".yml")).read_text(encoding="utf-8")
            section=text.split("  preflight:",1)[1].split("\n  "+next_job+":",1)[0]
            self.assertIn("steps."+resolve+".outputs.source_sha",section)
            self.assertIn('test "$(git rev-parse HEAD)" = "$SOURCE"',section)
            self.assertIn('dependency_security_gate.py --root . --source-sha "$SOURCE"',section)
            self.assertIn("steps."+resolve+".outputs.publish == 'true'",section)
            if name=="build": self.assertIn("inputs.publish_dev == true",section)
            self.assertIn("  "+next_job+":\n    needs: preflight",text)
        ci=(root/".github/workflows/ci.yml").read_text()
        self.assertIn('  dependency-security:',ci)
        self.assertIn('--source-sha "$GITHUB_SHA"',ci)
        self.assertNotIn('continue-on-error:',ci.split("  dependency-security:",1)[1].split("  tests:",1)[0])

if __name__=="__main__": unittest.main()
