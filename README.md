# Mitosis

A cluster that forks, moves and rewinds running [BloodOS](https://github.com/x-ryoppippi/bloodos) machines, written in [Blood](https://github.com/anomalyco/blood). The full plan is in [docs/design.md](docs/design.md).

Machines can fork, move between nodes, and restart on another node when theirs dies, and one command spreads a fork across all nodes. All of this has been tested between a Mac and a Linux VM. The live wall for the demo is not built yet.

## Try it

You need Linux, Blood 0.0.25, and Clang and lld 18 or 21.

```sh
blood pkg fetch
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

## Move a machine

Start a directory, which records who owns each machine, and two nodes:

```sh
./build/mitosis directory --listen 127.0.0.1:7100 --state owners &
./build/mitosis node --listen 127.0.0.1:7101 --directory 127.0.0.1:7100 &
./build/mitosis node --listen 127.0.0.1:7102 --directory 127.0.0.1:7100 &
```

Boot a machine on the first node, type half a command, move it, and finish the command on the second:

```sh
./build/mitosis start --node 127.0.0.1:7101 --kernel guest/kernel.elf --app guest/rare_window_fixed.elf shop
./build/mitosis type --node 127.0.0.1:7101 shop ap
./build/mitosis move --node 127.0.0.1:7101 shop --to 127.0.0.1:7102
./build/mitosis type --node 127.0.0.1:7102 shop p --enter
./build/mitosis console --node 127.0.0.1:7102 shop
```

`scripts/check_move.sh build/mitosis` does this and also kills the first node after the move.

To use more than one computer, create two secrets. Give the directory and every node the first with `--node-token-file`, and every node the second with `--user-token-file`. Users pass the second with `--token-file`. A user can start, type into, read and move machines, but cannot change ownership or send a node a machine directly. Without both secrets, a node only accepts connections from its own computer.

The secrets stop callers who do not have them, but traffic is not encrypted and old messages can be sent again, so use a private network or WireGuard. Every node must run the same `mitosis` file, because a saved machine only loads in the build that made it.

Keep the directory's `--state` file. Without it, the directory forgets who owns what.

A machine only moves to a node that is live, which the directory decides. If other nodes reach a node at another address than the one it listens on, give it that address with `--advertise`.

## Fork across nodes

With a directory and any number of nodes running, start a machine that has the planted bug, type half a command, and fork it:

```sh
./build/mitosis start --node 127.0.0.1:7101 --kernel guest/kernel.elf --app guest/rare_window.elf buggy
./build/mitosis type --node 127.0.0.1:7101 buggy ap
./build/mitosis fork --node 127.0.0.1:7101 buggy
```

This runs 10,000 futures across all live nodes, reports the one that crashes, and replays it on each node. The original machine goes on undisturbed. `scripts/check_swarm.sh build/mitosis` does this with four nodes and kills one and freezes another partway through a larger swarm.

## Lose a node

Each node sends a copy of its changed machines to the directory every 5 seconds. If a node goes silent for 20 seconds, the other nodes restart its machines from those copies. Work since the last copy is lost.

A node that cannot reach the directory pauses its machines before those 20 seconds are up, so a machine never runs in two places. They go on when the directory answers again, unless another node has taken them over. Do not pause a node's virtual machine or restore it from a snapshot while other nodes are running: it cannot tell that time has passed.

`scripts/check_node_failure.sh build/mitosis` kills one node and freezes another to show this.

## Test

```sh
blood test --release --timeout=300
```

The model check explores millions of states, so it needs the release build and the longer limit.

## Layout

| Path | Contents |
|---|---|
| `engine/src` | The engine, nodes, directory and command line |
| `engine/src/ownership.blood` | The rules for who may run a machine, and their model check beside it |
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
