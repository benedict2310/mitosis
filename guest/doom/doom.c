/*
 * Doom as the only program of a small Linux machine. It draws into memory the host can read, takes
 * its keys from the same memory, and tells the host about each frame through an I/O port.
 *
 * Linked with doomgeneric, so this file is under the GNU General Public License, version 2 or later.
 */
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/io.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>

#include "d_loop.h"
#include "doomgeneric.h"
#include "doomkeys.h"
#include "doomstat.h"
#include "i_video.h"
#include "s_sound.h"

void D_Display(void);

#define PAGE 4096
#define SCREEN (DOOMGENERIC_RESX * DOOMGENERIC_RESY)
#define PALETTE (256 * 3)
#define PICTURE_PAGES ((SCREEN + PALETTE + PAGE - 1) / PAGE)
#define PORT_DESK 0x510
#define PORT_FRAME 0x514

/* Shared with the host. `linux/src/doom.blood` reads the same layout. */
struct desk {
    uint32_t magic, frame, keys, playing, dead;
    int32_t health, armor, bullets, kills, monsters, x, y;
    uint32_t angle;
    uint32_t unseen; /* the host will not look at the next picture */
    uint32_t unused[2];
    uint64_t pages[PICTURE_PAGES]; /* physical pages: the screen, then its palette */
};

static const unsigned char KEYS[] = {
    KEY_UPARROW, KEY_DOWNARROW, KEY_LEFTARROW, KEY_RIGHTARROW, KEY_STRAFE_L,
    KEY_STRAFE_R, KEY_FIRE,     KEY_USE,       KEY_RSHIFT,
};
#define KEY_COUNT (sizeof KEYS)

static struct desk *desk;
static uint8_t *picture;
static uint32_t clock_ms, held;

static uint64_t physical_page(const void *p) {
    uint64_t entry = 0;
    int fd = open("/proc/self/pagemap", O_RDONLY);
    if (pread(fd, &entry, 8, (off_t)((uintptr_t)p / PAGE * 8)) != 8) _exit(1);
    close(fd);
    return entry & ((1ull << 55) - 1);
}

static void *shared(size_t len) {
    void *p = mmap(0, len, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE | MAP_LOCKED, -1, 0);
    if (p == MAP_FAILED) _exit(1);
    memset(p, 1, len); /* its own pages, not the shared zero page */
    memset(p, 0, len);
    return p;
}

void DG_Init(void) {
    desk = shared(PAGE);
    picture = shared(PICTURE_PAGES * PAGE);
    DG_ScreenBuffer = (pixel_t *)picture;
    for (int i = 0; i < PICTURE_PAGES; i++) desk->pages[i] = physical_page(picture + i * PAGE);
    desk->magic = 0x4d4f4f44;
    if (iopl(3) != 0) _exit(1);
    outl((uint32_t)physical_page(desk), PORT_DESK);
}

void DG_DrawFrame(void) {
    static int drawn = -1;
    if (gametic == drawn) return; /* Doom also draws while it waits for its clock */
    drawn = gametic;
    const player_t *p = &players[consoleplayer];
    for (int i = 0; i < 256; i++) {
        picture[SCREEN + i * 3] = colors[i].r;
        picture[SCREEN + i * 3 + 1] = colors[i].g;
        picture[SCREEN + i * 3 + 2] = colors[i].b;
    }
    desk->playing = gamestate == GS_LEVEL;
    desk->dead = p->playerstate == PST_DEAD;
    desk->health = p->health;
    desk->armor = p->armorpoints;
    desk->bullets = p->ammo[am_clip];
    desk->kills = p->killcount;
    desk->monsters = totalkills;
    if (p->mo) {
        desk->x = p->mo->x >> FRACBITS;
        desk->y = p->mo->y >> FRACBITS;
        desk->angle = p->mo->angle;
    }
    desk->frame++;
    outl(desk->frame, PORT_FRAME); /* the host stops this machine here */
}

/* Time passes only when the game waits, so equal keys give an equal game. */
void DG_SleepMs(uint32_t ms) { clock_ms += ms; }
uint32_t DG_GetTicksMs(void) { return clock_ms; }

int DG_GetKey(int *pressed, unsigned char *key) {
    uint32_t changed = (desk->keys ^ held) & ((1u << KEY_COUNT) - 1);
    if (!changed) return 0;
    int i = __builtin_ctz(changed);
    held ^= 1u << i;
    *pressed = (held >> i) & 1;
    *key = KEYS[i];
    return 1;
}

void DG_SetWindowTitle(const char *title) { (void)title; }

int main(void) {
    mkdir("/proc", 0755);
    mkdir("/tmp", 0777);
    if (mount("proc", "/proc", "proc", 0, 0) != 0) return 1;
    char *args[] = {"doom", "-iwad", "/doom1.wad", "-warp", "1", "1", "-skill", "4", "-nosound", 0};
    doomgeneric_Create(9, args);
    for (;;) {
        /* `doomgeneric_Tick`, except that it draws only what is seen: drawing is most of the work. */
        I_StartFrame();
        TryRunTics();
        S_UpdateSounds(players[consoleplayer].mo);
        /* A new level is always drawn, because its opening effect takes game time. */
        if (desk->unseen && players[consoleplayer].playerstate != PST_DEAD && gamestate == wipegamestate)
            DG_DrawFrame();
        else
            D_Display();
    }
}
