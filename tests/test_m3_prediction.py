"""Trusted prediction workers must enforce a limit before serving a model."""
import math
import unittest
from unittest.mock import patch, Mock

from src import m3_prediction as mp
from src.m1 import Unresolved


class BoundedPredictionTests(unittest.TestCase):
    def test_bounded_worker_and_zero_allowance(self):
        model = dict(kind='constant', constant=0.25)
        self.assertRaises(Unresolved, mp.predict_bounded, model, [[0.1]], 0.99)
        receipt = mp.predict_bounded(model, [[0.1], [0.2]], 10.5)
        self.assertEqual(receipt['values'], [0.25, 0.25])
        self.assertTrue(math.isfinite(receipt['cpu']) and 0 <= receipt['cpu'] <= 10)

    def test_windows_without_job_limit_cannot_serve_predictions(self):
        pipe = Mock()
        with patch.object(mp, 'os') as system, patch.object(
                mp, '_windows_process_limit', side_effect=OSError) as limit:
            system.name = 'nt'
            mp.worker(pipe, dict(kind='constant', constant=1), [[0.1]], 10)
            limit.assert_called_once_with(10)
        pipe.send.assert_called_once_with(dict(error='trusted_prediction_failure'))
        pipe.close.assert_called_once()

    def test_over_budget_receipt_is_rejected(self):
        pipe = Mock()
        with patch.object(mp, 'os') as system, patch.object(mp, '_windows_process_limit'), \
                patch.object(mp.time, 'process_time', return_value=11.0):
            system.name = 'nt'
            mp.worker(pipe, dict(kind='constant', constant=1), [[0.1]], 10)
        pipe.send.assert_called_once_with(dict(error='trusted_prediction_failure'))
