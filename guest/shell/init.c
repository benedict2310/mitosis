/*
 * The first program of a small Linux machine that runs shell commands for the host. A command and
 * its output pass through memory that both can read, and an I/O port tells the host when to look.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/io.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PAGE 4096
#define TEXT_PAGES 16
#define TEXT (TEXT_PAGES * PAGE)
#define PORT_DESK 0x510
#define PORT_DONE 0x514

/* Shared with the host. `linux/src/shell.blood` reads the same layout. */
struct desk {
    uint32_t magic;
    uint32_t len;    /* of the command, then of the part of its output that is in `pages` */
    uint32_t ms;     /* how long the command may take */
    int32_t code;    /* its exit code, or 128 and the signal that ended it */
    uint32_t late;   /* it was stopped because it took too long */
    uint32_t whole;  /* length of all its output */
    uint32_t unused[2];
    uint64_t pages[TEXT_PAGES]; /* physical pages of the text */
};

static uint64_t physical_page(const void *p) {
    uint64_t entry = 0;
    int fd = open("/proc/self/pagemap", O_RDONLY | O_CLOEXEC);
    if (pread(fd, &entry, 8, (off_t)((uintptr_t)p / PAGE * 8)) != 8) _exit(1);
    close(fd);
    return entry & ((1ull << 55) - 1);
}

/* Shared, so that a fork of this process leaves the pages where the host was told they are. */
static void *shared(size_t len) {
    void *p = mmap(0, len, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS | MAP_POPULATE | MAP_LOCKED, -1, 0);
    if (p == MAP_FAILED) _exit(1);
    memset(p, 0, len);
    return p;
}

static int64_t now_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

static int output[2];
static char last[TEXT]; /* a ring with the end of the output */
static uint64_t whole;

/* Takes what fits in one read, so that a program that never stops printing cannot keep this busy. */
static void drain(void) {
    static char got[TEXT];
    ssize_t n = read(output[0], got, TEXT);
    if (n <= 0) return;
    size_t at = whole % TEXT, first = (size_t)n < TEXT - at ? (size_t)n : TEXT - at;
    memcpy(last + at, got, first);
    memcpy(last, got + first, (size_t)n - first);
    whole += (uint64_t)n;
}

static void child_ended(int signal) { (void)signal; }

static void run(struct desk *desk, char *text) {
    static char command[TEXT + 1];
    size_t len = desk->len < TEXT ? desk->len : TEXT;
    memcpy(command, text, len);
    command[len] = 0;
    int64_t end = now_ms() + desk->ms;
    whole = 0;
    pid_t pid = fork();
    if (pid == 0) {
        setsid();
        iopl(0); /* only this program talks to the host */
        sigset_t none;
        sigemptyset(&none);
        sigprocmask(SIG_SETMASK, &none, NULL);
        /* Opened anew, because a program can make its output non-blocking for all that share it. */
        char path[32];
        snprintf(path, sizeof path, "/proc/self/fd/%d", output[1]);
        int out = open(path, O_WRONLY);
        if (out < 0) out = output[1]; /* a command has unmounted /proc */
        dup2(out, 1);
        dup2(out, 2);
        if (out > 2) close(out);
        execl("/bin/sh", "sh", "-c", command, (char *)NULL);
        _exit(127);
    }
    int status = 127 << 8;
    desk->late = 0;
    while (pid > 0) {
        int s;
        pid_t ended = waitpid(-1, &s, WNOHANG); /* others are orphans that end up here */
        if (ended == pid) {
            status = s;
            break;
        }
        if (ended > 0) continue;
        int64_t left = end - now_ms();
        if (left <= 0 && !desk->late) {
            desk->late = 1;
            kill(-pid, SIGKILL);
        }
        if (left < 1 || left > 1000) left = left < 1 ? 1 : 1000;
        struct timespec t = {.tv_sec = left / 1000, .tv_nsec = left % 1000 * 1000000};
        struct pollfd ready = {.fd = output[0], .events = POLLIN};
        sigset_t none;
        sigemptyset(&none);
        if (ppoll(&ready, 1, &t, &none) > 0) drain();
    }
    drain(); /* the pipe holds no more than one read takes */
    desk->code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    desk->whole = whole < UINT32_MAX ? (uint32_t)whole : UINT32_MAX;
    /* The end says most about what went wrong. */
    size_t kept = whole < TEXT ? (size_t)whole : TEXT, from = whole < TEXT ? 0 : whole % TEXT;
    memcpy(text, last + from, kept - from);
    memcpy(text + kept - from, last, from);
    desk->len = (uint32_t)kept;
}

int main(void) {
    mount("devtmpfs", "/dev", "devtmpfs", 0, 0);
    /* Linux starts this program without its first three files when the root has no console. */
    int spare;
    do spare = open("/dev/null", O_RDWR); while (spare >= 0 && spare < 2);
    if (spare > 2) close(spare);
    if (mount("proc", "/proc", "proc", 0, 0) != 0) return 1;
    mount("sysfs", "/sys", "sysfs", 0, 0);
    mount("tmpfs", "/tmp", "tmpfs", 0, "mode=1777");
    mkdir("/work", 0755);
    /* The root file system can only grow to half of the memory, and is full from the start. */
    if (mount("tmpfs", "/work", "tmpfs", 0, "mode=0755") != 0) return 1;
    if (chdir("/work") != 0) return 1;
    setenv("PATH", "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", 1);
    setenv("HOME", "/root", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    if (sethostname("mitosis", 7) != 0) return 1;

    /* One pipe for all commands: programs left in the background can still print, as in a terminal. */
    if (pipe2(output, O_CLOEXEC) != 0 || fcntl(output[0], F_SETFL, O_NONBLOCK) != 0) return 1;
    sigset_t child;
    sigemptyset(&child);
    sigaddset(&child, SIGCHLD);
    sigprocmask(SIG_BLOCK, &child, NULL);
    struct sigaction wake = {.sa_handler = child_ended}; /* ends the wait in `run` */
    sigaction(SIGCHLD, &wake, NULL);

    struct desk *desk = shared(PAGE);
    char *text = shared(TEXT);
    for (int i = 0; i < TEXT_PAGES; i++) desk->pages[i] = physical_page(text + i * PAGE);
    desk->magic = 0x4c4c4853;
    if (iopl(3) != 0) return 1;
    outl((uint32_t)physical_page(desk), PORT_DESK);
    for (;;) {
        __asm__ volatile("" ::: "memory");
        outl(desk->len, PORT_DONE); /* the host stops this machine here, and changes what `desk` holds */
        __asm__ volatile("" ::: "memory");
        run(desk, text);
    }
}
