# Mitosis: a cluster that forks running operating systems

Status: proposed, 28 December 2026. "Mitosis" is a working name.

## What we are building

Mitosis runs BloodOS machines on a set of nodes. Its core operation is **fork**: take a machine that is running, and create thousands of live copies that continue from that exact moment. Moving, rewinding and recovering a machine are all built from the same parts.

### The demo

1. A service with a rare timing bug runs normally on a four-node cluster.
2. The presenter presses **Fork**. A wall of 10,000 tiles fills in, one per live OS, spread over the nodes. In each copy, the next request arrives at a slightly different time.
3. Nearly all tiles turn green. A few, or just one, turn red.
4. Clicking a red tile replays that exact failure. The presenter rewinds to before the crash and steps forward into it.
5. The presenter deploys the fixed app and forks again with the same timings. Every tile is green.
6. A healthy machine moves to another node halfway through a typed command. The presenter pulls the plug on the old node, and the command finishes.

Claim to use: "stock Kubernetes cannot fork a running pod." Do not claim that nobody has done this: microVM systems such as Firecracker can clone from snapshots.

## What has been tested

Step 1 is now built in Blood, with about 70 lines of C for guest memory. On one 8-core x86-64 VM, 10,000 forks took 0.7-0.9 s, and 100 of 100 replays matched.

The results below are older. They come from a throwaway C program around BloodOS's Blood interpreter, on one 8-core x86-64 VM. "Nodes" were four separate processes talking over TCP on that VM, with two threads each.

| Question | Result |
|---|---|
| Can we fork 10,000 machines from one paused mid-command? | Yes, in 0.7-0.9 s including finishing the command. About 33 KiB extra memory each. |
| Can we fork 50,000? | Yes, in 4.8 s, using about 1.7 GB. |
| Can forks run on separate node processes? | Yes. 10,000 across four nodes took 0.8-1.0 s, sending 1.2 MB in total. |
| Can this find a rare timing crash? | Yes. One run found 1 crash in 10,000. See the note below. |
| Does a crash replay exactly? | Yes. 100 of 100 replays ended with identical memory, CPU and device state. |
| Does the fix hold? | Yes. The corrected app had no crashes in two sets of 10,000 timings, including the set that had exposed the bug. |
| Can a machine move mid-command? | Yes, to another process in 17-25 ms including finishing the command, sending 283 KiB. |

**Note on finding the bug.** The test app reads the clock twice. If a two-second window ends between the reads, it indexes past an array and Blood stops it. Four different sets of 10,000 timings found 0, 1, 0 and 3 crashes. The search is a sample, so one press of Fork can miss. The demo should either use a recorded set of timings that is known to fail, and say so, or let the presenter press Fork again.

**Not tested yet:** ARM64 nodes, compute-heavy guests, long-running guests, and all of this written in Blood instead of C.

## Why it works

- **A machine is plain data.** It is 32 MiB of RAM, mostly empty, plus 3,536 bytes of CPU and device state containing no host addresses.
- **Memory is shared until written.** Every fork maps the same saved RAM privately. The host copies a 4 KiB page only when a fork changes it.
- **The guest has no hidden inputs.** Its clock counts instructions. The only things that enter from outside are serial bytes and the time at which they arrive. Recording those is enough to reproduce a run.

## Concepts

| Name | Meaning |
|---|---|
| Machine | One running BloodOS. It has an ID, a parent, an owner node and an ownership number. |
| Checkpoint | A frozen machine: CPU and device state plus a list of page hashes. It never changes and is named by its BLAKE3 hash. |
| Input log | Every byte sent to a machine, with the guest clock value at which it arrived. |
| Future | A checkpoint plus one variation of what happens next. |
| Swarm | A set of futures started from one checkpoint, with a rule for sorting the results. |
| Runner | A process on a node that hosts many machines. |

Any past moment is a checkpoint, plus the input log after it, plus an instruction count. **Rewind** restores the nearest earlier checkpoint and runs forward to the chosen count.

