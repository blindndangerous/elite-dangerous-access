"""Layered read-only native memory inspection package for Elite Dangerous.

Subpackages (strict acyclic DAG):
- ``native.collector``: C++ read-only collector and bounded packet transport.
- ``native.core``: Build profiles, singleton vtable recipes, Cobra memory primitives,
  component pool resolver, DataStore/Status/Localisation engines, and token cleaners.
- ``native.hubs``: Single-hub runtime architecture (``scaleform``, ``ui_root``,
  ``ship_state``, ``data_flow``, ``universe``) plus per-feature ``build_support``.
- ``native.re``: Private offline/live reverse-engineering tools (excluded from public
  exports and portable releases).
- ``native.tests``: Offline unit tests, synthetic fixtures, and architecture invariants.
"""
