import unittest

from evaluation.provider import wording


class WordingTests(unittest.TestCase):
    def test_expansions_and_known_edits(self):
        reference = 'Dr. Vela paid $12. The gate stayed open.'
        clean = 'Doctor Vela paid twelve dollars. The gate stayed open.'
        cases = [
            (clean, (0, 0, 0)),
            (clean.replace(' stayed', ''), (1, 0, 0)),
            (clean.replace('gate ', 'gate really '), (0, 1, 0)),
            (clean + ' The gate stayed open.', (0, 4, 0)),
            (clean.replace('open', 'closed'), (0, 0, 1)),
        ]
        for transcript, expected in cases:
            with self.subTest(transcript=transcript):
                score = wording(reference, transcript)
                self.assertEqual(tuple(score[k] for k in ('omission', 'insertion', 'substitution')), expected)
                self.assertEqual(score['wer'], sum(expected) / 9)

    def test_timing_scores_errors_and_missing_seam_anchor(self):
        from evaluation.provider import timing

        manual = {'a': [100, 300], 'b': [400, 600], 'seam': [1000, 1200]}
        predicted = {'a': [120, 340], 'b': [350, 610], 'seam': None}
        self.assertEqual(timing(manual, predicted), {
            'sampled': 3, 'matched': 2, 'missing': ['seam'],
            'start_median_ms': 35, 'start_p95_ms': 50,
            'end_median_ms': 25, 'end_p95_ms': 40,
            'start_delta_ms': {'a': 20, 'b': -50},
        })

    def test_chunk_plan_preserves_unicode_and_source_spans(self):
        from evaluation.provider import chunks

        source = ('Élodie.', 'Next.', 'Last.')
        plan = chunks(source, 14)
        self.assertEqual(plan, [
            {'start': 0, 'end': 7, 'text': 'Élodie.', 'utf8_bytes': 8},
            {'start': 9, 'end': 21, 'text': 'Next.\n\nLast.', 'utf8_bytes': 12},
        ])
        with self.assertRaises(ValueError):
            chunks(source, 7)
