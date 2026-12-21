"""One planned change of M pressure using only purchases already observed."""
from copy import copy
from hashlib import sha256
from pathlib import Path

from design.graded_bridge import binding
from design.graded_equal_cost import EqualCost, require


SWITCH = 750
MODES = {'off': (False, False), 'early': (True, False),
         'late': (False, True), 'on': (True, True)}


def enabled(mode, paid_ticks):
    require(mode in MODES and type(paid_ticks) is int and 120 <= paid_ticks < 3000,
            'pressure_timing')
    return MODES[mode][int(paid_ticks >= SWITCH)]


class PressureTiming(EqualCost):
    """Freeze the setting for a whole M decision even if its payment crosses 150."""
    def __init__(self, protocol, seed, frozen, mode, *, role='development'):
        require(mode in MODES, 'pressure_mode')
        super().__init__(protocol, seed, frozen, MODES[mode][0], role=role)
        self.mode = mode
        self.source = binding(self.rule, self.pressure, dict(
            base=self.source, mode=mode, switch=SWITCH,
            code=sha256(Path(__file__).read_bytes()).hexdigest()), seed)

    def _pick_m(self, mem, values, tools):
        _, _, m, e = values
        # A per-call view keeps the registered controller immutable across replays.
        current = copy(self)
        current.pressure = enabled(self.mode, len(m) + 5 * len(e))
        return EqualCost._pick_m(current, mem, values, tools)