## Architecture

```text
   browser wall / CLI
          |
          v
   +---------------+      desired state, ownership,
   | control plane |----- swarms and results (pkg/kv)
   +---------------+
     |     |     |        commands, heartbeats, results
     v     v     v
  +------+ +------+ +------+
  | node | | node | | node |   checkpoints pass directly
  +------+ +------+ +------+   between nodes
     |
     +-- runner: up to 2,500 forks
     +-- runner: long-lived machines
```

### Control plane

One Blood process. It stores state in Blood's `pkg/kv`, compares desired state with what nodes report, and issues the difference as commands. Every command has an ID and can be repeated safely. If it stops, machines keep running until their leases end. It has no standby in v1.

### Node agent

One Blood process per node. It starts runners, keeps a checkpoint store, sends a heartbeat, and accepts HTTP requests for services on that node.

### Runner

The runner embeds BloodOS's interpreter. It holds many machines in one process and spreads them over the available cores in short turns. An idle machine uses no CPU.

**This changes the first outline, which gave each machine its own process.** That costs about 2.5 MiB per machine, or 25 GB for 10,000. Sharing a runner costs about 33 KiB. The price is that a runner crash takes its machines with it. We limit that by keeping long-lived machines in separate runners from swarms. A lost swarm runner is simply rerun from its checkpoint.

Blood's standard library maps files read-only, so private writable mapping needs a small C boundary. It is the only C we plan to add. It exposes three calls: map a checkpoint, unmap it, and list changed pages.

## Main flows

### Fork a swarm

1. The runner pauses the machine between instructions, writes a checkpoint, and lets the original continue.
2. The control plane divides the futures among nodes by free cores.
3. Each node fetches only the pages it is missing and checks their hashes.
4. Runners start the futures. Each has an instruction limit so a hung guest cannot run for ever.
5. Nodes return compact results in batches: future number, result, output hash and crash address.
6. The control plane groups matching failures. It keeps only the future's recipe, not its memory, because the recipe recreates it.

v1 supports two variations: **arrival time** and **a list of different inputs**. A result is passed, faulted, hung, or gave different output.

**Forks cannot reach the outside world.** Their output is captured. Only the original machine can answer real requests, otherwise one request would get 10,000 replies.

**As built in step 3.** The `mitosis fork` command is the coordinator, so there is no separate control plane process yet.

1. The node running the machine freezes a copy and names it by its hash. The machine goes on.
2. The command splits the swarm into shares of 250 futures. It keeps up to eight queued on each live node, so a node starts the next share without waiting for the network, and faster nodes do more.
3. A node without the frozen copy fetches it from the first node and checks its hash. Users never receive it.
4. A node runs a few futures at a time between its other work, so its own machines go on and its lease is renewed.
5. If a connection fails, its share goes to another node, or back to the same one after a pause. A node that fails four times in a row, with no result in between, is given up. When no new shares are left, idle nodes also run shares that others still have, and the first result counts. A future gives the same result wherever it runs, so rerunning one is harmless.
6. The first failure is replayed on every node that took part, and the final states are compared.

With four nodes on one 8-core VM, 10,000 futures took 1.2 s and all four nodes replayed the planted crash identically. The nodes shared the same cores, so this shows that spreading works, not that it is faster. A node killed and another frozen during a swarm of 100,000 lost nothing.

Over a simulated link with a 200 ms round trip to one node, 10,000 futures take 2.7 s. With one share at a time they took 19.3 s. A swarm of 40,000 also survived that link being cut for 1.5 s.

Limits:

- If the command stops, its results are lost. Run it again: the same machine state and options give the same futures.
- If the only node left hangs without closing its connections, the swarm waits for it for up to 3 minutes at a time.
- Nodes that join after the swarm starts are not used.
- A node keeps the four frozen machines it used last. Running swarms of more than four at once can make some fail.
- The user's computer must be able to reach every node at the address other nodes use.

