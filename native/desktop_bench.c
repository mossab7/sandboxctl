// Fixed X11 + GLX workload. No input capture or events sent to other clients.
#define _GNU_SOURCE
#include <GL/glx.h>
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifdef TAIL_CHECK
#define EVENTS 1024
#else
#define EVENTS 128
#endif

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

static int compare(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static void frame(int i) {
    glClearColor(i & 1, 0, 0, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glBegin(GL_TRIANGLES);
    for (int n = 0; n < 128; ++n) {
        float x = (n % 16) * .1f - .8f, y = (n / 16) * .2f - .8f;
        glColor3f(0, 1, (i % 16) / 16.f);
        glVertex2f(x,y);
        glVertex2f(x+.08f,y);
        glVertex2f(x,y+.18f);
    }
    glEnd();
    unsigned char rgba[4];
    glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    if (glGetError() || rgba[0] != (i & 1) * 255) exit(6);
}

int main(void) {
    alarm(20);
    Display *d = XOpenDisplay(NULL);
    if (!d) return 1;
    int screen = DefaultScreen(d), count;
    int spec[] = {GLX_DRAWABLE_TYPE, GLX_PBUFFER_BIT, GLX_RENDER_TYPE, GLX_RGBA_BIT,
                  GLX_RED_SIZE, 8, GLX_GREEN_SIZE, 8, GLX_BLUE_SIZE, 8, None};
    GLXFBConfig *cfg = glXChooseFBConfig(d, screen, spec, &count);
    if (!cfg || !count) return 2;
    GLXContext ctx = glXCreateNewContext(d, cfg[0], GLX_RGBA_TYPE, NULL, True);
    int size[] = {GLX_PBUFFER_WIDTH, 640, GLX_PBUFFER_HEIGHT, 360, None};
    GLXPbuffer buffer = glXCreatePbuffer(d, cfg[0], size);
    if (!ctx || !buffer || !glXMakeContextCurrent(d, buffer, buffer, ctx)) return 3;
    PFNGLXQUERYCURRENTRENDERERINTEGERMESAPROC accelerated =
        (PFNGLXQUERYCURRENTRENDERERINTEGERMESAPROC)glXGetProcAddress(
            (const GLubyte *)"glXQueryCurrentRendererIntegerMESA");
    unsigned hw = 0;
    if (!glXIsDirect(d, ctx) || !accelerated ||
        !accelerated(GLX_RENDERER_ACCELERATED_MESA, &hw) || !hw) return 4;
    Window w = XCreateSimpleWindow(d, RootWindow(d,screen), 0,0,1,1,0,0,0);
    XEvent event = {0}, response;
    event.xclient.type = ClientMessage;
    event.xclient.window = w;
    event.xclient.message_type = XInternAtom(d, "APPSBX_RC_BENCH", False);
    event.xclient.format = 32;
    frame(0);
    double ready = now();
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in addr = {.sin_family=AF_INET, .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
    socklen_t len = sizeof addr;
    if (bind(fd,(void *)&addr,len) || getsockname(fd,(void *)&addr,&len)) return 5;
    double udp = now();
    for (int i = 0; i < 128; i++) {
        int value;
        if (sendto(fd,&i,sizeof i,0,(void *)&addr,len) != sizeof i ||
            recv(fd,&value,sizeof value,0) != sizeof value || i != value) return 7;
    }
    udp = (now() - udp) * 1e6 / 128;
    close(fd);
    // Hold at a known point while the driver samples resident memory.
    FILE *marker = fopen("ready", "w");
    if (!marker) return 8;
    fclose(marker);
    while (access("sampled", F_OK)) usleep(1000);
    clock_t cpu = clock();
    double begin = now();
    for (int i = 0; i < 512; ++i) frame(i);
    double fps = 512 / (now() - begin);
    double times[EVENTS], x[EVENTS], draw[EVENTS];
    for (int i = 0; i < EVENTS; ++i) {
        double t = now();
        event.xclient.data.l[0] = i;
        XSendEvent(d, w, False, NoEventMask, &event);
        do { XNextEvent(d, &response); } while (response.type != ClientMessage);
        if (response.xclient.data.l[0] != i) return 9;
        double delivered = now();
        frame(i);
        double done = now();
        x[i] = (delivered - t) * 1e6;
        draw[i] = (done - delivered) * 1e6;
        times[i] = (done - t) * 1e6;
    }
    double app_cpu = (clock() - cpu) * 1000.0 / CLOCKS_PER_SEC;
    qsort(times, EVENTS, sizeof(double), compare);
    qsort(x, EVENTS, sizeof(double), compare);
    qsort(draw, EVENTS, sizeof(double), compare);
    int p95 = EVENTS * 95 / 100;
    FILE *out = fopen("result", "w");
    if (!out) return 10;
    fprintf(out,"%.9f %.3f %.3f %.3f %.3f %.3f %.3f %.3f\n", ready, fps,
            times[EVENTS/2], times[p95], udp, app_cpu, x[p95], draw[p95]);
    fclose(out);
    XDestroyWindow(d,w);
    glXMakeContextCurrent(d,None,None,NULL);
    glXDestroyPbuffer(d, buffer);
    glXDestroyContext(d, ctx);
    XFree(cfg);
    XCloseDisplay(d);
    return 0;
}
