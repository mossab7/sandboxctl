// Disposable guest workload. No hardware enumeration or host services.
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void *fill(void *page) {
    return memset(page, 0x5a, 1024 * 1024);
}

static int pixels(void) {
    Display *d = XOpenDisplay(NULL);
    if (!d) return 0;
    int screen = DefaultScreen(d);
    Pixmap p = XCreatePixmap(d, DefaultRootWindow(d), 32, 32, DefaultDepth(d, screen));
    GC gc = XCreateGC(d, p, 0, NULL);
    XSetForeground(d, gc, BlackPixel(d, screen));
    XFillRectangle(d, p, gc, 0, 0, 32, 32);
    XSetForeground(d, gc, WhitePixel(d, screen));
    XFillRectangle(d, p, gc, 8, 8, 16, 16);
    XImage *im = XGetImage(d, p, 0, 0, 32, 32, AllPlanes, ZPixmap);
    int ok = im && XGetPixel(im, 0, 0) == BlackPixel(d, screen)
                && XGetPixel(im, 12, 12) == WhitePixel(d, screen);
    if (im) XDestroyImage(im);
    XFreeGC(d, gc);
    XFreePixmap(d, p);
    XCloseDisplay(d);
    return ok;
}

int main(int argc, char **argv) {
    if (argc != 4 && argc != 5) return 2;
    long seconds = argc == 5 ? strtol(argv[4], NULL, 10) : 0;
    if (seconds < 0 || seconds > 600) return 2;
    long workers = strtol(argv[1], NULL, 10);
    long mib = strtol(argv[2], NULL, 10);
    long kib = strtol(argv[3], NULL, 10);
    if (workers < 1 || workers > 16 || mib < workers || mib > 64 ||
        kib < 1 || kib > 1024) return 2;
    alarm(30 + seconds);
    size_t bytes = mib * 1048576u, io = kib * 1024u;
    unsigned char *buf = malloc(bytes);
    if (!buf) return 10;
    memset(buf, 0x31, bytes);
    pthread_t threads[16];
    for (long i = 0; i < workers; ++i)
        if (pthread_create(&threads[i], NULL, fill, buf + i * 1048576u)) return 11;
    for (long i = 0; i < workers; ++i)
        if (pthread_join(threads[i], NULL)) return 12;
    for (size_t i = 0; i < bytes; ++i)
        if (buf[i] != (i < (size_t)workers * 1048576u ? 0x5a : 0x31)) return 13;
    const char *home = getenv("HOME");
    if (!home || chdir(home)) return 20;
    FILE *f = fopen("work.bin", "wbx");
    if (!f || fwrite(buf, 1, io, f) != io || fclose(f)) return 21;
    f = fopen("work.bin", "rb");
    if (!f || fread(buf, 1, io, f) != io || fclose(f)) return 22;
    for (size_t i = 0; i < io; ++i) if (buf[i] != 0x5a) return 23;
    free(buf);
    if (!pixels()) return 30;
    for (long i = 0; i < seconds; ++i) {
        sleep(1);
        if (!pixels()) return 31;
    }
    if (seconds) printf("PASS %ld additional X11 reconnects and readbacks\n", seconds);
    puts("PASS guest threads, memory, private I/O and X11 pixels");
    return 0;
}
