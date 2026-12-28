"""ShipStateHub keeps the flight-bridge caches on a build that never had ship pools."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from native.hubs.ship_state import KNOWN_SHIP_COMPONENT_POOLS_BY_BUILD, ShipStateHub

UNPORTED_BUILD = 'f' * 64


def _session(build_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        build_id=build_id,
        module_base=0x7FF600000000,
        game={'pid': 4242, 'creation': '1', 'build_id': build_id},
        closed=False,
        connection_failed=False,
    )


class ShipStateHubIdentityTests(unittest.TestCase):
    def test_unported_build_does_not_wipe_flight_caches(self) -> None:
        hub = ShipStateHub()
        radar_before = hub.radar_cache
        sess = _session(UNPORTED_BUILD)
        for _ in range(3):
            self.assertEqual(hub._ensure_identity(sess, sess.game), (False, None, None))
        # invalidate() replaces the radar cache, so the same object means no wipe happened.
        self.assertIs(hub.radar_cache, radar_before)

    def test_leaving_a_ported_build_still_clears_its_identity(self) -> None:
        ported = next(iter(KNOWN_SHIP_COMPONENT_POOLS_BY_BUILD))
        hub = ShipStateHub()
        ok, bid, _ = hub._ensure_identity(_session(ported), _session(ported).game)
        self.assertTrue(ok)
        self.assertEqual(bid, ported)
        radar_before = hub.radar_cache
        sess = _session(UNPORTED_BUILD)
        self.assertEqual(hub._ensure_identity(sess, sess.game), (False, None, None))
        self.assertIsNot(hub.radar_cache, radar_before)
        self.assertIsNone(hub._identity)


if __name__ == '__main__':
    unittest.main()
