/*
 * The first program of a small Linux machine that runs shell commands for the host. A command and
 * its output pass through memory that both can read, and an I/O port tells the host when to look.
 */
#define _GNU_SOURCE
#include <fcntl.h>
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
#define OUTPUT "/tmp/.output"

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

static void run(struct desk *desk, char *text) {
    static char command[TEXT + 1];
    size_t len = desk->len < TEXT ? desk->len : TEXT;
    memcpy(command, text, len);
    command[len] = 0;
    int64_t end = now_ms() + desk->ms;
    /* A file, because a process left running in the background would hold a pipe open. */
    unlink(OUTPUT);
    int out = open(OUTPUT, O_RDWR | O_CREAT | O_EXCL | O_APPEND | O_CLOEXEC, 0600);
    sigset_t child, before;
    sigemptyset(&child);
    sigaddset(&child, SIGCHLD);
    sigprocmask(SIG_BLOCK, &child, &before);
    pid_t pid = out < 0 ? -1 : fork();
    if (pid == 0) {
        setsid();
        iopl(0); /* only this program talks to the host */
        sigprocmask(SIG_SETMASK, &before, NULL);
        int in = open("/dev/null", O_RDONLY);
        dup2(in, 0);
        dup2(out, 1);
        dup2(out, 2);
        if (in > 2) close(in);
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
        sigtimedwait(&child, NULL, &t);
    }
    desk->code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    struct stat info = {0};
    ssize_t got = 0;
    if (out >= 0) {
        fstat(out, &info);
        /* The end says most about what went wrong. */
        got = pread(out, text, TEXT, info.st_size > TEXT ? info.st_size - TEXT : 0);
        close(out);
    }
    desk->whole = (uint32_t)info.st_size;
    desk->len = got > 0 ? (uint32_t)got : 0;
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
    if (chdir("/work") != 0) return 1;
    setenv("PATH", "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", 1);
    setenv("HOME", "/root", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    if (sethostname("mitosis", 7) != 0) return 1;

    struct desk *desk = shared(PAGE);
    char *text = shared(TEXT);
    for (int i = 0; i < TEXT_PAGES; i++) desk->pages[i] = physical_page(text + i * PAGE);
    desk->magic = 0x4c4c4853;
    if (iopl(3) != 0) return 1;
    outl((uint32_t)physical_page(desk), PORT_DESK);
    for (;;) {
        outl(desk->len, PORT_DONE); /* the host stops this machine here */
        run(desk, text);
    }
}
