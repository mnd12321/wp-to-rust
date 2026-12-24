"""The dry run and the committed increment must differ only at the transaction end."""

import unittest
from unittest.mock import Mock, patch

from bundle import apply_bundle, stage, transaction
from target import TransferError


def example():
    folder = "/wp-content/uploads/2025/01/"
    photo = dict(
        id=5,
        path=folder + "a.jpg",
        thumb=folder + "a-480x320.jpg",
        height=800,
        width=1200,
        created="2025-01-02T01:00:00Z",
    )
    return [{"id": 42, "text": "원고\n\\.\n이어서"}], [dict(article=42, total=0, items=[])], [photo]


class Transactions(unittest.TestCase):
    def test_single_scope_and_default_rollback(self):
        dry = transaction(*example())
        self.assertEqual(dry.count("\nBEGIN;\n"), 1)
        self.assertEqual(dry.count("\nROLLBACK;"), 1)
        self.assertEqual(dry.count("COPY raw FROM STDIN;"), 3)
        self.assertEqual(dry.count("DROP TABLE pg_temp."), 3)
        self.assertNotIn("\nCOMMIT;", dry)
        self.assertNotIn("원고", dry)
        self.assertEqual(dry.count("\n\\.\n"), 3)
        self.assertEqual(
            transaction(*example(), commit=True), dry.removesuffix("ROLLBACK;\n") + "COMMIT;\n"
        )

    def test_insert_search_proof_before_approvals_and_reject_unrelated_proofs(self):
        a, t, p = example()
        a[0].update(path="/news/story/", hash="f" * 64)
        ref = dict(
            article=42,
            path=a[0]["path"],
            source=a[0]["hash"],
            proof="e" * 64,
            defaults={"seoDescription": "기존 공개 설명"},
            review=False,
            picture=None,
        )
        a[0]["reference"] = ref
        dry = transaction(a, t, p)
        self.assertEqual(dry.count("COPY raw FROM STDIN;"), 4)
        self.assertIn("INSERT INTO wp_search_reference", dry)
        self.assertIn("AS appended_search_count", dry)
        self.assertNotIn("기존 공개 설명", dry)
        self.assertEqual(dry.replace("ROLLBACK;", "COMMIT;"), transaction(a, t, p, commit=True))
        for bad in (
            dict(article=41),
            dict(path="/other/"),
            dict(source="0" * 64),
            dict(defaults={"seoTitle": "임의 제목"}),
            dict(review=True),
        ):
            a[0]["reference"] = dict(ref, **bad)
            with self.assertRaises(TransferError):
                transaction(a, t, p)

    def test_pinned_append_guard_is_inside_transaction(self):
        trial = transaction(*example(), expect=(17, 1))
        self.assertIn(
            "LOCK TABLE articles,media,reader_freshness IN SHARE ROW EXCLUSIVE MODE NOWAIT", trial
        )
        self.assertLess(trial.index("BEGIN;"), trial.index("LOCK TABLE"))
        self.assertLess(trial.index("LOCK TABLE"), trial.index("COPY raw"))
        self.assertIn("IS DISTINCT FROM 17", trial)
        self.assertEqual(
            transaction(*example(), expect=(17, 1), commit=True),
            trial.removesuffix("ROLLBACK;\n") + "COMMIT;\n",
        )
        for invalid in [(True, 1), (0, 0), (-1, 1), (1, True), (4, 2), ("1);", 0)]:
            with self.assertRaises(TransferError):
                transaction(*example(), expect=invalid)
        for invalid in (None, 0, True, "42);", 200000000):
            with self.assertRaises(TransferError):
                transaction([{"id": invalid}], [dict(article=invalid)], example()[2], expect=(17, 1))

    def test_wrong_records_never_reach_sql(self):
        a, t, p = example()
        target = Mock()
        for posts, threads, assets, commit in [
            (a, t, p, 1),
            (a, [], p, False),
            (a, [dict(t[0], article=43)], p, True),
            (a, t, [], True),
            ([], t, p, True),
            (a * 501, t * 501, p, True),
        ]:
            with self.assertRaises(TransferError):
                apply_bundle(target, posts, threads, assets, commit=commit)
        target.sql.assert_not_called()

    def test_refuse_unlisted_stage_or_transaction_drift(self):
        with self.assertRaises(TransferError):
            stage("other.sql", [1])
        for bad in ["ROLLBACK;", "COMMIT;", "CREATE TEMP TABLE other(line int);"]:
            with patch(
                "bundle.bind_rows",
                return_value="-- header\nBEGIN;\nSELECT pg_advisory_xact_lock(289222750);\nCREATE TEMP TABLE raw();\nCREATE TEMP TABLE incoming();\nCREATE TEMP TABLE matched();\n"
                + bad
                + "\nCOMMIT;\n",
            ):
                with self.assertRaises(TransferError):
                    stage("assets.sql", [1])

    def test_counts_and_unclear_result(self):
        db = Mock()
        db.sql.return_value = "2\n\n1\n0"
        self.assertEqual(apply_bundle(db, *example()), (2, 1, 0))
        db.sql.return_value = "2\n1"
        with self.assertRaises(TransferError):
            apply_bundle(db, *example())
        self.assertEqual(db.sql.call_count, 2)


if __name__ == "__main__":
    unittest.main()