### Move a machine

1. The source pauses the machine and seals a checkpoint.
2. The target fetches it, checks it, and reports ready without running it.
3. The control plane records the target as owner and raises the ownership number, in one transaction. This is the moment the move happens.
4. The target runs the machine. The source deletes its copy.

If the source never learns the outcome, it stays paused and asks. It never guesses.

**As built in step 2.** A small directory process does the control plane's part of this. The target makes the claim itself, by asking the directory to raise the ownership number from the one the checkpoint was frozen at. Afterwards the source claims from the same number. Only one of the two claims can succeed, so the source either runs the machine again or deletes its copy. If it cannot reach the directory, it stays paused and asks again every second.

A model check covers one machine, two nodes, three changes of owner, and one node restart, with messages lost, repeated and late, leases ending at any moment, and the directory restarting at any moment. It visits about 4.2 million states. The nodes run the same rule code that is checked. The check assumes the directory never forgets a grant, so the directory writes each one to disk before answering.

**Tested between two computers.** Five machines moved from an Apple M3 Max to a cloud x86-64 VM, each halfway through a typed command. The Mac's node was then killed, and all five finished on the VM with the same output and guest clock as a machine that never moved. Each sent 305 KB and was stopped for at most 371-714 ms. The Mac ran the same x86-64 program under QEMU in a container, and traffic went through an SSH tunnel over the internet. Moving from the VM to the Mac was not tested, because the tunnel allowed connections in one direction only.

Current limits:

- Connecting callers never hold a node up, but it handles whole requests one at a time. While it waits for another node, up to 10 seconds if the answer is lost, its other machines wait too.
- If the target restarts after claiming and before running the machine, the machine goes back to its last saved copy.

### Lose a node

Each node holds a lease that it renews with heartbeats. A node that cannot renew must pause its long-lived machines before the lease ends. The control plane waits for the lease plus a safety margin before starting a machine elsewhere. A network split can therefore cause a pause, but not two running owners.

In v1 the machine restarts from its last checkpoint, so work since then is lost. The demo avoids this by moving the machine before pulling the plug. A later version can store each input before delivering it, then replay to the exact point of failure.

**As built in step 3.** The directory does this too.

- **Lease:** 20 seconds, renewed every 2. A node stops its machines 2 seconds early. It counts from when it asked, and the directory from when it was asked, so the node always stops first.
- **After a lapse:** a node must claim each machine again before running it. If nobody took it over, it goes on with nothing lost.
- **Copies:** a node sends each machine that changed to the directory every 5 seconds, and straight after gaining it. Only the present owner can replace a copy.
- **Restart:** the directory hands each node that renews a share of the machines whose owner went silent. The node loads the copy, then claims the machine. The claim is refused if the old owner is back.
- **Directory restart:** it does not store leases, so it waits 20 seconds before giving any machine away.

Killing a node with 50 machines, on one computer, had all 50 running on the two other nodes after 20 seconds, 25 on each.

Limits:

- If the directory is out of reach for about 18 seconds, every machine pauses until it returns.
- Work since the last copy is lost, including output that users have already seen.
- Leases rely on each computer's clock running at the right speed, within 5%, and counting time asleep. A node inside a virtual machine that is paused or restored from a snapshot cannot tell that time passed, so it must not run there with other nodes active.
- A node checks its lease before each guest turn, not during one. A node frozen inside a turn finishes those few milliseconds when it wakes, on a copy it has lost. It checks its lease again before anyone can see the result, so the turn has no effect.
- A node sends copies one at a time and runs no guests meanwhile. Many busy machines on a slow link will slow each other down.

### Serve a request

The node accepts HTTP and forks a warm checkpoint for each request, passes the request over serial, and returns the output. Input and output are limited to 4,096 bytes each by BloodOS.

## Commands

```sh
mitosis node ls
mitosis run app.blood --name shop
mitosis fork shop --futures 10000 --vary arrival --spacing 12511
mitosis swarm show s-17 --failed
mitosis replay s-17/1425 --back 5000
mitosis move shop --to node-3
```

