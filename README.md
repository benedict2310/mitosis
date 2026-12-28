# Mitosis

A cluster that forks, moves and rewinds running [BloodOS](https://github.com/x-ryoppippi/bloodos) machines, written in [Blood](https://github.com/anomalyco/blood). The full plan is in [docs/design.md](docs/design.md).

The fork engine (step 1) works on one machine. Nodes, moving machines and the control plane are not built yet.

## Try it

You need Linux, Blood 0.0.25, and Clang and lld 18 or 21.

```sh
blood build mitosis.main --release -o build/mitosis
./build/mitosis --kernel guest/kernel.elf --app guest/rare_window.elf
```

This boots one BloodOS machine and freezes it halfway through typing `app`. It then forks 10,000 machines, each of which receives the rest of the command at a different time. One of them crashes:

```text
10000 futures in 784 ms: 9999 passed, 1 did not
future 9828: failed at clock 78009736
```

Replay that crash 100 times and compare all memory, CPU and device state:

```sh
./build/mitosis --kernel guest/kernel.elf --app guest/rare_window.elf --replay 9828
```

Run `guest/rare_window_fixed.elf` to see every future pass. By default, a future's memory is freed as soon as it finishes. Add `--hold` to keep all of them in memory until the last one finishes. The exit code is 0 when every future passes or every replay matches, 1 when not, and 2 on an error.

## Layout

| Path | Contents |
|---|---|
| `engine/src` | The engine and command line |
| `engine/c/guest.c` | Copy-on-write guest memory, which needs `mmap` |
| `vendor/bloodos` | Pinned BloodOS interpreter |
| `guest` | Kernel and demo app images, with the app sources |

The images were built from BloodOS commit `adee70b`. To rebuild an app, run this from a BloodOS checkout:

```sh
nix run . -- build path/to/rare_window.blood -o rare_window.elf
```

## Checks

```sh
blood test && blood check && blood lint
```

Use trusted guests only. Blood is early pre-alpha, and we do not claim that a hostile guest is contained.
