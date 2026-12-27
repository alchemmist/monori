# Copyright (c) 2026
import unittest

from maintainability import analyze, clones, complexity, debt


class RegressionTests(unittest.TestCase):
    def test_scoped_scores(self):
        for path, code in [
            ("a.rs", b"fn f() { if a && b {} }"),
            ("a.ts", b"const f = () => a && b ? 1 : 0;"),
            ("a.tsx", b"function F() { return a && b ? <p/> : null; }"),
            ("a.py", b"def f():\n if a and b: return 1"),
        ]:
            self.assertEqual(list(analyze(path, code)[0].values()), [(3, 1)])

    def test_ratchet(self):
        def version(n):
            return {"a.py": analyze("a.py", b"def f():\n def g():\n" + b"  if a: pass\n" * n)}

        self.assertEqual(debt(version(11)), 2)
        self.assertFalse(list(complexity(version(12), version(11))))
        self.assertEqual(len(list(complexity(version(10), version(11)))), 1)

    def test_cross_file_clone(self):
        body = b"".join(f"x{i} = a + {i}\n".encode() for i in range(20))
        before = {"z.py": analyze("z.py", body)}
        after = {**before, "a.py": analyze("a.py", b"# note\n" + body)}
        self.assertEqual([item[:2] for item in clones(before, after)], [("a.py", 2)])
        self.assertFalse(list(clones(after, after)))
        self.assertFalse(list(clones(after, before)))


if __name__ == "__main__":
    unittest.main()