## The wall

A page served by the control plane. It draws 10,000 tiles on one canvas and receives results in batches. Selecting a tile shows its console, its variation, the crash address, and a slider over instruction counts. The slider runs a real replay on a node; it is not a recording.

**As built in step 4.** `mitosis wall` is one more client of the nodes, like `mitosis fork`. It serves the page to its own computer and holds the user secret, which never reaches the browser. The page has a separate secret, in the address the command prints, so other web sites open in that browser cannot command the cluster.

- **Slider:** a node forks the frozen machine and runs it up to the chosen instruction, every time.
- **Crash address:** the node steps the replay one instruction at a time until the kernel stops the app, for up to 2 million instructions after the input. It shows that instruction's address.
- **Limits:** the wall runs one fork at a time and keeps only the latest. It has a fixed command, `app`, and fixed spacing between futures. A request to a node holds up the page until it is answered, for up to 20 seconds.

## Safety and correctness

- **Model check** the move and lease rules with Blood's `pkg/verify`. The property: at most one node runs a given machine ID. Include lost, repeated and late messages, restarts, and network splits.
- **Simulate** the control plane and nodes with Blood's simulated network and clock.
- **Replay test in CI:** run the same futures twice and compare full state. Do this between x86-64 and ARM64 before allowing mixed clusters.
- **Version check:** each checkpoint names the interpreter build that made it. Another build refuses it.

## Security limits

Blood is early pre-alpha and its TLS is unaudited. v1 is for trusted apps on a private network, with WireGuard carrying traffic between nodes. Nodes and users authenticate with separate tokens. A node checks sizes, page numbers and hashes before it loads a checkpoint. We do not claim that a hostile guest is contained.

## Not in v1

Kubernetes API compatibility, containers, persistent volumes, control plane failover, and networking inside the guest.

## Build order

| Step | Contents | Finished when |
|---|---|---|
| 1. Fork engine | Pinned BloodOS, runner in Blood, checkpoints, input log, replay | 10,000 forks finish in under 2 s on one 8-core node, and 100 of 100 replays match |
| 2. Two nodes | Node agent, page transfer, move, ownership rules, model check | A machine moves mid-command between two real machines, and the model check passes |
| 3. Swarms | Leases, recovery, scheduling, CLI | One command forks across four nodes and finds the planted bug |
| 4. The wall | Tiles, console, rewind slider | The whole demo runs from the browser |
| 5. Services | HTTP requests, replicas, draining and node loss | A node can be drained while its services keep answering |
| 6. Doom multiverse | Linux machines on KVM, a playable Doom, a wall of its futures | A player about to die is handed a future in which they live |

Built since: an AI repairs a program in many copies of a Linux machine, shown live in a browser. The README describes it. Step 6 is finished: `linux/` lets someone play Doom in a browser, forks the Linux machine under it when they die, and hands them a future in which they live. Its futures can be spread across nodes, which has only been tested with every node on one computer. Step 5 is on hold. Step 4 is finished: `scripts/check_wall.sh` runs the demo through the wall. Step 3 is finished: one command forks a running machine across four nodes, finds the planted bug and replays it on each. Step 2 is finished: a machine moved mid-command between two real computers, and the model check passes. Step 1 is finished on a virtual machine. It keeps guest memory in C, because Blood has no copy-on-write mapping.

## Main risks

| Risk | Response |
|---|---|
| Blood changes and breaks the build | Pin the compiler and upgrade on purpose |
| Interpreted guests are slow | Measure in step 1. Keep the demo app small and I/O-bound |
| A swarm misses the bug | Use a recorded set of timings, and say so |
| BloodOS takes no outside changes | Keep a pinned copy with its MIT notice, and few local changes |

Pinned starting point: BloodOS commit `adee70b`, Blood 0.0.24 for the guest and 0.0.25 for the host.
