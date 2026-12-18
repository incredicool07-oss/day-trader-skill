"""Phase 1.1 test helper.

The account template now carries a safety margin (20 % of the drawdown and of
the daily limit kept unused), a cap of contracts per trade and a minimum stop
distance, and an itemised cost model. The Phase 0 and Phase 1 tests check the BASE sizing arithmetic
(drawdown left, daily limit, 10 % of the buffer, costs), so they pin the policy
they were written for with base_formula(). The new protections have their own
tests in test_phase11_*.py, run on the template as it is.
"""

import copy

# The cost form the Phase 0 and Phase 1 numbers were computed with: $1.00 round turn
# for micros, $5.00 for minis, 2 slippage ticks, all counted once.
BASE_COSTS = {"MNQ": {"commission_round_turn": "1.00", "slippage_ticks": 2},
              "MES": {"commission_round_turn": "1.00", "slippage_ticks": 2},
              "NQ": {"commission_round_turn": "5.00", "slippage_ticks": 2},
              "ES": {"commission_round_turn": "5.00", "slippage_ticks": 2}}


def base_formula(rules):
    r = copy.deepcopy(rules)
    r["risk_policy"]["safety_margin_pct"] = "0"
    r.pop("max_contracts_per_trade", None)
    r.pop("min_stop_ticks", None)
    r["costs"] = copy.deepcopy(BASE_COSTS)
    return r


def base_config(doc):
    d = copy.deepcopy(doc)
    d["accounts"] = [base_formula(a) for a in d["accounts"]]
    d.setdefault("portfolio_limits", {})["max_joint_day_loss_usd"] = None   # the joint guard is tested on its own
    return d
