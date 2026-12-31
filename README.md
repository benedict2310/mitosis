# Mitosis

Mitosis freezes a running machine, with its files, memory and programs, and forks it into many copies that go on from that exact moment. It is written in [Blood](https://github.com/anomalyco/blood), with a little C.

![The wall after a real run: an AI was stuck, its machine was forked into 20 copies, and copy 4 solved the problem](docs/ai-wall.png)

*A real run with Claude Sonnet 5.6. The AI was stuck after 8 commands, so its Linux machine was forked into 20 copies, each with a different approach. Copy 4 solved it, 7 minutes 41 seconds after the start, on one 8-core computer.*

> [!WARNING]
> Mitosis is an experiment. Do not use it in production, or to run programs or tasks that you do not trust. Traffic between nodes is not encrypted.

It does this with two kinds of machine:

| | Linux | [BloodOS](https://github.com/x-ryoppippi/bloodos) |
|---|---|---|
| Runs on | KVM, on x86-64 Linux | An interpreter, on x86-64 Linux |
| Fork into many copies | Yes | Yes, 10,000 in about a second |
| Go on in a chosen copy | Yes | No |
| Spread a fork over nodes | Doom only, tested with all nodes on one computer | Yes |
| Move to another node, or restart there when its node dies | No | Yes, tested between a Mac and a Linux VM |
| Try it | [An AI that repairs a program](#let-an-ai-try-many-repairs), [Doom](#play-doom-and-survive), [shell commands](#try-commands-in-copies-of-one-machine) | [Find a rare crash](#find-a-rare-crash-in-10000-futures), [a cluster](#move-a-machine) |

The first plan is in [docs/design.md](docs/design.md).

## Build

You need Linux, Blood 0.0.25, and Clang and lld 18 or 21. The Linux machines also need an x86-64 computer with `/dev/kvm`, and gcc, cpio, git, curl and unzip.

```sh
blood pkg fetch
blood build mitosis.main --release -o build/mitosis   # BloodOS machines and the cluster
blood build linux.main --release -o build/linux       # Linux machines
```

## Let an AI try many repairs

```sh
./scripts/build_shell.sh
ANTHROPIC_API_KEY=... ./agent/repair.py --task agent/tasks/orders --model MODEL
```

An AI works on a broken program in one Linux machine. If its tests still fail after 4 commands (`--alone`), the machine is forked 20 times (`--copies`) and the AI tries a different approach in each copy, for up to 6 commands (`--steps`). The tests are put back and run after every command. The first copy to pass them wins if its files also pass in a clean machine that the AI never touched, because the AI could have changed Python in its own. So a repair cannot depend on a running program or on files outside `/work`. The program and its tests share one process, so a program written to cheat could still pass: read the repair before using it. The other copies stop. The winner's files are saved to `build/repaired.tar.gz` (`--save`). Each event is printed as a line of JSON. The AI runs outside the machines, which have no network and never see the key.

To watch the attempts in a browser, keep the events in a file and give it to the wall. The wall only reads the file, so it can be started before, during or after the run. A click on a machine shows all it did. With `?replay=10` at the end of the link, the run plays again at 10 times the speed. The link has a secret in it, made anew at each start: whoever has it can read the run.

```sh
run=$(mktemp -d)/run.jsonl
python3 agent/repair.py --task agent/tasks/logs --model claude-sonnet-5-6 --alone 8 --steps 12 > "$run" &
python3 agent/wall.py "$run"
```

The file holds all that the AI and its machines printed. `mktemp -d` makes a directory that other accounts on the computer cannot read.

There are two tasks. `orders` is an order book with a few bugs, which a model may well repair without a fork. `logs` is a reader for log files whose new format is scrambled and not described anywhere. With `--alone 8 --steps 12`, Claude Sonnet 5.6 was stuck after 8 commands in both runs, and a copy then worked the format out, once with 5 copies and once with 20. The 20 copies were not faster: they shared 8 cores, and each waits for the slowest before its next command. It is not known whether forking beats letting one AI go on for longer. `agent/make_logs.py` made those files, and is the answer.

It drives `linux rack`, which runs commands in machines and forks them by JSON orders on standard input. `scripts/check_repair.py build/linux` checks the loop with a scripted model, without a key.

## Try commands in copies of one machine

This is the same without an AI: you write the commands. The machine has BusyBox and Python, and no network. Commands run as root, but without the rights to mount file systems, trace the first program or reach the hardware, so none can fake its exit code. The system's random numbers differ in each copy. A program that chose its own secrets or seed before the fork has the same ones in every copy.

```sh
./scripts/build_shell.sh
./build/linux try --kernel build/shell/vmlinux --initrd build/shell/initrd --setup setup.sh --each commands.txt
```

The script in `--setup` runs once. The machine is then frozen with its files, memory and any programs left running in the background, and each line of `--each` runs in its own copy. A command that fails, hangs or takes its machine down does not affect the others. With `--then`, one more script runs in the copy of the first command that worked, which goes on from exactly where it was. Each may take 30 seconds, or `--seconds`. The last 64 kB of its output are kept, including anything that programs in the background print meanwhile. The exit code is 0 when a command worked, 1 when none did or the setup or `--then` failed, and 2 on an error, such as too little memory to start every copy.

`scripts/check_shell.py build/linux` shows this with a server that counts in memory: each copy goes on from the same count.

## Play Doom and survive

The same forks work for a game. The Linux machine runs Doom with the free [Freedoom](https://freedoom.github.io) levels.

```sh
./scripts/build_doom.sh
./build/linux --kernel build/doom/vmlinux --initrd build/doom/initrd
```

This lets 200 careless players loose, goes back to two seconds before one of them dies, and forks 200 Linux machines from there. Each presses different keys for ten seconds:

```text
player 23 has 15 health, 70 frames before death
2 of 200 futures lived, in 231 ms
future 94 lived with 7 health and 1 more kills; played again it ended the same
```

"The same" means the same screen and player. Memory can differ, because the Linux kernel reads the real clock. Going back works by playing the recorded keys again.

From two seconds before each of 12 deaths, 1 to 73 of 200 futures lived. From one second before, only 6 of the 12 had any that did.

These machines can't yet move between nodes. The exit code is 0 when a future lives and repeats, 1 when none lives, and 2 on an error.

### Play it in a browser

```sh
./build/linux --kernel build/doom/vmlinux --initrd build/doom/initrd --listen 127.0.0.1:7160
```

Open the address it prints and play. When you die, choose how far to go back. The game is played again from your recorded keys up to that moment, checked against what you saw, and forked into 200 Linux machines. The wall shows their next ten seconds at normal speed, after they have all been computed. Click a green future to carry on playing from its end. If nobody lived, go back further.

The game pauses when you leave the page. One browser can play at a time. `scripts/check_doom.py` plays the whole loop without a browser.

### Play the futures on several nodes

Start a node on each computer with `/dev/kvm`, and name them all when you start the game. Every one needs the same token file, a secret of at least 16 bytes. Whoever has it can run any machine on the nodes, and traffic is authenticated but not encrypted, so keep the nodes on a private network.

```sh
./build/linux node --listen 10.0.0.1:7170 --token-file secret
./build/linux --kernel build/doom/vmlinux --initrd build/doom/initrd --listen 127.0.0.1:7160 \
    --nodes 10.0.0.1:7170,10.0.0.2:7170 --token-file secret
```

Each node gets the whole machine once, about 94 MB, in the background. Until it has it, forks do without that node. After that a fork sends only the pages that changed since the start of the level, about 0.8 MB. The futures of a node that fails go to the others, and with no nodes left the game plays them itself. `scripts/check_doom_nodes.py` checks that all of these end the same.

This has only run with all nodes on one computer, so it is not known how much faster more computers make it. The game itself stays on the computer that started it: a running Linux machine cannot move yet.

## Find a rare crash in 10,000 futures

```sh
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

## Watch it in a browser

```sh
./scripts/demo.sh build/mitosis
```

This runs a directory, four nodes and the wall on your computer, and prints an address to open. Then:

1. Press **Boot shop**, then **Fork 10,000**. Each tile is one future, and one turns red.
2. Select the red tile. Drag the slider to rewind, or step one instruction at a time into the crash. Every position is a real replay on a node, not a recording.
3. Press **Replay on every node** to compare the whole final state.
4. Press **Boot fixed shop**, then **Fork 10,000** again. Every tile stays green.
5. Move a machine to another node, then press **Press p, Enter** to finish its command there. The script prints the command that kills each node.

The bug is planted, and these timings are known to hit it. Other values of **First future** can find no crash, or several.

To use your own nodes, run `mitosis wall --node ADDR --token-file FILE` with the images that `scripts/demo.sh` uses. The wall only accepts connections from its own computer, and only from the address it prints, which holds a secret.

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
| `engine/src` | The engine, nodes, directory, command line and wall |
| `engine/src/ownership.blood` | The rules for who may run a machine, and their model check beside it |
| `engine/c/guest.c` | Copy-on-write guest memory, which needs `mmap` |
| `linux/src` | Linux machines, Doom's controls, futures of a game, and the playable page |
| `link/src` | Authenticated connections and the scheduler that spreads work, used by both programs |
| `linux/c/kvm.c` | The KVM calls they need |
| `scripts/build_doom.sh`, `guest/doom` | The Linux kernel and Doom that run in those machines |
| `scripts/build_shell.sh`, `guest/shell` | The Linux machine that runs shell commands |
| `agent` | The AI that repairs a program in many copies of a machine, and its tasks |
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

## Licence

Mitosis is under the [MIT licence](LICENSE). The BloodOS interpreter in `vendor/bloodos` has [its own](vendor/bloodos/LICENSE), also MIT.
