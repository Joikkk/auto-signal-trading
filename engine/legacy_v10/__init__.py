"""
Frozen copy of the ORIGINAL v1.0.0 signal algorithm (repo commit f254ab1, 20 Dec 2026, before the
M1-M6 evaluation work and the B/S/T/R/V/SC v1.1 rewrite). Files are copied verbatim; only the
`engine.indicators.*` / `engine.strategies.*` imports point to this package so later changes to the
shared modules can never alter it. `params_v1_0_0.yaml` is the strategy_params.yaml of that commit.

Used live ONLY for crypto intraday (`legacy_intraday` in strategy_params.yaml). Do not edit these files;
to change the intraday logic, copy them into a new version instead.
"""
