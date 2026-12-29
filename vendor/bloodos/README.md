# Vendored BloodOS interpreter

`machine/` comes from https://github.com/x-ryoppippi/bloodos at `adee70b` (MIT, see `LICENSE`).
We changed two things, and listed the new call in `machine/package.blood`:

- `machine/src/host.blood` is new. It gives a host the guest clock, a `step_until` call and the processor's exception state.
- `run_until` in `machine/src/core.blood` stops a sleeping guest at a deadline. Upstream skips straight to the guest's next timer.
