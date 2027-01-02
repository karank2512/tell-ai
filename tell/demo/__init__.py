"""The offline synthetic demo: invented inputs replayed through the shipped rules (ADR 0048).

``inputs.json`` is the only hand-written data. :mod:`tell.demo.build` replays it into two dated
snapshots in the v0 JSON contract, which ship inside ``tell-mcp`` (``tell_mcp.demo``);
:mod:`tell.demo.render` turns them into static pages. No database, no network.
"""
