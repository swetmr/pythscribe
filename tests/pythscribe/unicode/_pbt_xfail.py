"""The measured V-U4 PBT divergences of the shipped runtime (plan MU0 0.4; spec 25-09-26-lib-full-unicode-strings)."""

# (family, op, host) -> (divergence, measured mismatch count, first measured witness (input, shipped, CPython)).
# Measured on main 141ef6b6, derandomized draws, node 22.15 / Bun 1.3.14 / Deno 2.9.5. Strict: an op that stops
# diverging is XPASS(strict) = RED (MU1 empties this table).
PBT_XFAIL = {
}
